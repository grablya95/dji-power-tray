using System;
using System.Drawing;
using System.Windows.Forms;

namespace DjiPowerTray
{
    internal class Window : Form
    {
        protected static readonly Color Ink = Color.FromArgb(25, 39, 56);
        protected static readonly Color Soft = Color.FromArgb(85, 103, 122);
        protected static readonly Color Accent = Color.FromArgb(0, 114, 91);
        protected static readonly Color Paper = Color.FromArgb(241, 245, 249);

        protected Window(string title, int height)
        {
            SuspendLayout();
            AutoScaleDimensions = new SizeF(96, 96);
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = new Font("Segoe UI", 10);
            BackColor = Color.White;
            ForeColor = Ink;
            Text = title;
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedSingle;
            MaximizeBox = false;
            ClientSize = new Size(448, height);
            Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        }

        protected T Place<T>(T element, int x, int y, int w, int h) where T : Control
        {
            element.SetBounds(x, y, w, h);
            Controls.Add(element);
            return element;
        }

        protected Label Caption(string text, int x, int y, int w, int h, float size = 10, bool bold = false)
        {
            return Place(new Label {
                Text = text, UseMnemonic = false, TextAlign = ContentAlignment.MiddleLeft,
                Font = new Font("Segoe UI", size, bold ? FontStyle.Bold : FontStyle.Regular),
                ForeColor = bold ? Ink : Soft
            }, x, y, w, h);
        }

        protected Button ButtonAt(string title, int x, int y, int width, bool primary = false)
        {
            var button = Place(new Button {
                Text = title, FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
                BackColor = primary ? Accent : Paper, ForeColor = primary ? Color.White : Ink
            }, x, y, width, 36);
            button.FlatAppearance.BorderSize = 0;
            button.FlatAppearance.MouseOverBackColor = primary ? Color.Teal : Color.FromArgb(223, 231, 239);
            return button;
        }

        protected TextBox Field(int x, int y, int width, bool secret = false)
        {
            return Place(new TextBox { UseSystemPasswordChar = secret, ShortcutsEnabled = true,
                Font = new Font("Segoe UI", 11) }, x, y, width, 28);
        }
    }

    internal sealed class StatusWindow : Window
    {
        readonly Label pct, state, runtime, input, output, updated;
        readonly PictureBox battery;
        string lastImage;

        public StatusWindow(Action configure) : base("DJI Power Tray", 320)
        {
            Caption("DJI Power 2000", 20, 13, 230, 30, 13, true);
            updated = Caption("", 241, 16, 184, 26, 9);
            updated.TextAlign = ContentAlignment.MiddleRight;
            battery = Place(new PictureBox { SizeMode = PictureBoxSizeMode.Zoom }, 22, 58, 72, 72);
            pct = Caption("—", 101, 46, 167, 84, 36, true);
            state = Caption("", 253, 73, 174, 35, 11, true);
            state.TextAlign = ContentAlignment.MiddleRight;
            runtime = Caption("", 20, 130, 408, 38, 12, true);
            input = Metric("Вход", 22);
            output = Metric("Выход", 230);
            ButtonAt("Настройки", 22, 264, 126).Click += delegate { configure(); };
            var close = ButtonAt("Закрыть", 305, 264, 121, true);
            close.Click += delegate { Close(); };
            CancelButton = close;
            ResumeLayout(true);
        }

        Label Metric(string title, int x)
        {
            var heading = Caption("   " + title, x, 178, 196, 26, 9);
            var value = Caption("", x, 204, 196, 38, 14, true);
            heading.BackColor = value.BackColor = Paper;
            return value;
        }

        public void RefreshData(Reading reading, string message)
        {
            var mode = reading == null ? Mode.Offline : reading.State;
            bool online = mode != Mode.Offline;
            int percent = online ? reading.Percent : -1;
            string key = mode.ToString() + percent;
            if (key != lastImage)
            {
                var old = battery.Image;
                battery.Image = Battery.Draw(144, mode, percent, false);
                if (old != null) old.Dispose();
                lastImage = key;
            }
            pct.Text = online ? percent + "%" : "—";
            state.Text = Battery.Label(mode);
            state.ForeColor = mode == Mode.Charging ? Accent : mode == Mode.Discharging ?
                Color.FromArgb(166, 81, 0) : online ? Soft : Color.Firebrick;
            updated.Text = reading == null ? "" : "Обновлено в " + reading.Seen.ToLocalTime().ToString("HH:mm:ss");
            runtime.Text = !online ? (message ?? "Нет данных дольше трёх минут") :
                mode == Mode.Discharging ? "До разряда  " + reading.Remaining :
                mode == Mode.Charging ? "Станция заряжается" : "Заряд не расходуется";
            if (!online && runtime.Text.Length > 42) runtime.Font = SmallMessage;
            else runtime.Font = NormalMessage;
            input.Text = "  " + (online ? reading.Input + " Вт" : "—");
            output.Text = "  " + (online ? reading.Output + " Вт" : "—");
        }

