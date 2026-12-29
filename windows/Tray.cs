using System;
using System.Drawing;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("DJI Power Tray")]
[assembly: AssemblyProduct("DJI Power Tray")]
[assembly: AssemblyCompany("grablya95")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace DjiPowerTray
{
    internal sealed class Tray : ApplicationContext
    {
        readonly NotifyIcon tray = new NotifyIcon();
        readonly Control ui = new Control();
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer { Interval = 5000 };
        readonly ContextMenuStrip menu = new ContextMenuStrip();
        readonly ToolStripItem title;
        readonly RegisteredWaitHandle wake;
        CancellationTokenSource connection;
        Icon icon;
        Settings settings;
        Reading reading;
        StatusWindow status;
        SettingsWindow preferences;
        string note, iconKey;
        bool warned, closing;

        [STAThread]
        static void Main()
        {
            bool first;
            using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\DjiPowerTray.Show", out first))
            {
                if (!first) { show.Set(); return; }
                System.Net.ServicePointManager.SecurityProtocol = System.Net.SecurityProtocolType.Tls12;
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var app = new Tray(show)) Application.Run(app);
            }
        }

        Tray(EventWaitHandle show)
        {
            var handle = ui.Handle;
            wake = ThreadPool.RegisterWaitForSingleObject(show, delegate { Post(Open); }, null, -1, false);
            title = menu.Items.Add("DJI Power 2000");
            title.Enabled = false;
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Открыть статус", null, delegate { Open(); });
            menu.Items.Add("Настройки DJI Cloud", null, delegate { Configure(); });
            menu.Items.Add("Переподключить", null, delegate { if (settings.Valid) Connect(); else Configure(); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Выход", null, delegate { ExitThread(); });
            tray.ContextMenuStrip = menu;
            tray.MouseClick += delegate(object sender, MouseEventArgs e) {
                if (e.Button == MouseButtons.Left) Open();
            };
            tray.BalloonTipClicked += delegate { Open(); };
            settings = Settings.Load();
            note = "Настройте подключение";
            Refresh();
            tray.Visible = true;
            timer.Tick += delegate { Refresh(); };
            timer.Start();
            if (settings.Valid) Connect();
            else Post(Configure);
        }

        void Post(Action action)
        {
            try { ui.BeginInvoke((Action)delegate { if (!closing) action(); }); }
            catch (InvalidOperationException) { /* Application is exiting. */ }
        }

        void Connect()
        {
            if (connection != null) connection.Cancel();
            var session = connection = new CancellationTokenSource();
            var worker = new Station(settings, session.Token, delegate(Reading value, string message) {
                Post(delegate {
                    if (connection != session) return;
                    note = message;
                    if (value != null)
                    {
                        reading = value;
                        if (value.Percent > 8) warned = false;
                        if (value.Percent <= 5 && !warned)
                        {
                            tray.ShowBalloonTip(10000, "DJI Power 2000 — низкий заряд",
                                "Осталось " + value.Percent + "% заряда. Сохраните работу.", ToolTipIcon.Warning);
                            warned = true;
                        }
                    }
                    Refresh();
                });
            });
            new Thread(new ThreadStart(delegate {
                try { worker.Run(); }
                finally { Post(delegate { if (connection != session) session.Dispose(); }); }
            })) { IsBackground = true, Name = "DJI Cloud" }.Start();
        }

        void Refresh()
        {
            var state = reading == null ? Mode.Offline : reading.State;
            int percent = state == Mode.Offline ? -1 : reading.Percent;
            string caption = percent < 0 ? note ?? Battery.Label(state) :
                percent + "% · " + Battery.Label(state);
            string hint = "DJI Power 2000 · " + caption;
            title.Text = percent < 0 ? "DJI Power 2000" : hint;
            if (percent >= 0)
            {
                if (state == Mode.Discharging) hint += " " + reading.Remaining;
                hint += "\nВход " + reading.Input + " Вт · Выход " + reading.Output + " Вт";
            }
            if (hint.Length > 63) hint = hint.Substring(0, 62) + "…";
            if (tray.Text != hint) tray.Text = hint;
            int size = Math.Max(16, SystemInformation.SmallIconSize.Width);
            string key = state + "/" + percent + "/" + size;
            if (key != iconKey)
            {
                var previous = icon;
                icon = Battery.Create(size, state, percent);
                tray.Icon = icon;
                if (previous != null) previous.Dispose();
                iconKey = key;
            }
            if (status != null && !status.IsDisposed) status.RefreshData(reading, note);
        }

        void Open()
        {
            if (!settings.Valid || preferences != null) { Configure(); return; }
            if (status == null || status.IsDisposed)
            {
                status = new StatusWindow(Configure);
                status.RefreshData(reading, note);
                status.Show();
            }
            if (status.WindowState == FormWindowState.Minimized) status.WindowState = FormWindowState.Normal;
            status.Activate();
        }

        void Configure()
        {
            if (preferences != null) { preferences.Activate(); return; }
            using (var dialog = new SettingsWindow(settings))
            {
                preferences = dialog;
                try
                {
                    if (dialog.ShowDialog() != DialogResult.OK || closing) return;
                    if (settings.Serial != dialog.Value.Serial) warned = false;
                    settings = dialog.Value;
                    reading = null;
                    Connect();
                }
                finally { preferences = null; }
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && !closing)
            {
                closing = true;
                wake.Unregister(null);
                if (connection != null) connection.Cancel();
                timer.Dispose();
                tray.Visible = false;
                tray.Dispose();
                if (icon != null) icon.Dispose();
                menu.Dispose();
                ui.Dispose();
                if (status != null) status.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
