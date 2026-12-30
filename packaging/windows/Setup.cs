// Per-user setup and removal. Compile with build_setup.py. Only inventory files
// under the fixed Programs directory may be removed. User data is never an input.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Security.Cryptography;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;
using Folder = System.Environment.SpecialFolder;

static class Setup
{
    const string Name = "栖台 Qitai", Inventory = ".qitai-installed", Uninstall = "Uninstall.exe";
    const string Entry = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Qitai.ProjectHub";
    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run", AutoStart = "Qitai.ProjectHub.Windows";
    static readonly string Image = Assembly.GetExecutingAssembly().Location;
    static readonly StringComparer Same = StringComparer.OrdinalIgnoreCase;
    static string Home, Target, Exe, Menu, Desktop, Temp;
#if ISOLATED
    static string MutexName;
#else
    const string MutexName = @"Local\Qitai.ProjectHub.Installer";
#endif
    static bool Silent;
    static readonly bool Remove =
#if REMOVE
        true;
#else
        false;
#endif

    static string Special(Folder key)
    {
        string path = Environment.GetFolderPath(key, Environment.SpecialFolderOption.DoNotVerify);
        if (String.IsNullOrEmpty(path)) throw new IOException("当前账户缺少 Windows 用户目录。");
        return path;
    }

    static void Init()
    {
#if ISOLATED
        // The test build cannot address a real user installation or registry.
        Home = Environment.GetEnvironmentVariable("QITAI_INSTALL_CHECK");
        if (String.IsNullOrEmpty(Home) || !Path.IsPathRooted(Home) ||
            !File.Exists(Path.Combine(Home, "isolated-check.txt")))
            throw new IOException("Missing isolated test root");
        using (var root = new MemoryStream(System.Text.Encoding.UTF8.GetBytes(Path.GetFullPath(Home))))
            MutexName = @"Local\Qitai.ProjectHub.InstallationTest-" + Sha(root);
        Menu = Path.Combine(Home, "Start", Name + ".lnk");
        Desktop = Path.Combine(Home, "Desktop", Name + ".lnk");
        Temp = Home;
#else
        Home = Special(Folder.LocalApplicationData);
        Menu = Path.Combine(Special(Folder.Programs), Name + ".lnk");
        Desktop = Path.Combine(Special(Folder.DesktopDirectory), Name + ".lnk");
        Temp = Path.GetTempPath();
#endif
        Target = Path.Combine(Home, "Programs", "Qitai");
        Exe = Path.Combine(Target, "Qitai.exe");
    }

