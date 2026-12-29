using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Text;
using System.Threading;

namespace DjiPowerTray
{
    using Map = Dictionary<string, object>;

    internal enum Mode { Offline, Charging, Discharging, Idle }

    internal sealed class Reading
    {
        public int Percent, Input, Output;
        public DateTime Seen = DateTime.UtcNow;

        public Mode State
        {
            get
            {
                if ((DateTime.UtcNow - Seen).TotalSeconds > 180) return Mode.Offline;
                if (Input > Output) return Mode.Charging;
                return Output > Input ? Mode.Discharging : Mode.Idle;
            }
        }

        public string Remaining
        {
            get
            {
                if (State != Mode.Discharging) return "—";
                double minutes = 2048.0 * Percent * 0.6 / (Output - Input);
                if (minutes < 1) return "< 1 мин";
                int m = (int)Math.Round(minutes);
                return "≈ " + (m >= 60 ? m / 60 + " ч " : "") + (m % 60 > 0 ? m % 60 + " мин" : "");
            }
        }

        static double Number(string s, double fallback)
        {
            double value;
            return Double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out value) &&
                !Double.IsNaN(value) && !Double.IsInfinity(value) ? value : fallback;
        }

        public static Reading Parse(string json)
        {
            Map obj;
            try { obj = Json.Parse(json); }
            catch (ArgumentException) { return null; }
            catch (InvalidOperationException) { return null; }
            if (obj.Str("method") != "device_osd") return null;
            var host = obj.Child("data").Child("host");
            double pct = Number(host.Child("battery").Str("charge_pct"), -1);
            if (pct < 0 || pct > 10000) return null;
            var power = host.Child("power_info");
            return new Reading {
                Percent = (int)Math.Round(pct > 100 ? pct / 100 : pct),
                Input = (int)Math.Round(Math.Min(100000, Math.Max(0, Number(power.Str("input"), 0)))),
                Output = (int)Math.Round(Math.Min(100000, Math.Max(0, Number(power.Str("output"), 0))))
            };
        }
    }

    // MQTT 3.1.1, one read-only QoS 0 subscription. Windows verifies the TLS peer.
    internal sealed class Station
    {
        readonly Settings settings;
        readonly CancellationToken stop;
        readonly Action<Reading, string> notify;

        public Station(Settings settings, CancellationToken stop, Action<Reading, string> notify)
        {
            this.settings = settings;
            this.stop = stop;
            this.notify = notify;
        }

        public void Run()
        {
            while (!stop.IsCancellationRequested)
            {
                try
                {
                    notify(null, "Подключение к DJI Cloud…");
                    Listen(new Cloud(stop).Connection(settings));
                    continue;
                }
                catch (Exception ex)
                {
                    if (stop.IsCancellationRequested) return;
                    notify(null, (ex is CloudError ? ex.Message : "Нет связи с DJI Cloud.") + " Повтор через минуту.");
                }
                if (stop.WaitHandle.WaitOne(60000)) return;
            }
        }

        static void AddString(Stream payload, string text)
        {
            var data = Encoding.UTF8.GetBytes(text);
            if (data.Length > 65535) throw new InvalidDataException();
            payload.WriteByte((byte)(data.Length >> 8));
            payload.WriteByte((byte)data.Length);
            payload.Write(data, 0, data.Length);
        }

        static void Write(Stream stream, byte type, MemoryStream payload)
        {
            int length = (int)payload.Length;
            using (var packet = new MemoryStream())
            {
                packet.WriteByte(type);
                do
                {
                    int digit = length & 127;
                    length >>= 7;
                    packet.WriteByte((byte)(digit | (length > 0 ? 128 : 0)));
                } while (length != 0);
                payload.WriteTo(packet);
                stream.Write(packet.GetBuffer(), 0, (int)packet.Length);
            }
        }

        static int ReadByte(Stream stream)
        {
            int b = stream.ReadByte();
            if (b < 0) throw new EndOfStreamException();
            return b;
        }

        static byte[] Read(Stream stream, out int type)
        {
            type = ReadByte(stream);
            int length = 0;
            for (int shift = 0; ; shift += 7)
            {
                if (shift > 21) throw new InvalidDataException();
                int digit = ReadByte(stream);
                length |= (digit & 127) << shift;
                if ((digit & 128) == 0) break;
            }
            if (length > 1024 * 1024) throw new InvalidDataException();
            byte[] buffer = new byte[length];
            for (int pos = 0; pos < length; )
            {
                int n = stream.Read(buffer, pos, length - pos);
                if (n == 0) throw new EndOfStreamException();
                pos += n;
            }
            return buffer;
        }

        static void Subscribe(Stream stream, Map data, string topic)
        {
            using (var hello = new MemoryStream())
            {
                AddString(hello, "MQTT");
                hello.Write(new byte[] { 4, 0xc2, 0, 60 }, 0, 4);
                foreach (var key in new[] { "client_id", "user_uuid", "user_token" }) AddString(hello, data.Str(key));
                Write(stream, 0x10, hello);
            }
            int type;
            var reply = Read(stream, out type);
            if (type != 0x20 || reply.Length != 2 || reply[1] != 0)
                throw new CloudError("DJI не подтвердил подключение.");
            using (var subscription = new MemoryStream())
            {
                subscription.WriteByte(0);
                subscription.WriteByte(1);
                AddString(subscription, topic);
                subscription.WriteByte(0);
                Write(stream, 0x82, subscription);
            }
        }

        void Listen(Map data)
        {
            string host = data.Str("mqtt_domain").Trim();
            string topic = "forward/dy/thing/product/" + settings.Serial + "/property";
            using (var tcp = new TcpClient())
            using (stop.Register(tcp.Close))
            {
                var connect = tcp.ConnectAsync(host, 8883);
                if (!connect.Wait(20000, stop)) throw new TimeoutException();
                tcp.ReceiveTimeout = tcp.SendTimeout = 20000;
                using (var tls = new SslStream(tcp.GetStream(), false))
                {
                    tls.AuthenticateAsClient(host, null, SslProtocols.Tls12, true);
                    Subscribe(tls, data, topic);
                    notify(null, "Ожидание данных от станции…");
                    var until = DateTime.UtcNow.AddSeconds(Math.Max(60L, (long)data.Int("expire", 14400) - 900));
                    tls.ReadTimeout = 75000;
                    // SslStream supports one reader and one writer concurrently.
                    using (var timer = new Timer(delegate {
                        try
                        {
                            if (DateTime.UtcNow >= until) tcp.Close();
                            else tls.Write(new byte[] { 0xc0, 0 }, 0, 2);
                        }
                        catch (Exception) { tcp.Close(); }
                    }, null, 25000, 25000))
                    {
                        while (!stop.IsCancellationRequested && DateTime.UtcNow < until)
                        {
                            int type;
                            byte[] packet;
                            try { packet = Read(tls, out type); }
                            catch (Exception) { if (DateTime.UtcNow >= until) return; throw; }
                            if (type == 0x90 && (packet.Length != 3 || packet[2] != 0))
                                throw new CloudError("Станция недоступна. Проверьте серийный номер.");
                            if ((type & 0xf6) != 0x30 || packet.Length < 2) continue;
                            int length = (packet[0] << 8) | packet[1];
                            if (length + 2 > packet.Length || Encoding.UTF8.GetString(packet, 2, length) != topic) continue;
                            var reading = Reading.Parse(Encoding.UTF8.GetString(packet, 2 + length, packet.Length - 2 - length));
                            if (reading != null) notify(reading, null);
                        }
                    }
                }
            }
        }
    }
}
