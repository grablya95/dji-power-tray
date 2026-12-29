using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace DjiPowerTray
{
    using Map = Dictionary<string, object>;

    internal static class Json
    {
        public static Map Parse(string text)
        {
            var reader = new JavaScriptSerializer { MaxJsonLength = 2097152, RecursionLimit = 48 };
            return reader.DeserializeObject(text) as Map ?? new Map();
        }

        public static object Get(this Map data, string name)
        {
            object value;
            return data != null && data.TryGetValue(name, out value) ? value : null;
        }

        public static Map Child(this Map data, string name) { return data.Get(name) as Map; }

        public static string Str(this Map data, string name)
        {
            return Convert.ToString(data.Get(name), CultureInfo.InvariantCulture) ?? "";
        }

        public static int Int(this Map data, string name, int fallback = 0)
        {
            int value;
            return Int32.TryParse(data.Str(name), NumberStyles.Integer, CultureInfo.InvariantCulture, out value)
                ? value : fallback;
        }
    }

    internal sealed class Settings
    {
        public static readonly string[] Hosts = { "home-api-vg.djigate.com", "home-api.djigate.com" };
        static readonly string Folder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "DjiPowerTray");
        static readonly string FileName = Path.Combine(Folder, "settings.json");

        public string Token = "", Serial = "", Locale = "en_US", Host = Hosts[0];

        public static bool ValidSerial(string serial)
        {
            return Regex.IsMatch(serial, @"\A[A-Za-z0-9_-]{6,32}\z");
        }

        public bool Valid
        {
            get
            {
                return ValidSerial(Serial) && Array.IndexOf(Hosts, Host) >= 0 &&
                    Regex.IsMatch(Locale, @"\A[a-zA-Z0-9_-]{2,20}\z") &&
                    Regex.IsMatch(Token, @"\A[!-~]{4,8192}\z");
            }
        }

        // Share the existing per-user DPAPI file with the original Windows widget.
        public static Settings Load()
        {
            try
            {
                if (!File.Exists(FileName)) return new Settings();
                var obj = Json.Parse(File.ReadAllText(FileName));
                var protectedData = Convert.FromBase64String(obj.Str("token_dpapi"));
                var raw = ProtectedData.Unprotect(protectedData, null, DataProtectionScope.CurrentUser);
                try
                {
                    var value = new Settings {
                        Token = Encoding.UTF8.GetString(raw), Serial = obj.Str("serial"),
                        Host = obj.Str("api_host"), Locale = obj.Str("locale")
                    };
                    if (value.Valid) return value;
                }
                finally { Array.Clear(raw, 0, raw.Length); }
            }
            catch (Exception) { /* The sign-in form lets the user reconnect. */ }
            return new Settings();
        }

        public void Save()
        {
            if (!Valid) throw new ArgumentException();
            Directory.CreateDirectory(Folder);
            var raw = Encoding.UTF8.GetBytes(Token);
            var tmp = Path.Combine(Folder, Path.GetRandomFileName());
            try
            {
                var data = new {
                    token_dpapi = Convert.ToBase64String(ProtectedData.Protect(raw, null, DataProtectionScope.CurrentUser)),
                    serial = Serial, locale = Locale, api_host = Host
                };
                File.WriteAllText(tmp, new JavaScriptSerializer().Serialize(data), new UTF8Encoding(false));
                if (File.Exists(FileName)) File.Replace(tmp, FileName, null);
                else File.Move(tmp, FileName);
            }
            finally
            {
                Array.Clear(raw, 0, raw.Length);
                if (File.Exists(tmp)) File.Delete(tmp);
            }
        }
    }
}