        static readonly Font SmallMessage = new Font("Segoe UI", 9);
        static readonly Font NormalMessage = new Font("Segoe UI", 12, FontStyle.Bold);

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            if (battery.Image != null) battery.Image.Dispose();
            base.OnFormClosed(e);
        }
    }

    internal sealed class SettingsWindow : Window
    {
        readonly Label status;
        readonly TextBox token, locale;
        readonly ComboBox serial, server;
        string savedToken;
        public Settings Value { get; private set; }

        public SettingsWindow(Settings current) : base("Настройки DJI Power Tray", 436)
        {
            savedToken = current.Token;
            Caption("Подключение к DJI Cloud", 19, 13, 408, 40, 15, true);
            ButtonAt("Войти в DJI…", 22, 65, 140, true).Click += SignIn;
            status = Caption(current.Valid ? "Данные входа уже сохранены." :
                "Используйте аккаунт, к которому привязана станция.", 174, 51, 252, 64, 9);
            Caption("Серийный номер станции", 20, 123, 402, 24, 10, true);
            serial = Place(new ComboBox { Text = current.Serial, MaxLength = 32 }, 22, 151, 404, 28);
            Caption("DJI Home → Power 2000 → Сведения об устройстве", 20, 181, 410, 24, 9);
            Caption("Токен для ручного входа", 20, 218, 400, 24, 10, true);
            token = Field(22, 247, 404, true);
            Caption("После входа через DJI оставьте поле пустым.", 20, 274, 409, 25, 9);
            Caption("Сервер DJI", 20, 310, 260, 22);
            Caption("Язык API", 318, 310, 103, 22);
            server = Place(new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList }, 22, 336, 280, 27);
            server.Items.AddRange(Settings.Hosts);
            server.SelectedItem = current.Host;
            locale = Field(320, 336, 106);
            locale.Text = current.Locale;
            var cancel = ButtonAt("Отмена", 22, 381, 100);
            cancel.DialogResult = DialogResult.Cancel;
            CancelButton = cancel;
            var save = ButtonAt("Сохранить и подключить", 198, 381, 228, true);
            save.Click += Save;
            AcceptButton = save;
            ResumeLayout(true);
        }

        void SignIn(object sender, EventArgs e)
        {
            using (var dialog = new LoginWindow())
            {
                if (dialog.ShowDialog(this) != DialogResult.OK) return;
                savedToken = dialog.Value.Token;
                token.Clear();
                server.SelectedItem = dialog.Value.Host;
                serial.Items.Clear();
                foreach (var s in dialog.Client.Devices.Keys) serial.Items.Add(s);
                serial.Text = dialog.Value.Serial;
                status.Text = serial.Text.Length > 0 ? "Станция найдена. Проверьте серийный номер." :
                    serial.Items.Count > 0 ? "Выберите станцию из списка." : "Введите серийный номер из DJI Home.";
            }
        }

        void Save(object sender, EventArgs e)
        {
            var value = new Settings {
                Serial = serial.Text.Trim(), Host = (string)server.SelectedItem,
                Locale = locale.Text.Trim() == "" ? "en_US" : locale.Text.Trim(),
                Token = token.Text.Trim() == "" ? savedToken : token.Text.Trim()
            };
            if (!value.Valid)
            {
                string message = value.Token.Length == 0 ? "Войдите в DJI или укажите токен." :
                    !Settings.ValidSerial(value.Serial) ? "Проверьте серийный номер станции." :
                    "Проверьте токен и язык API.";
                MessageBox.Show(this, message, Text, MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }
            try { value.Save(); }
            catch (Exception)
            {
                MessageBox.Show(this, "Не удалось сохранить настройки в профиле Windows.", Text);
                return;
            }
            Value = value;
            DialogResult = DialogResult.OK;
        }
    }
}
