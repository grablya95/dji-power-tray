using System;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace DjiPowerTray
{
    internal sealed class LoginWindow : Window
    {
        readonly CancellationTokenSource stop = new CancellationTokenSource();
        public readonly Cloud Client;
        public Settings Value { get; private set; }
        readonly TextBox email, password, code;
        readonly Label hint, feedback;
        readonly PictureBox picture;
        readonly Button refresh, submit;
        bool secondStep;

        public LoginWindow() : base("Вход в DJI", 446)
        {
            Client = new Cloud(stop.Token);
            Caption("Аккаунт DJI", 19, 12, 405, 35, 15, true);
            Caption("Пароль передаётся в DJI и не сохраняется на компьютере.", 19, 47, 410, 29, 9);
            Caption("Электронная почта", 20, 83, 408, 22);
            email = Field(22, 108, 404);
            Caption("Пароль", 20, 145, 408, 22);
            password = Field(22, 170, 404, true);
            picture = Place(new PictureBox { SizeMode = PictureBoxSizeMode.Zoom, BackColor = Paper },
                22, 213, 225, 58);
            refresh = ButtonAt("Обновить", 261, 224, 165);
            refresh.Click += delegate { LoadPicture(); };
            hint = Caption("Символы с картинки", 20, 276, 408, 24);
            code = Field(22, 304, 404);
            feedback = Caption("", 20, 335, 408, 46, 9);
            feedback.ForeColor = Color.Firebrick;
            var cancel = ButtonAt("Отмена", 22, 389, 102);
            cancel.DialogResult = DialogResult.Cancel;
            CancelButton = cancel;
            submit = ButtonAt("Войти", 252, 389, 174, true);
            submit.Click += Login;
            AcceptButton = submit;
            Shown += delegate { LoadPicture(); };
            ResumeLayout(true);
        }

        void Busy(bool busy)
        {
            email.Enabled = password.Enabled = !secondStep && !busy;
            refresh.Enabled = !busy;
            code.Enabled = submit.Enabled = !busy && (secondStep || picture.Image != null);
        }

        async void LoadPicture()
        {
            if (stop.IsCancellationRequested) return;
            secondStep = false;
            code.Clear();
            hint.Text = "Символы с картинки";
            refresh.Text = "Обновить";
            submit.Text = "Войти";
            picture.Visible = true;
            var old = picture.Image;
            picture.Image = null;
            if (old != null) old.Dispose();
            Busy(true);
            feedback.Text = "Загрузка картинки…";
            try
            {
                byte[] raw = await Task.Run(() => Client.Captcha());
                if (stop.IsCancellationRequested) return;
                using (var stream = new MemoryStream(raw))
                using (var image = Image.FromStream(stream)) picture.Image = new Bitmap(image);
                feedback.Text = "";
            }
            catch (Exception)
            {
                if (!stop.IsCancellationRequested) feedback.Text = "Не удалось загрузить картинку. Нажмите «Обновить».";
            }
            finally { if (!stop.IsCancellationRequested) Busy(false); }
        }

        async void Login(object sender, EventArgs e)
        {
            string user = email.Text.Trim(), secret = password.Text, answer = code.Text.Trim();
            if (user == "" || secret == "" || answer == "")
            {
                feedback.Text = "Заполните все поля.";
                return;
            }
            Busy(true);
            feedback.Text = "Выполняется вход…";
            try
            {
                var connected = await Task.Run(() => Client.Login(user, secret, answer, secondStep));
                if (stop.IsCancellationRequested) return;
                if (connected == null)
                {
                    secondStep = true;
                    picture.Visible = false;
                    refresh.Text = "Начать заново";
                    submit.Text = "Подтвердить";
                    hint.Text = "Код подтверждения DJI";
                    feedback.Text = "Введите код, полученный от DJI.";
                    code.Clear();
                    return;
                }
                Value = connected;
                DialogResult = DialogResult.OK;
            }
            catch (Exception ex)
            {
                if (!stop.IsCancellationRequested)
                    feedback.Text = ex is CloudError ? ex.Message : "Не удалось войти в DJI. Попробуйте ещё раз.";
            }
            finally
            {
                secret = null;
                if (!stop.IsCancellationRequested)
                {
                    Busy(false);
                    code.Focus();
                }
            }
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            stop.Cancel();
            password.Clear();
            if (picture.Image != null) picture.Image.Dispose();
            base.OnFormClosed(e);
        }
    }
}
