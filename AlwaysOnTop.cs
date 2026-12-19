// AlwaysOnTop: mirror a region of any window into a small always-on-top overlay.
// Uses the Windows DWM thumbnail API (same tech as taskbar previews), so the
// mirrored region is live, GPU composited and keeps playing while the source
// window is behind other windows.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace AlwaysOnTop
{
    // ------------------------------------------------------------------ Native
    static class Native
    {
        [StructLayout(LayoutKind.Sequential)]
        public struct RECT
        {
            public int Left, Top, Right, Bottom;
            public RECT(Rectangle r) { Left = r.Left; Top = r.Top; Right = r.Right; Bottom = r.Bottom; }
            public Rectangle ToRectangle() { return Rectangle.FromLTRB(Left, Top, Right, Bottom); }
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct SIZE { public int cx, cy; }

        [StructLayout(LayoutKind.Sequential)]
        public struct DWM_THUMBNAIL_PROPERTIES
        {
            public int dwFlags;
            public RECT rcDestination;
            public RECT rcSource;
            public byte opacity;
            [MarshalAs(UnmanagedType.Bool)] public bool fVisible;
            [MarshalAs(UnmanagedType.Bool)] public bool fSourceClientAreaOnly;
        }

        public const int DWM_TNP_RECTDESTINATION = 0x1;
        public const int DWM_TNP_RECTSOURCE = 0x2;
        public const int DWM_TNP_OPACITY = 0x4;
        public const int DWM_TNP_VISIBLE = 0x8;
        public const int DWM_TNP_SOURCECLIENTAREAONLY = 0x10;

        public const int DWMWA_EXTENDED_FRAME_BOUNDS = 9;
        public const int DWMWA_CLOAKED = 14;

        public const int GWL_EXSTYLE = -20;
        public const int WS_EX_TOOLWINDOW = 0x80;
        public const int WS_EX_APPWINDOW = 0x40000;
        public const int WS_EX_TRANSPARENT = 0x20;
        public const uint GW_OWNER = 4;
        public const int SW_RESTORE = 9;

        public const int WM_NCHITTEST = 0x84;
        public const int WM_NCLBUTTONDOWN = 0xA1;
        public const int WM_SIZING = 0x214;
        public const int WM_HOTKEY = 0x312;

        public const int HTCLIENT = 1, HTCAPTION = 2, HTLEFT = 10, HTRIGHT = 11, HTTOP = 12,
            HTTOPLEFT = 13, HTTOPRIGHT = 14, HTBOTTOM = 15, HTBOTTOMLEFT = 16, HTBOTTOMRIGHT = 17;

        public const uint MOD_ALT = 0x1, MOD_CONTROL = 0x2, MOD_NOREPEAT = 0x4000;

        public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

        [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
        [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr hWnd, int index);
        [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint cmd);
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern bool ReleaseCapture();
        [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);
        [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr hWnd, int id, uint mods, uint vk);
        [DllImport("user32.dll")] public static extern bool UnregisterHotKey(IntPtr hWnd, int id);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hWnd, int attr, out RECT value, int size);
        [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hWnd, int attr, out int value, int size);
        [DllImport("dwmapi.dll")] public static extern int DwmRegisterThumbnail(IntPtr dest, IntPtr src, out IntPtr thumb);
        [DllImport("dwmapi.dll")] public static extern int DwmUnregisterThumbnail(IntPtr thumb);
        [DllImport("dwmapi.dll")] public static extern int DwmUpdateThumbnailProperties(IntPtr thumb, ref DWM_THUMBNAIL_PROPERTIES props);
        [DllImport("dwmapi.dll")] public static extern int DwmQueryThumbnailSourceSize(IntPtr thumb, out SIZE size);

        public static string GetTitle(IntPtr hWnd)
        {
            int len = GetWindowTextLength(hWnd);
            if (len <= 0) return "";
            StringBuilder sb = new StringBuilder(len + 1);
            GetWindowText(hWnd, sb, sb.Capacity);
            return sb.ToString();
        }

        // Visible bounds of a window on screen (without the invisible resize borders).
        public static Rectangle GetFrameBounds(IntPtr hWnd)
        {
            RECT r;
            if (DwmGetWindowAttribute(hWnd, DWMWA_EXTENDED_FRAME_BOUNDS, out r, Marshal.SizeOf(typeof(RECT))) == 0)
                return r.ToRectangle();
            GetWindowRect(hWnd, out r);
            return r.ToRectangle();
        }

        public static bool IsCloaked(IntPtr hWnd)
        {
            int cloaked;
            return DwmGetWindowAttribute(hWnd, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0;
        }
    }

    static class Ui
    {
        static float scale = -1;
        public static int S(int v)
        {
            if (scale < 0)
            {
                using (Graphics g = Graphics.FromHwnd(IntPtr.Zero)) scale = g.DpiX / 96f;
            }
            return (int)Math.Round(v * scale);
        }

        public static Icon MakeIcon()
        {
            using (Bitmap bmp = new Bitmap(32, 32))
            {
                using (Graphics g = Graphics.FromImage(bmp))
                {
                    g.SmoothingMode = SmoothingMode.AntiAlias;
                    g.Clear(Color.Transparent);
                    using (GraphicsPath p = RoundRect(new Rectangle(1, 4, 30, 24), 5))
                    using (Brush b = new SolidBrush(Color.FromArgb(40, 44, 52)))
                        g.FillPath(b, p);
                    using (GraphicsPath p = RoundRect(new Rectangle(14, 14, 15, 11), 3))
                    using (Brush b = new SolidBrush(Color.FromArgb(0, 150, 255)))
                        g.FillPath(b, p);
                }
                return Icon.FromHandle(bmp.GetHicon());
            }
        }

        public static GraphicsPath RoundRect(Rectangle r, int radius)
        {
            int d = radius * 2;
            GraphicsPath p = new GraphicsPath();
            p.AddArc(r.X, r.Y, d, d, 180, 90);
            p.AddArc(r.Right - d, r.Y, d, d, 270, 90);
            p.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
            p.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
            p.CloseFigure();
            return p;
        }
    }

    // ------------------------------------------------------------ Window picker
    class PickerForm : Form
    {
        ListView list;
        public IntPtr SelectedWindow = IntPtr.Zero;

        public PickerForm(Icon icon)
        {
            Text = "Always On Top - pick a window";
            Icon = icon;
            Font = SystemFonts.MessageBoxFont;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(Ui.S(680), Ui.S(440));
            MinimumSize = new Size(Ui.S(400), Ui.S(300));
            TopMost = true;
            KeyPreview = true;

            Label hint = new Label();
            hint.Dock = DockStyle.Top;
            hint.AutoSize = false;
            hint.Height = Ui.S(48);
            hint.Padding = new Padding(Ui.S(10), Ui.S(8), Ui.S(10), 0);
            hint.Text = "1. Double-click the window you want to watch (e.g. your Chrome window with the video).\n" +
                        "2. Then drag a rectangle around the part you want to keep on top.";

            list = new ListView();
            list.Dock = DockStyle.Fill;
            list.View = View.Details;
            list.FullRowSelect = true;
            list.MultiSelect = false;
            list.HideSelection = false;
            list.Columns.Add("Window", Ui.S(470));
            list.Columns.Add("App", Ui.S(170));
            list.DoubleClick += delegate { Choose(); };

            FlowLayoutPanel buttons = new FlowLayoutPanel();
            buttons.Dock = DockStyle.Bottom;
            buttons.FlowDirection = FlowDirection.RightToLeft;
            buttons.AutoSize = true;
            buttons.Padding = new Padding(Ui.S(6));

            Button cancel = MakeButton("Cancel");
            cancel.Click += delegate { DialogResult = DialogResult.Cancel; Close(); };
            Button ok = MakeButton("Select");
            ok.Click += delegate { Choose(); };
            Button refresh = MakeButton("Refresh");
            refresh.Click += delegate { Populate(); };
            buttons.Controls.Add(cancel);
            buttons.Controls.Add(ok);
            buttons.Controls.Add(refresh);

            Controls.Add(list);
            Controls.Add(buttons);
            Controls.Add(hint);

            AcceptButton = ok;
            CancelButton = cancel;
            Load += delegate { Populate(); };
        }

        Button MakeButton(string text)
        {
            Button b = new Button();
            b.Text = text;
            b.AutoSize = true;
            b.MinimumSize = new Size(Ui.S(90), Ui.S(30));
            return b;
        }

        void Choose()
        {
            if (list.SelectedItems.Count == 0) return;
            SelectedWindow = (IntPtr)list.SelectedItems[0].Tag;
            DialogResult = DialogResult.OK;
            Close();
        }

        void Populate()
        {
            list.BeginUpdate();
            list.Items.Clear();
            uint myPid = (uint)Process.GetCurrentProcess().Id;
            Dictionary<uint, string> names = new Dictionary<uint, string>();

            Native.EnumWindows(delegate(IntPtr h, IntPtr l)
            {
                if (!Native.IsWindowVisible(h)) return true;
                string title = Native.GetTitle(h);
                if (title.Length == 0 || title == "Program Manager") return true;
                if (Native.GetWindow(h, Native.GW_OWNER) != IntPtr.Zero) return true;
                int ex = Native.GetWindowLong(h, Native.GWL_EXSTYLE);
                if ((ex & Native.WS_EX_TOOLWINDOW) != 0 && (ex & Native.WS_EX_APPWINDOW) == 0) return true;
                if (Native.IsCloaked(h)) return true;
                uint pid;
                Native.GetWindowThreadProcessId(h, out pid);
                if (pid == myPid) return true;

                string app;
                if (!names.TryGetValue(pid, out app))
                {
                    try { app = Process.GetProcessById((int)pid).ProcessName; }
                    catch { app = "?"; }
                    names[pid] = app;
                }
                ListViewItem it = new ListViewItem(title);
                it.SubItems.Add(app);
                it.Tag = h;
                list.Items.Add(it);
                return true;
            }, IntPtr.Zero);

            list.EndUpdate();
            if (list.Items.Count > 0) list.Items[0].Selected = true;
            list.Focus();
        }
    }

    // ---------------------------------------------------------- Region selector
    class RegionSelector : Form
    {
        Bitmap shot;
        Point start;
        bool dragging;
        Rectangle sel = Rectangle.Empty;
        public Rectangle Selection { get { return sel; } }

        public RegionSelector(Bitmap screenshot, Rectangle screenBounds)
        {
            shot = screenshot;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            Bounds = screenBounds;
            TopMost = true;
            ShowInTaskbar = false;
            DoubleBuffered = true;
            Cursor = Cursors.Cross;
            KeyPreview = true;
            Font = new Font(SystemFonts.MessageBoxFont.FontFamily, 11f);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            Activate();
        }

        protected override void OnKeyDown(KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Escape) { DialogResult = DialogResult.Cancel; Close(); }
            else if (e.KeyCode == Keys.Enter)
            {
                if (sel.Width < 16 || sel.Height < 16) sel = ClientRectangle;
                DialogResult = DialogResult.OK;
                Close();
            }
            base.OnKeyDown(e);
        }

        protected override void OnMouseDown(MouseEventArgs e)
        {
            if (e.Button == MouseButtons.Right) { DialogResult = DialogResult.Cancel; Close(); return; }
            if (e.Button != MouseButtons.Left) return;
            dragging = true;
            start = Clamp(e.Location);
            sel = new Rectangle(start, Size.Empty);
            Invalidate();
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            if (!dragging) return;
            Point p = Clamp(e.Location);
            sel = Rectangle.FromLTRB(Math.Min(start.X, p.X), Math.Min(start.Y, p.Y),
                                     Math.Max(start.X, p.X), Math.Max(start.Y, p.Y));
            Invalidate();
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            if (!dragging || e.Button != MouseButtons.Left) return;
            dragging = false;
            if (sel.Width >= 16 && sel.Height >= 16) { DialogResult = DialogResult.OK; Close(); }
            else { sel = Rectangle.Empty; Invalidate(); }
        }

        Point Clamp(Point p)
        {
            return new Point(Math.Max(0, Math.Min(ClientSize.Width, p.X)),
                             Math.Max(0, Math.Min(ClientSize.Height, p.Y)));
        }

        protected override void OnPaintBackground(PaintEventArgs e) { }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.DrawImageUnscaled(shot, 0, 0);

            using (Region dim = new Region(ClientRectangle))
            using (Brush b = new SolidBrush(Color.FromArgb(130, 0, 0, 0)))
            {
                if (sel.Width > 0 && sel.Height > 0) dim.Exclude(sel);
                g.FillRegion(b, dim);
            }

            if (sel.Width > 0 && sel.Height > 0)
            {
                using (Pen pen = new Pen(Color.FromArgb(0, 150, 255), 2))
                    g.DrawRectangle(pen, sel.X, sel.Y, sel.Width - 1, sel.Height - 1);
                string size = sel.Width + " x " + sel.Height;
                g.DrawString(size, Font, Brushes.White, sel.X + 4, Math.Max(0, sel.Y - Font.Height - 4));
            }

            string msg = "Drag to select the area to keep on top.   Enter = whole window   Esc = cancel";
            g.SmoothingMode = SmoothingMode.AntiAlias;
            SizeF ms = g.MeasureString(msg, Font);
            int pad = Ui.S(10);
            Rectangle box = new Rectangle((int)(ClientSize.Width - ms.Width) / 2 - pad, Ui.S(16),
                                          (int)ms.Width + pad * 2, (int)ms.Height + pad);
            using (GraphicsPath p = Ui.RoundRect(box, Ui.S(6)))
            using (Brush b = new SolidBrush(Color.FromArgb(210, 20, 22, 26)))
                g.FillPath(b, p);
            g.DrawString(msg, Font, Brushes.White, box.X + pad, box.Y + pad / 2);
        }
    }

    // ------------------------------------------------------------------ Overlay
    class Overlay : Form
    {
        readonly App app;
        IntPtr source = IntPtr.Zero;
        IntPtr thumb = IntPtr.Zero;
        Rectangle srcRect;            // region in the source window's thumbnail coordinates
        double aspect = 16.0 / 9.0;
        bool clickThrough;
        double userOpacity = 1.0;
        NotifyIcon tray;
        ToolStripMenuItem clickItem, showItem;
        System.Windows.Forms.Timer watch;

        const int HK_CLICK = 1, HK_HIDE = 2;

        public bool HasSource { get { return source != IntPtr.Zero; } }
        public IntPtr Source { get { return source; } }

        public Overlay(App owner, Icon icon)
        {
            app = owner;
            Text = "Always On Top";
            Icon = icon;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = true;
            TopMost = true;
            BackColor = Color.Black;
            DoubleBuffered = true;
            Font = SystemFonts.MessageBoxFont;
            MinimumSize = new Size(1, 1);

            ContextMenuStrip menu = new ContextMenuStrip();
            menu.Items.Add("Select a different area", null, delegate { app.SelectArea(source); });
            menu.Items.Add("Pick another window", null, delegate { app.ShowPicker(); });
            menu.Items.Add(new ToolStripSeparator());

            ToolStripMenuItem op = new ToolStripMenuItem("Opacity");
            foreach (int pct in new int[] { 100, 90, 75, 60, 40 })
            {
                int v = pct;
                op.DropDownItems.Add(pct + "%", null, delegate { SetOpacity(v / 100.0); });
            }
            menu.Items.Add(op);
            menu.Items.Add("Original size (1:1)", null, delegate { ResizeKeepCenter(srcRect.Width); });

            clickItem = new ToolStripMenuItem("Click-through   (Ctrl+Alt+T)");
            clickItem.Click += delegate { SetClickThrough(!clickThrough); };
            menu.Items.Add(clickItem);
            showItem = new ToolStripMenuItem("Hide   (Ctrl+Alt+H)");
            showItem.Click += delegate { ToggleVisible(); };
            menu.Items.Add(showItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Exit", null, delegate { app.Quit(); });
            menu.Opening += delegate
            {
                clickItem.Checked = clickThrough;
                showItem.Text = Visible ? "Hide   (Ctrl+Alt+H)" : "Show   (Ctrl+Alt+H)";
            };
            ContextMenuStrip = menu;

            tray = new NotifyIcon();
            tray.Icon = icon;
            tray.Text = "Always On Top";
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += delegate { ToggleVisible(); };
            tray.Visible = true;

            watch = new System.Windows.Forms.Timer();
            watch.Interval = 1000;
            watch.Tick += delegate
            {
                if (source != IntPtr.Zero && !Native.IsWindow(source))
                {
                    watch.Stop();
                    ClearSource();
                    Hide();
                    tray.ShowBalloonTip(3000, "Always On Top", "The source window was closed.", ToolTipIcon.Info);
                    app.ShowPicker();
                }
            };
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                if (clickThrough) cp.ExStyle |= Native.WS_EX_TRANSPARENT;
                return cp;
            }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            Native.RegisterHotKey(Handle, HK_CLICK, Native.MOD_CONTROL | Native.MOD_ALT | Native.MOD_NOREPEAT, (uint)Keys.T);
            Native.RegisterHotKey(Handle, HK_HIDE, Native.MOD_CONTROL | Native.MOD_ALT | Native.MOD_NOREPEAT, (uint)Keys.H);
            if (source != IntPtr.Zero) RegisterThumb();
        }

        protected override void OnHandleDestroyed(EventArgs e)
        {
            Native.UnregisterHotKey(Handle, HK_CLICK);
            Native.UnregisterHotKey(Handle, HK_HIDE);
            UnregisterThumb();
            base.OnHandleDestroyed(e);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; BeginInvoke((MethodInvoker)delegate { app.Quit(); }); return; }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing && tray != null) { tray.Visible = false; tray.Dispose(); tray = null; }
            base.Dispose(disposing);
        }

        // screenSel is in screen pixels, as selected over the source window.
        public bool SetSource(IntPtr hwnd, Rectangle screenSel)
        {
            bool first = source == IntPtr.Zero;
            UnregisterThumb();
            source = hwnd;
            if (!RegisterThumb()) { source = IntPtr.Zero; return false; }

            // The thumbnail's coordinate origin is the source window's full rect. Figure out which
            // rect that is by comparing sizes (it differs between Windows versions / maximized state).
            Native.SIZE ss;
            Native.DwmQueryThumbnailSourceSize(thumb, out ss);
            Native.RECT wr;
            Native.GetWindowRect(hwnd, out wr);
            Rectangle win = wr.ToRectangle();
            Rectangle frame = Native.GetFrameBounds(hwnd);
            Point origin = win.Location;
            if (!(ss.cx == win.Width && ss.cy == win.Height) && ss.cx == frame.Width && ss.cy == frame.Height)
                origin = frame.Location;

            srcRect = new Rectangle(screenSel.X - origin.X, screenSel.Y - origin.Y, screenSel.Width, screenSel.Height);
            aspect = srcRect.Width / (double)srcRect.Height;

            Rectangle wa = Screen.FromPoint(Cursor.Position).WorkingArea;
            if (first)
            {
                int w = Math.Min(srcRect.Width, (int)(wa.Width * 0.35));
                int h = (int)Math.Round(w / aspect);
                if (h > wa.Height * 0.5) { h = (int)(wa.Height * 0.5); w = (int)Math.Round(h * aspect); }
                int m = Ui.S(24);
                Bounds = new Rectangle(wa.Right - w - m, wa.Bottom - h - m, w, h);
            }
            else
            {
                int w = Width;
                Size = new Size(w, (int)Math.Round(w / aspect));
            }

            string t = Native.GetTitle(hwnd);
            Text = "Always On Top - " + t;
            tray.Text = Truncate("Always On Top - " + t, 63);
            UpdateThumb();
            watch.Start();
            return true;
        }

        static string Truncate(string s, int n) { return s.Length <= n ? s : s.Substring(0, n); }

        void ClearSource()
        {
            UnregisterThumb();
            source = IntPtr.Zero;
        }

        bool RegisterThumb()
        {
            if (thumb != IntPtr.Zero) return true;
            return Native.DwmRegisterThumbnail(Handle, source, out thumb) == 0 && thumb != IntPtr.Zero;
        }

        void UnregisterThumb()
        {
            if (thumb != IntPtr.Zero) { Native.DwmUnregisterThumbnail(thumb); thumb = IntPtr.Zero; }
        }

        void UpdateThumb()
        {
            if (thumb == IntPtr.Zero) return;
            Native.DWM_THUMBNAIL_PROPERTIES p = new Native.DWM_THUMBNAIL_PROPERTIES();
            p.dwFlags = Native.DWM_TNP_RECTDESTINATION | Native.DWM_TNP_RECTSOURCE | Native.DWM_TNP_OPACITY |
                        Native.DWM_TNP_VISIBLE | Native.DWM_TNP_SOURCECLIENTAREAONLY;
            p.rcDestination = new Native.RECT(new Rectangle(0, 0, ClientSize.Width, ClientSize.Height));
            p.rcSource = new Native.RECT(srcRect);
            p.opacity = 255;
            p.fVisible = true;
            p.fSourceClientAreaOnly = false;
            Native.DwmUpdateThumbnailProperties(thumb, ref p);
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            UpdateThumb();
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            // Only visible when the thumbnail has nothing to show.
            string msg = "Nothing to show.\nIs the source window minimized?\nRight-click for options.";
            TextRenderer.DrawText(e.Graphics, msg, Font, ClientRectangle, Color.Gray,
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.WordBreak);
        }

        // ---- moving, resizing, aspect ratio
        protected override void OnMouseDown(MouseEventArgs e)
        {
            base.OnMouseDown(e);
            if (e.Button == MouseButtons.Left)
            {
                Native.ReleaseCapture();
                Native.SendMessage(Handle, Native.WM_NCLBUTTONDOWN, (IntPtr)Native.HTCAPTION, IntPtr.Zero);
            }
        }

        protected override void OnMouseWheel(MouseEventArgs e)
        {
            base.OnMouseWheel(e);
            double f = e.Delta > 0 ? 1.1 : 1 / 1.1;
            ResizeKeepCenter((int)Math.Round(Width * f));
        }

        void ResizeKeepCenter(int w)
        {
            if (srcRect.Width <= 0) return;
            w = Math.Max(MinWidth(), w);
            int h = (int)Math.Round(w / aspect);
            Point c = new Point(Left + Width / 2, Top + Height / 2);
            Bounds = new Rectangle(c.X - w / 2, c.Y - h / 2, w, h);
        }

        int MinWidth() { return Math.Max(Ui.S(80), (int)Math.Ceiling(Ui.S(45) * aspect)); }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == Native.WM_HOTKEY)
            {
                int id = m.WParam.ToInt32();
                if (id == HK_CLICK) SetClickThrough(!clickThrough);
                else if (id == HK_HIDE) ToggleVisible();
                return;
            }

            if (m.Msg == Native.WM_SIZING)
            {
                Native.RECT r = (Native.RECT)Marshal.PtrToStructure(m.LParam, typeof(Native.RECT));
                int edge = m.WParam.ToInt32();
                int w = r.Right - r.Left, h = r.Bottom - r.Top;
                if (edge == 3 || edge == 6) w = (int)Math.Round(h * aspect);   // top / bottom edge
                int minW = MinWidth();
                if (w < minW) w = minW;
                h = (int)Math.Round(w / aspect);

                bool leftEdge = edge == 1 || edge == 4 || edge == 7;
                bool topEdge = edge == 3 || edge == 4 || edge == 5;
                if (leftEdge) r.Left = r.Right - w; else r.Right = r.Left + w;
                if (topEdge) r.Top = r.Bottom - h; else r.Bottom = r.Top + h;

                Marshal.StructureToPtr(r, m.LParam, false);
                m.Result = (IntPtr)1;
                return;
            }

            base.WndProc(ref m);

            if (m.Msg == Native.WM_NCHITTEST && m.Result.ToInt32() == Native.HTCLIENT)
            {
                long lp = m.LParam.ToInt64();
                Point p = PointToClient(new Point((short)(lp & 0xFFFF), (short)((lp >> 16) & 0xFFFF)));
                int g = Ui.S(10);
                bool l = p.X < g, rt = p.X >= ClientSize.Width - g;
                bool t = p.Y < g, b = p.Y >= ClientSize.Height - g;
                int hit = Native.HTCLIENT;
                if (t && l) hit = Native.HTTOPLEFT;
                else if (t && rt) hit = Native.HTTOPRIGHT;
                else if (b && l) hit = Native.HTBOTTOMLEFT;
                else if (b && rt) hit = Native.HTBOTTOMRIGHT;
                else if (l) hit = Native.HTLEFT;
                else if (rt) hit = Native.HTRIGHT;
                else if (t) hit = Native.HTTOP;
                else if (b) hit = Native.HTBOTTOM;
                m.Result = (IntPtr)hit;
            }
        }

        // ---- options
        void SetOpacity(double v)
        {
            userOpacity = v;
            ApplyOpacity();
        }

        void ApplyOpacity()
        {
            // Click-through needs a layered window, which WinForms only creates below 100% opacity.
            double v = userOpacity;
            if (clickThrough && v > 0.99) v = 0.99;
            Opacity = v;
        }

        void SetClickThrough(bool on)
        {
            clickThrough = on;
            ApplyOpacity();
            UpdateStyles();
            TopMost = true;
            if (on && !Visible) Show();
            tray.ShowBalloonTip(2500, "Always On Top",
                on ? "Click-through ON: clicks go to the window behind. Press Ctrl+Alt+T to turn it off."
                   : "Click-through OFF: you can move and resize the overlay again.",
                ToolTipIcon.Info);
        }

        void ToggleVisible()
        {
            if (!HasSource) return;
            if (Visible) Hide();
            else { Show(); TopMost = true; }
        }
    }

    // --------------------------------------------------------------- Controller
    class App : ApplicationContext
    {
        readonly Icon icon;
        readonly Overlay overlay;
        bool busy;

        public App()
        {
            icon = Ui.MakeIcon();
            overlay = new Overlay(this, icon);
            IntPtr h = overlay.Handle; // create handle so hotkeys and thumbnail can register
            System.Windows.Forms.Timer t = new System.Windows.Forms.Timer();
            t.Interval = 50;
            t.Tick += delegate { t.Stop(); t.Dispose(); ShowPicker(); };
            t.Start();
        }

        public void ShowPicker()
        {
            if (busy) return;
            busy = true;
            IntPtr chosen = IntPtr.Zero;
            using (PickerForm p = new PickerForm(icon))
            {
                if (p.ShowDialog() == DialogResult.OK) chosen = p.SelectedWindow;
            }
            busy = false;
            if (chosen != IntPtr.Zero) SelectArea(chosen);
            else if (!overlay.HasSource) Quit();
        }

        public void SelectArea(IntPtr hwnd)
        {
            if (busy) return;
            if (hwnd == IntPtr.Zero || !Native.IsWindow(hwnd)) { ShowPicker(); return; }
            busy = true;

            bool wasVisible = overlay.Visible;
            if (wasVisible) overlay.Hide();

            if (Native.IsIconic(hwnd)) Native.ShowWindow(hwnd, Native.SW_RESTORE);
            Native.SetForegroundWindow(hwnd);
            Wait(450);

            Rectangle frame = Rectangle.Intersect(Native.GetFrameBounds(hwnd), SystemInformation.VirtualScreen);
            if (frame.Width < 20 || frame.Height < 20)
            {
                busy = false;
                MessageBox.Show("That window is not visible on screen. Restore it and try again.", "Always On Top");
                if (wasVisible) overlay.Show(); else ShowPicker();
                return;
            }

            Rectangle chosen = Rectangle.Empty;
            using (Bitmap shot = new Bitmap(frame.Width, frame.Height))
            {
                using (Graphics g = Graphics.FromImage(shot))
                    g.CopyFromScreen(frame.Location, Point.Empty, frame.Size);
                using (RegionSelector sel = new RegionSelector(shot, frame))
                {
                    if (sel.ShowDialog() == DialogResult.OK)
                    {
                        Rectangle s = sel.Selection;
                        chosen = new Rectangle(frame.X + s.X, frame.Y + s.Y, s.Width, s.Height);
                    }
                }
            }
            busy = false;

            if (chosen.IsEmpty)
            {
                if (overlay.HasSource) overlay.Show(); else ShowPicker();
                return;
            }

            if (!overlay.SetSource(hwnd, chosen))
            {
                MessageBox.Show("Could not mirror that window. Try another one.", "Always On Top");
                ShowPicker();
                return;
            }
            overlay.Show();
            overlay.TopMost = true;
            overlay.Activate();
        }

        static void Wait(int ms)
        {
            DateTime end = DateTime.Now.AddMilliseconds(ms);
            while (DateTime.Now < end) { Application.DoEvents(); Thread.Sleep(15); }
        }

        public void Quit()
        {
            overlay.Dispose();
            ExitThread();
        }
    }

    static class Program
    {
        [STAThread]
        static void Main()
        {
            bool dpiOk = false;
            try { dpiOk = Native.SetProcessDpiAwarenessContext(new IntPtr(-4)); } // per-monitor v2
            catch (EntryPointNotFoundException) { }
            if (!dpiOk) { try { Native.SetProcessDPIAware(); } catch { } }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new App());
        }
    }
}
