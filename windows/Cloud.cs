using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace DjiPowerTray
{
    using Map = Dictionary<string, object>;

    internal sealed class CloudError : Exception
    {
        public CloudError(string message) : base(message) { }
    }

    internal sealed class Cloud
    {
        const string LoginBase = "https://account.dji.com/apis/apprest/v1/";
        const string Client = "android-1.5.16";
        const string AppKey = "43421d0a-c0bf-4467-9542-3159cc6000cb";
        readonly CookieContainer cookies = new CookieContainer();
        readonly string device = "dji-home-" + Id().Substring(0, 16);
        readonly CancellationToken cancel;
        string challenge, ticket;

        public readonly Dictionary<string, string> Devices = new Dictionary<string, string>();

        public Cloud(CancellationToken cancel) { this.cancel = cancel; }
        static string Id() { return Guid.NewGuid().ToString("N"); }

        void Sign(WebHeaderCollection headers)
        {
            string time = DateTimeOffset.UtcNow.ToUnixTimeSeconds().ToString(CultureInfo.InvariantCulture);
            string invoke = "DeviceId-Mc" + time + Id().Substring(0, 6);
            string material = "AppId-Mccr-appClientName-Mc" + Client + "DeviceId-Mc" + device
                + "InvokeId-Mc" + invoke + "Timestamp-Mc" + time;
            headers["ClientName-Mc"] = Client;
            headers["DeviceId-Mc"] = device;
            headers["AppId-Mc"] = "cr-app";
            headers["Timestamp-Mc"] = time;
            headers["InvokeId-Mc"] = invoke;
            using (var mac = new HMACSHA1(Encoding.UTF8.GetBytes(AppKey)))
                headers["Sign-Mc"] = Convert.ToBase64String(mac.ComputeHash(Encoding.UTF8.GetBytes(material)));
            headers["X-Risk-Version"] = "1.0";
            headers["X-DJI-SDK-Version"] = "1.0.0";
        }

        byte[] Request(string path, Settings session, Dictionary<string, string> form = null)
        {
            cancel.ThrowIfCancellationRequested();
            if (session != null && Array.IndexOf(Settings.Hosts, session.Host) < 0)
                throw new CloudError("Выберите сервер DJI из списка.");
            string url = session == null ? LoginBase + path : "https://" + session.Host + "/app/api/v1/" + path;
            var request = WebRequest.CreateHttp(url);
            request.Timeout = request.ReadWriteTimeout = 18000;
            request.AllowAutoRedirect = false;
            request.CookieContainer = cookies;
            request.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
            request.Accept = "application/json";
            request.UserAgent = "DJIHome/1.5.16 (Android)";
            if (session == null) Sign(request.Headers);
            else
            {
                request.Headers["x-member-token"] = session.Token;
                request.Headers["X-DJI-locale"] = session.Locale;
            }
            using (cancel.Register(request.Abort))
            {
                try
                {
                    if (form != null)
                    {
                        request.Method = "POST";
                        request.ContentType = "application/x-www-form-urlencoded";
                        var data = Encoding.UTF8.GetBytes(String.Join("&", form.Select(
                            pair => WebUtility.UrlEncode(pair.Key) + "=" + WebUtility.UrlEncode(pair.Value))));
                        request.ContentLength = data.Length;
                        try { using (var stream = request.GetRequestStream()) stream.Write(data, 0, data.Length); }
                        finally { Array.Clear(data, 0, data.Length); }
                    }
                    using (var response = (HttpWebResponse)request.GetResponse())
                    using (var stream = response.GetResponseStream())
                    using (var result = new MemoryStream())
                    {
                        if ((int)response.StatusCode / 100 != 2) throw new InvalidDataException();
                        var buffer = new byte[8192];
                        int n;
                        while ((n = stream.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            if (result.Length + n > 2097152) throw new InvalidDataException();
                            result.Write(buffer, 0, n);
                        }
                        return result.ToArray();
                    }
                }
                catch (WebException ex)
                {
                    using (var response = ex.Response as HttpWebResponse)
                    {
                        if (session != null && response != null &&
                            (response.StatusCode == HttpStatusCode.Unauthorized || response.StatusCode == HttpStatusCode.Forbidden))
                            throw new CloudError("DJI отклонил запрос. Войдите в аккаунт ещё раз.");
                    }
                    throw new CloudError("Нет связи с DJI. Проверьте подключение к интернету.");
                }
            }
        }

        Map Post(string action, Dictionary<string, string> form)
        {
            return Json.Parse(Encoding.UTF8.GetString(Request(action, null, form)));
        }

        public byte[] Captcha()
        {
            ticket = null;
            challenge = Id();
            return Request("vcode?srandom=" + challenge, null);
        }

        public Settings Login(string email, string password, string code, bool secondStep)
        {
            if (!secondStep)
            {
                var captcha = Post("validate_captcha", new Dictionary<string, string> {
                    { "captchaType", "imageCaptcha" }, { "captchaModule", "AppLogin" },
                    { "verificationCode", code }, { "srandom", challenge }
                });
                ticket = captcha.Child("data").Str("captchaTicket");
                if (captcha.Int("code", -1) != 0 || ticket.Length == 0)
                    throw new CloudError("Обновите картинку и введите символы с учётом регистра.");
            }
            var body = new Dictionary<string, string> {
                { "userName", email }, { "password", password }, { "captchaTicket", ticket }
            };
            if (secondStep) body["emailCode"] = body["verificationCode"] = code;
            var answer = Post("user_login", body);
            switch (answer.Int("code", -1))
            {
                case 553: case 556: return null;
                case 508: case 554: throw new CloudError("Слишком много попыток. Повторите вход позже.");
                case 523: case 524: case 601: case 605:
                    throw new CloudError("DJI отклонил капчу. Обновите картинку.");
                case 0: break;
                default: throw new CloudError(secondStep ? "Проверьте код подтверждения." : "Проверьте почту и пароль DJI.");
            }
            var settings = new Settings { Token = answer.Child("data").Str("token") };
            if (String.IsNullOrWhiteSpace(settings.Token))
                throw new CloudError("DJI не вернул данные для подключения.");
            foreach (string host in Settings.Hosts)
            {
                settings.Host = host;
                try { Connection(settings); }
                catch (Exception) { cancel.ThrowIfCancellationRequested(); continue; }
                foreach (var path in new[] { "homes", "users/devices/list" })
                {
                    try { Collect(Json.Parse(Encoding.UTF8.GetString(Request(path, settings)))); }
                    catch (Exception) { cancel.ThrowIfCancellationRequested(); }
                    if (Devices.Count != 0) break;
                }
                var matches = Devices.Where(p => p.Value.ToLowerInvariant().Contains("power") &&
                    p.Value.Contains("2000")).ToArray();
                if (matches.Length == 1) settings.Serial = matches[0].Key;
                else if (Devices.Count == 1) settings.Serial = Devices.First().Key;
                return settings;
            }
            throw new CloudError("Вход выполнен, но DJI Cloud не подтвердил доступ к станции.");
        }

        void Collect(object node)
        {
            var obj = node as Map;
            if (obj != null)
            {
                var serial = new[] { "sn", "device_sn", "deviceSn", "serial_number", "serialNumber" }
                    .Select(k => obj.Str(k).Trim()).FirstOrDefault(Settings.ValidSerial);
                if (serial != null && !Devices.ContainsKey(serial))
                    Devices[serial] = new[] { "name", "device_name", "deviceName", "product_name", "productName", "model" }
                        .Select(k => obj.Str(k)).FirstOrDefault(s => s.Length != 0) ?? "";
                foreach (var child in obj.Values) Collect(child);
            }
            else if (node is object[]) foreach (var item in (object[])node) Collect(item);
        }

        public Map Connection(Settings settings)
        {
            var root = Json.Parse(Encoding.UTF8.GetString(Request("users/auth/token?reason=mqtt", settings)));
            var result = root.Child("result");
            var code = result == null ? root.Str("result") : result.Str("code");
            if (code != "" && code != "0")
                throw new CloudError("DJI Cloud отклонил запрос. Проверьте регион и войдите снова.");
            var data = root.Child("data") ?? root;
            string host = data.Str("mqtt_domain").Trim();
            if (!host.EndsWith(".djigate.com", StringComparison.OrdinalIgnoreCase) ||
                Uri.CheckHostName(host) != UriHostNameType.Dns || data.Int("mqtt_port") != 8883 ||
                new[] { "client_id", "user_uuid", "user_token" }.Any(k => data.Str(k).Length == 0))
                throw new CloudError("DJI Cloud вернул неполные данные подключения.");
            return data;
        }
    }
}
