// The Windows inbox .NET Framework compiler can build this without an SDK.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("栖台")]
[assembly: AssemblyProduct("Qitai")]
[assembly: AssemblyVersion("0.0.0.0")]

internal static class Launcher
{
    private static string SelectPath(string kind)
    {
        if (kind == "root" || kind == "folder")
        {
            using (var dialog = new FolderBrowserDialog())
            {
                dialog.Description = kind == "root" ? "选择要扫描的项目目录" : "选择电脑上的项目文件夹";
                dialog.ShowNewFolderButton = false;
                return dialog.ShowDialog() == DialogResult.OK ? dialog.SelectedPath : "";
            }
        }
        using (var dialog = new OpenFileDialog())
        {
            dialog.CheckFileExists = true;
            dialog.RestoreDirectory = true;
            switch (kind)
            {
                case "file":
                    dialog.Title = "选择网页、文档或媒体文件";
                    dialog.Filter = "网页与文档|*.html;*.htm;*.pdf;*.txt|图片|*.jpg;*.jpeg;*.png;*.gif;*.svg;*.webp;*.avif;*.bmp;*.ico;*.heic|音视频|*.mp3;*.wav;*.m4a;*.ogg;*.opus;*.aac;*.flac;*.mp4;*.webm;*.mov;*.ogv|所有文件|*.*";
                    break;
                case "backup":
                    dialog.Title = "选择加密迁移包";
                    dialog.Filter = "栖台迁移包|*.qitai";
                    break;
                case "manifest":
                    dialog.Title = "选择项目清单";
                    dialog.Filter = "栖台项目清单|qitai.json";
                    break;
                case "script":
                    dialog.Title = "选择本机服务的启动脚本";
                    dialog.Filter = "启动脚本或 Vite 项目|*.py;*.js;*.cjs;*.mjs;package.json|所有文件|*.*";
                    break;
                default: throw new ArgumentException("不支持的选择器。");
            }
            return dialog.ShowDialog() == DialogResult.OK ? dialog.FileName : "";
        }
    }

    // One tray per verified data owner. A secondary launch exits after focusing the manager.
    private static string Manager(Process child)
    {
        try
        {
            string folder = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "Qitai", ".state");
            int pid, port;
            if (!child.HasExited && Int32.TryParse(File.ReadAllText(Path.Combine(folder, "desktop.pid")), out pid)
                && pid == child.Id && Int32.TryParse(File.ReadAllText(Path.Combine(folder, "desktop.port")), out port)
                && port >= 1024 && port <= 65535)
                return "http://localhost:" + port + "/";
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return null;
    }

    private static void Open(Process child, string action)
    {
        string origin = Manager(child);
        if (origin == null) return;
        try { Process.Start(new ProcessStartInfo(origin + action) { UseShellExecute = true }); }
        catch (Exception e) { MessageBox.Show(e.Message, "栖台 · 无法打开浏览器"); }
    }

    private static void Quit(Process child)
    {
        if (MessageBox.Show("退出后手机将断开，栖台启动的服务也会停止。", "退出栖台？",
            MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return;
        string origin = Manager(child);
        if (origin == null) return;
        try
        {
            var uri = new Uri(origin);
            var request = (System.Net.HttpWebRequest)System.Net.WebRequest.Create(
                "http://127.0.0.1:" + uri.Port + "/api/quit");
            request.Method = "POST";
            request.Headers["X-Qitai"] = "1";
            request.ContentType = "application/json";
            request.ContentLength = 2;
            request.Proxy = null;
            request.Timeout = 3000;
            request.AllowAutoRedirect = false;
            using (var stream = request.GetRequestStream()) stream.Write(Encoding.ASCII.GetBytes("{}"), 0, 2);
            using (var reply = request.GetResponse()) { }
        }
        catch (Exception) { MessageBox.Show("暂时无法连接后台，请稍后再试。", "栖台"); }
    }

    private static void ShowTray(Process child)
    {
        Application.EnableVisualStyles();
        using (var menu = new ContextMenuStrip())
        using (var icon = System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath))
        using (var tray = new NotifyIcon())
        using (var timer = new Timer())
        {
            menu.Items.Add("打开栖台", null, delegate { Open(child, ""); });
            menu.Items.Add("连接手机", null, delegate { Open(child, "#connect"); });
            menu.Items.Add("系统健康", null, delegate { Open(child, "#health"); });
            menu.Items.Add("设置", null, delegate { Open(child, "#settings"); });
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("退出栖台", null, delegate { Quit(child); });
            tray.Icon = icon;
            tray.Text = "栖台 · 正在启动";
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += delegate { Open(child, ""); };
            timer.Interval = 400;
            timer.Tick += delegate {
                if (child.HasExited) { Application.ExitThread(); return; }
                if (!tray.Visible && Manager(child) != null)
                {
                    tray.Text = "栖台 · 项目库运行中";
                    tray.Visible = true;
                    timer.Interval = 1000;
                }
            };
            timer.Start();
            try { Application.Run(); }
            finally { timer.Stop(); tray.Visible = false; }
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = Array.IndexOf(args, "--background") != -1 || Array.IndexOf(args, "--pick") != -1;
        try
        {
            if (args.Length == 2 && args[0] == "--pick")
            {
                Application.EnableVisualStyles();
                byte[] bytes = Encoding.UTF8.GetBytes(SelectPath(args[1]));
                using (Stream output = Console.OpenStandardOutput())
                    output.Write(bytes, 0, bytes.Length);
                return 0;
            }
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string program = Path.Combine(root, "runtime", "python.exe");
            string app = Path.Combine(root, "app");
            string script = Path.Combine(app, "qitai_windows.py");
            if (!File.Exists(program) || !File.Exists(script))
                throw new IOException("文件缺失。请先完整解压栖台文件夹，或重新安装栖台。");
            string flags = "-I -B -X utf8 \"" + script + "\"";
            for (int i = 0; i < args.Length; i++)
            {
                int port;
                if (args[i] == "--background")
                    flags += " --background";
                else if (args[i] == "--port" && (++i) < args.Length && Int32.TryParse(args[i], out port)
                         && port >= 1024 && port <= 65535)
                    flags += " --port " + port;
                else
                    throw new ArgumentException("启动参数应为 --background 或 --port 端口号（1024 至 65535）。");
            }
            var info = new ProcessStartInfo(program, flags) {
                WorkingDirectory = app, CreateNoWindow = true, UseShellExecute = false,
                RedirectStandardError = true, StandardErrorEncoding = Encoding.UTF8
            };
            using (var child = Process.Start(info))
            {
                var errors = child.StandardError.ReadToEndAsync();
                if (Environment.UserInteractive && Environment.GetEnvironmentVariable("QITAI_NO_TRAY") != "1")
                {
                    // Explorer or notification area errors must not terminate the running hub.
                    try { ShowTray(child); } catch (Exception) { }
                }
                child.WaitForExit();
                string failure = errors.Result.Trim();
                if (child.ExitCode != 0)
                    throw new IOException(failure.Length > 0 ? failure.Substring(0, Math.Min(failure.Length, 700)) :
                        "栖台没有正常启动。请查看 %LOCALAPPDATA%\\Qitai\\.state\\launcher.log。");
            }
            return 0;
        }
        catch (Exception e)
        {
            if (!quiet) MessageBox.Show(e.Message, "栖台 · 无法启动", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