    static string Sha(Stream stream)
    {
        using (var h = SHA256.Create())
            return BitConverter.ToString(h.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static void CheckLink(string path)
    {
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("发现文件链接，请先将它移出安装目录。\n" + path);
    }

    static string Local(string root, string name)
    {
        foreach (string part in name.Split('/'))
            if (part == "" || part.EndsWith(".") || part.EndsWith(" ") ||
                part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
                throw new IOException("文件清单包含无效路径。");
        string full = Path.GetFullPath(Path.Combine(root, name.Replace('/', '\\')));
        if (!full.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("文件清单越界。");
        return full;
    }

    // Inspect existing installations before any mutation. Reject links, unknown
    // files or user edits. Never recursively delete arbitrary directory contents.
    static void Inspect(string root, bool complete)
    {
        CheckLink(root);
        string marker = Path.Combine(root, Inventory);
        if (!File.Exists(marker)) throw new IOException("该目录不属于栖台安装程序，请先检查目录。\n" + root);
        CheckLink(marker);
        string[] lines = File.ReadAllLines(marker);
        Version current;
        const string prefix = "Qitai-Install/1 ";
        if (lines.Length < 3 || !lines[0].StartsWith(prefix) ||
            !Version.TryParse(lines[0].Substring(prefix.Length), out current))
            throw new IOException("安装清单损坏。");
        if (!Remove && current > new Version(Build.Version))
            throw new IOException("本机已经安装了更高版本，已保留现有安装。");
        var expected = new Dictionary<string, string>(Same);
        var dirs = new HashSet<string>(Same);
        for (int i = 1; i < lines.Length; i++) {
            if (lines[i].Length <= 65 || lines[i][64] != ' ') throw new IOException("安装清单损坏。");
            string file = Local(root, lines[i].Substring(65));
            expected.Add(file, lines[i].Substring(0, 64));
            for (string d = Path.GetDirectoryName(file); !Same.Equals(root, d); d = Path.GetDirectoryName(d))
                dirs.Add(d);
        }
        if (!expected.ContainsKey(Path.Combine(root, "Qitai.exe")) ||
            !expected.ContainsKey(Path.Combine(root, Uninstall)))
            throw new IOException("安装清单不完整。");
        var pending = new Stack<string>();
        pending.Push(root);
        while (pending.Count > 0) {
            string dir = pending.Pop();
            foreach (string child in Directory.EnumerateFileSystemEntries(dir)) {
                CheckLink(child);
                if (Directory.Exists(child) && dirs.Contains(child)) {
                    pending.Push(child);
                } else if (!Same.Equals(child, marker)) {
                    string hash;
                    if (!expected.TryGetValue(child, out hash))
                        throw new IOException("请先移走安装目录中额外的文件或文件夹。\n" + child);
                    // A live executable may still be readable. Demand write access
                    // to the launcher as well, so a running hub blocks replacement.
                    var access = Same.Equals(child, Exe) ? FileAccess.ReadWrite : FileAccess.Read;
                    using (var stream = File.Open(child, FileMode.Open, access, FileShare.None)) {
                        if (Sha(stream) != hash)
                            throw new IOException("检测到修改过的文件，请先将它移出安装目录。\n" + child);
                    }
                    expected.Remove(child);
                }
            }
        }
        if (complete && expected.Count > 0) throw new IOException("未能完整解压安装包。");
    }

    static void Discard(string root)
    {
        // Read relative names without following directory links. Only called on
        // generated siblings, after staging or moving a verified installation.
        if (!Directory.Exists(root)) return;
        CheckLink(root);
        string marker = Path.Combine(root, Inventory);
        if (!File.Exists(marker)) { Directory.Delete(root); return; }
        CheckLink(marker);
        string[] lines = File.ReadAllLines(marker);
        var dirs = new HashSet<string>(Same);
        for (int i = 1; i < lines.Length; i++) {
            string file = Local(root, lines[i].Substring(65));
            for (string d = Path.GetDirectoryName(file); !Same.Equals(root, d); d = Path.GetDirectoryName(d)) {
                if (Directory.Exists(d)) CheckLink(d);
                dirs.Add(d);
            }
            if (File.Exists(file)) { CheckLink(file); File.Delete(file); }
        }
        var ordered = new List<string>(dirs);
        ordered.Sort((a, b) => b.Length.CompareTo(a.Length));
        foreach (string path in ordered) if (Directory.Exists(path)) Directory.Delete(path);
        File.Delete(marker);
        Directory.Delete(root);
    }

    static string Sibling()
    {
        return Path.Combine(Path.GetDirectoryName(Target), "Qitai-" + Guid.NewGuid().ToString("N"));
    }

#if !REMOVE
    static void Extract(string dir)
    {
        using (Stream raw = Assembly.GetExecutingAssembly().GetManifestResourceStream("Qitai.Payload")) {
            if (Sha(raw) != Build.Digest) throw new IOException("安装包校验失败，请重新下载。");
            raw.Position = 0;
            Directory.CreateDirectory(dir);
            CheckLink(dir);
            using (var zip = new ZipArchive(raw, ZipArchiveMode.Read)) {
                Write(dir, zip.GetEntry(Inventory));
                foreach (var entry in zip.Entries)
                    if (entry.FullName != Inventory) Write(dir, entry);
            }
        }
        Inspect(dir, true);
    }

    static void Write(string dir, ZipArchiveEntry entry)
    {
        string file = Local(dir, entry.FullName);
        Directory.CreateDirectory(Path.GetDirectoryName(file));
        using (Stream input = entry.Open())
        using (Stream output = new FileStream(file, FileMode.CreateNew, FileAccess.Write))
            input.CopyTo(output);
    }
#endif

    // The Windows Script Host shortcut wrapper converts paths via the current
    // ANSI code page. Use the Unicode shell interface for both names and targets.
    [ComImport, Guid("000214F9-0000-0000-C000-000000000046")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellLinkW
    {
        // Keep the native method order, including methods we do not call.
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file,
                     int count, IntPtr findData, uint flags);
        void GetIDList(out IntPtr id);
        void SetIDList(IntPtr id);
        void GetDescription(IntPtr text, int count);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetWorkingDirectory(IntPtr path, int count);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string path);
        void GetArguments(IntPtr arguments, int count);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string arguments);
        void GetHotkey(out ushort key);
        void SetHotkey(ushort key);
        void GetShowCmd(out int show);
        void SetShowCmd(int show);
        void GetIconLocation(IntPtr path, int count, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr window, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string path);
    }

    static void Shortcut(string path, bool install)
    {
        bool exists = File.Exists(path);
        if (!install && !exists) return;
        if (exists) CheckLink(path);
        if (install) Directory.CreateDirectory(Path.GetDirectoryName(path));
        var clsid = new Guid("00021401-0000-0000-C000-000000000046");
        object shell = Activator.CreateInstance(Type.GetTypeFromCLSID(clsid, true));
        try {
            var link = (IShellLinkW)shell;
            var file = (System.Runtime.InteropServices.ComTypes.IPersistFile)shell;
            if (exists) {
                file.Load(path, 0); // STGM_READ
                var target = new StringBuilder(260);
                link.GetPath(target, target.Capacity, IntPtr.Zero, 4); // SLGP_RAWPATH
                // Never resolve a foreign target or claim a same-named shortcut.
                if (!Same.Equals(target.ToString(), Exe)) return;
            }
            if (install) {
                link.SetPath(Exe);
                link.SetArguments("");
                link.SetWorkingDirectory(Target);
                link.SetDescription("打开栖台项目管理");
                link.SetIconLocation(Exe, 0);
                file.Save(path, true);
            }
        } finally {
            Marshal.ReleaseComObject(shell);
        }
        if (!install) File.Delete(path);
    }

    static void Register(bool install)
    {
#if ISOLATED
        string record = Path.Combine(Home, "registered.txt");
        if (install) File.WriteAllText(record, Target);
        else File.Delete(record);
#else
        using (RegistryKey prior = Registry.CurrentUser.OpenSubKey(Entry)) {
            if (prior != null && !Same.Equals(prior.GetValue("InstallLocation") as string, Target))
                throw new IOException("本用户已登记了另一份栖台，请先检查安装位置。");
        }
        if (install) {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(Entry)) {
                string cmd = "\"" + Path.Combine(Target, Uninstall) + "\"";
                key.SetValue("DisplayName", Name);
                key.SetValue("DisplayVersion", Build.Version);
                key.SetValue("Publisher", "Qitai");
                key.SetValue("InstallLocation", Target);
                key.SetValue("DisplayIcon", "\"" + Exe + "\",0");
                key.SetValue("UninstallString", cmd);
                key.SetValue("NoModify", 1);
                key.SetValue("NoRepair", 1);
            }
        } else {
            Registry.CurrentUser.DeleteSubKey(Entry, false);
            using (RegistryKey run = Registry.CurrentUser.OpenSubKey(RunKey, true)) {
                string expected = (Exe.Contains(" ") ? "\"" + Exe + "\"" : Exe) + " --background";
                if (run != null && Same.Equals(run.GetValue(AutoStart) as string, expected))
                    run.DeleteValue(AutoStart, false);
            }
        }
#endif
    }

    static void Apply(bool desktop)
    {
        string stage = Sibling(), prior = Sibling();
        bool existing = Directory.Exists(Target);
        if (existing) Inspect(Target, false);
        else if (Remove) throw new IOException("未找到当前用户安装的栖台。");
        Directory.CreateDirectory(Path.GetDirectoryName(Target));
        CheckLink(Path.GetDirectoryName(Target));
        bool installed = false;
        bool hadMenu = File.Exists(Menu), hadDesktop = File.Exists(Desktop);
        try {
#if !REMOVE
            Extract(stage);
#endif
            if (existing) Directory.Move(Target, prior);
            try {
#if !REMOVE
                Directory.Move(stage, Target);
                installed = true;
#endif
                Shortcut(Menu, installed);
                Shortcut(Desktop, installed && desktop);
                Register(installed);
            } catch {
                if (installed) Directory.Move(Target, stage);
                if (existing) Directory.Move(prior, Target);
                Shortcut(Menu, hadMenu);
                Shortcut(Desktop, hadDesktop);
                throw;
            }
            if (existing) {
                try { Discard(prior); }
                catch (IOException) {
                    if (!Silent) MessageBox.Show("已完成操作，旧程序目录仍被占用。\n" + prior, Name);
                }
            }
        } finally {
            if (Directory.Exists(stage)) Discard(stage);
        }
    }

    static DialogResult Confirm()
    {
        bool previous = Directory.Exists(Target);
        using (var form = new Form()) {
            form.Font = new Font("Microsoft YaHei UI", 10F);
            form.AutoScaleMode = AutoScaleMode.Dpi;
            form.AutoScaleDimensions = new SizeF(96, 96);
            form.Text = Name;
            form.BackColor = Color.White;
            form.Icon = Icon.ExtractAssociatedIcon(Image);
            form.FormBorderStyle = FormBorderStyle.FixedDialog;
            form.MaximizeBox = form.MinimizeBox = false;
            form.StartPosition = FormStartPosition.CenterScreen;
            form.ClientSize = new Size(540, 310);
            var teal = Color.FromArgb(12, 102, 88);
            string action = Remove ? "卸载" : previous ? "更新" : "安装";
            var title = new Label {Text = action + "栖台  " + Build.Version,
                Font = new Font(form.Font.FontFamily, 17, FontStyle.Bold),
                ForeColor = teal, AutoSize = true, Left = 24, Top = 22};
            var info = new Label {Left = 26, Top = 80, Width = 488, Height = 90,
                Text = (Remove ? "只移除应用和快捷方式。项目、配置、配对与密钥将保留。" :
                    previous ? "请先在设置中退出栖台。更新将保留项目、配置与配对。" :
                    "仅为当前用户安装。已内置运行环境，可从开始菜单打开。")
                    + "\n\n" + Target};
            var shortcut = new CheckBox {Text = "创建桌面快捷方式", AutoSize = true, Left = 28,
                Top = 172, Visible = !Remove, Checked = previous ? File.Exists(Desktop) : true};
            var accept = new Button {Text = action, Width = 112, Height = 40, Top = 244, Left = 400,
                FlatStyle = FlatStyle.Flat, BackColor = teal, ForeColor = Color.White};
            accept.FlatAppearance.BorderSize = 0;
            var cancel = new Button {Text = "取消", Width = 100, Height = 40, Top = 244, Left = 286,
                DialogResult = DialogResult.Cancel};
            var progress = new ProgressBar {Left = 28, Top = 204, Width = 484, Height = 6,
                Visible = false, Style = ProgressBarStyle.Marquee};
            form.Controls.AddRange(new Control[] {title, info, shortcut, accept, cancel, progress});
            form.CancelButton = cancel;
            form.AcceptButton = accept;
            form.FormClosing += (s,e) => {
                if (!accept.Enabled && form.DialogResult != DialogResult.OK) e.Cancel = true;
            };
            accept.Click += async (s,e) => {
                bool choice = shortcut.Checked;
                accept.Enabled = cancel.Enabled = shortcut.Enabled = false;
                progress.Visible = true;
                accept.Text = "请稍候…";
                try {
                    await Task.Run(() => Apply(choice));
                    form.DialogResult = DialogResult.OK;
                } catch (Exception err) {
                    Report(err);
                    progress.Visible = false;
                    accept.Enabled = cancel.Enabled = shortcut.Enabled = true;
                    accept.Text = action;
                }
            };
            DialogResult result = form.ShowDialog();
            return result;
        }
    }

    static void Report(Exception err)
    {
        string detail = err.Message;
        if (err is IOException || err is UnauthorizedAccessException)
            detail += "\n\n若栖台正在运行，请先从「设置」退出后台再重试。";
#if ISOLATED
        // Only the isolated installer writes exception details for CI.
        if (Silent && !String.IsNullOrEmpty(Home))
            File.WriteAllText(Path.Combine(Home, "error.txt"), "ACP " +
                System.Text.Encoding.Default.CodePage + Environment.NewLine + err.ToString());
#endif
        if (!Silent) MessageBox.Show(detail, Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
    }

    [STAThread]
    static int Main(string[] args)
    {
        Silent = Array.IndexOf(args, "--quiet") >= 0;
        try {
            Init();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
#if REMOVE
            if (Same.Equals(Image, Path.Combine(Target, Uninstall))) {
                // Relocate the small helper so the installed directory isn't
                // locked by the process performing the removal.
                string copy = Path.Combine(Temp, "Qitai-Uninstall-" + Guid.NewGuid().ToString("N") + ".exe");
                File.Copy(Image, copy, false);
                File.SetAttributes(copy, FileAttributes.Temporary);
                Process.Start(new ProcessStartInfo(copy, (Silent ? "--quiet " : "") +
                    "--wait " + Process.GetCurrentProcess().Id) {UseShellExecute = false, WorkingDirectory = Temp});
                return 0;
            }
            int index = Array.IndexOf(args, "--wait");
            if (index >= 0) {
                int id = Int32.Parse(args[index + 1]);
                try { using (var p = Process.GetProcessById(id)) p.WaitForExit(5000); }
                catch (ArgumentException) { }
            }
#else
            if (Array.IndexOf(args, "--verify") >= 0) {
                string check = Path.Combine(Temp, "Qitai-Check-" + Guid.NewGuid().ToString("N"));
                try { Extract(check); }
                finally { if (Directory.Exists(check)) Discard(check); }
                return 0;
            }
#endif
            bool acquired;
            using (var mutex = new Mutex(true, MutexName, out acquired)) {
                if (!acquired) throw new IOException("另一个栖台安装程序正在运行。");
                if (Silent) Apply(File.Exists(Desktop) || Array.IndexOf(args, "--desktop") >= 0);
                else if (Confirm() != DialogResult.OK) return 2;
            }
            if (!Silent) {
                if (Remove) MessageBox.Show("已卸载栖台。项目和设置仍保留在本机。", Name);
                else if (MessageBox.Show("安装完成，立即打开栖台吗？", Name, MessageBoxButtons.YesNo,
                        MessageBoxIcon.Information) == DialogResult.Yes)
                    Process.Start(new ProcessStartInfo(Exe) {WorkingDirectory = Target, UseShellExecute = false});
            }
            return 0;
        } catch (Exception err) {
            Report(err);
            return 1;
        }
    }
}
