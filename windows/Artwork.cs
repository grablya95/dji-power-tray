// Build tool. Render the same forms and tray icons with sample readings, without opening a session.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Windows.Forms;

namespace DjiPowerTray
{
    internal class Artwork
    {
        [STAThread]
        static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Directory.CreateDirectory(args[0]);
            WriteIcon(Path.Combine(args[0], "Battery.ico"));
            if (args.Length < 2) return;
            Directory.CreateDirectory(args[1]);
            using (var status = new StatusWindow(delegate {}))
            {
                status.RefreshData(new Reading { Percent = 67, Input = 0, Output = 420 }, null);
                SaveForm(status, args[1], "windows-status.png");
            }
            using (var settings = new SettingsWindow(new Settings()))
                SaveForm(settings, args[1], "windows-settings.png");
            using (var strip = new Bitmap(720, 106))
            using (var g = Graphics.FromImage(strip))
            using (var label = new Font("Segoe UI", 16f, FontStyle.Regular, GraphicsUnit.Pixel))
            using (var text = new SolidBrush(Color.FromArgb(238, 241, 246)))
            using (var divider = new Pen(Color.FromArgb(60, 65, 72)))
            using (var format = new StringFormat { Alignment = StringAlignment.Center })
            {
                g.Clear(Color.FromArgb(28, 30, 34));
                g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
                var states = new[] { Mode.Charging, Mode.Discharging, Mode.Idle, Mode.Offline };
                var levels = new[] { 96, 67, 100, -1 };
                for (int i = 0; i < states.Length; i++)
                {
                    int x = 90 + i * 180;
                    if (i > 0) g.DrawLine(divider, x - 90, 17, x - 90, 89);
                    using (var icon = Battery.Draw(44, states[i], levels[i]))
                        g.DrawImageUnscaled(icon, x - 22, 14);
                    g.DrawString(Battery.Label(states[i]), label, text, new PointF(x, 65), format);
                }
                strip.Save(Path.Combine(args[1], "tray-icons.png"), ImageFormat.Png);
            }
        }

        static void SaveForm(Form form, string folder, string file)
        {
            form.FormBorderStyle = FormBorderStyle.None;
            form.ShowInTaskbar = false;
            form.Opacity = 0;
            form.Show();
            form.PerformLayout();
            using (var image = new Bitmap(form.Width, form.Height))
            {
                form.DrawToBitmap(image, form.ClientRectangle);
                image.Save(Path.Combine(folder, file), ImageFormat.Png);
            }
            form.Close();
        }

        static void WriteIcon(string path)
        {
            using (var image = Battery.Draw(64, Mode.Charging, 96))
            using (var icon = new MemoryStream())
            using (var writer = new BinaryWriter(File.Create(path)))
            {
                image.Save(icon, ImageFormat.Png);
                writer.Write((short)0);
                writer.Write((short)1);
                writer.Write((short)1);
                writer.Write(new byte[] { 64, 64, 0, 0 });
                writer.Write((short)1);
                writer.Write((short)32);
                writer.Write((int)icon.Length);
                writer.Write(22);
                writer.Write(icon.ToArray());
            }
        }
    }
}
