using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Runtime.InteropServices;

namespace DjiPowerTray
{
    internal static class Battery
    {
        [DllImport("user32.dll")]
        static extern bool DestroyIcon(IntPtr hIcon);

        public static Color ColorFor(Mode state)
        {
            switch (state)
            {
                case Mode.Charging: return Color.FromArgb(52, 199, 121);
                case Mode.Discharging: return Color.FromArgb(255, 163, 50);
                case Mode.Idle: return Color.FromArgb(161, 176, 196);
                default: return Color.FromArgb(239, 83, 84);
            }
        }

        public static string Label(Mode state)
        {
            switch (state)
            {
                case Mode.Charging: return "Зарядка";
                case Mode.Discharging: return "Разрядка";
                case Mode.Idle: return "Ожидание";
                default: return "Нет свежих данных";
            }
        }

        static GraphicsPath Box(int x, int y, int w, int h, int radius)
        {
            var path = new GraphicsPath();
            int d = radius * 2;
            path.AddArc(x, y, d, d, 180, 90);
            path.AddArc(x + w - d, y, d, d, 270, 90);
            path.AddArc(x + w - d, y + h - d, d, d, 0, 90);
            path.AddArc(x, y + h - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        public static Bitmap Draw(int size, Mode state, int percent, bool showNumber = true)
        {
            var image = new Bitmap(size, size, PixelFormat.Format32bppArgb);
            using (var g = Graphics.FromImage(image))
            using (var color = new SolidBrush(ColorFor(state)))
            using (var dark = new SolidBrush(Color.FromArgb(20, 29, 41)))
            using (var body = Box(0, 3, 56, 58, 9))
            using (var inner = Box(4, 7, 48, 50, 6))
            using (var cap = Box(54, 20, 10, 24, 4))
            {
                g.SmoothingMode = SmoothingMode.AntiAlias;
                g.ScaleTransform(size / 64f, size / 64f);
                g.FillPath(color, cap);
                g.FillPath(color, body);
                g.FillPath(dark, inner);
                if (percent >= 0)
                {
                    g.SetClip(inner);
                    int height = (int)Math.Round(50.0 * percent / 100);
                    using (var fill = new SolidBrush(Color.FromArgb(176, color.Color)))
                        g.FillRectangle(fill, 4, 57 - height, 48, height);
                    g.ResetClip();
                    if (!showNumber) return image;
                }
                using (var digits = new GraphicsPath())
                using (var family = new FontFamily("Arial"))
                using (var outline = new Pen(dark, 4.7f) { LineJoin = LineJoin.Round })
                using (var transform = new Matrix())
                {
                    digits.AddString(percent < 0 ? "?" : percent.ToString(), family, (int)FontStyle.Bold,
                        48, Point.Empty, StringFormat.GenericTypographic);
                    RectangleF rect = digits.GetBounds();
                    float scale = Math.Min(38 / rect.Height, 50 / rect.Width);
                    transform.Translate(28, 32);
                    transform.Scale(scale, scale);
                    transform.Translate(-rect.X - rect.Width / 2, -rect.Y - rect.Height / 2);
                    digits.Transform(transform);
                    g.DrawPath(outline, digits);
                    g.FillPath(Brushes.White, digits);
                }
            }
            return image;
        }

        public static Icon Create(int size, Mode state, int percent)
        {
            using (var image = Draw(size, state, percent))
            {
                IntPtr handle = image.GetHicon();
                try { using (var temp = Icon.FromHandle(handle)) return (Icon)temp.Clone(); }
                finally { DestroyIcon(handle); }
            }
        }
    }
}
