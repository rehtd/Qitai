"""Windows launch, opt-in sign-in startup and native file dialogs for 栖台."""

import json
import os
import re
import subprocess
import sys
import time
import traceback
from http.client import HTTPConnection, HTTPException
from pathlib import Path


ROOT = Path(__file__).resolve().parent
# Only the Windows distribution contains this entry point. The source tree
# retains its existing in-place data, including the phone signing identity.
BUNDLED = (ROOT / "qitai_windows.py").is_file()
LAUNCHER = ROOT.parent / "Qitai.exe"
if BUNDLED:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        raise RuntimeError("无法确定当前用户的本地数据目录。")
    DATA = local / "Qitai" / ".state"
else:
    DATA = ROOT / ".state"
LOG = DATA / "launcher.log"
URL = "http://localhost:8787"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Qitai.ProjectHub.Windows" if BUNDLED else "Qitai.ProjectHub"


def _python():
    # A sign-in launch uses pythonw. Use python.exe with redirected handles
    # for child processes so stdout works even without a Windows console.
    exe = Path(sys.executable)
    return str(exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe)


def _startup_command():
    if BUNDLED:
        return subprocess.list2cmdline([str(LAUNCHER), "--background"])
    windowless = Path(sys.executable).with_name("pythonw.exe")
    return subprocess.list2cmdline([str(windowless), "-B", str(ROOT / "desktop.py"), "--background"])


def autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME) == (_startup_command(), winreg.REG_SZ)
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if os.name != "nt" or not isinstance(enabled, bool):
        raise ValueError("请在 Windows 电脑上设置登录启动。")
    import winreg
    command = _startup_command()
    if enabled and not (LAUNCHER if BUNDLED else Path(sys.executable).with_name("pythonw.exe")).is_file():
        raise ValueError("未找到栖台启动程序，无法在登录后静默启动。")
    try:
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        opener = winreg.CreateKeyEx if enabled else winreg.OpenKey
        with opener(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
            try:
                entry = winreg.QueryValueEx(key, RUN_NAME)
            except FileNotFoundError:
                if enabled:
                    winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
                return
            if entry != (command, winreg.REG_SZ):
                raise ValueError("已有其他程序或另一份栖台使用同名启动项，已保留原设置。")
            if not enabled:
                winreg.DeleteValue(key, RUN_NAME)
    except FileNotFoundError:
        if enabled:
            raise ValueError("无法创建登录启动项。") from None
    except OSError as exc:
        raise ValueError("无法修改当前用户的登录启动设置，请检查 Windows 权限。") from exc


def _dialog(kind):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        options = dict(parent=root, initialdir=str(Path.home()))
        if kind == "root":
            return filedialog.askdirectory(title="选择要扫描的项目目录", mustexist=True, **options)
        if kind == "folder":
            return filedialog.askdirectory(title="选择电脑上的项目文件夹",
                                           mustexist=True, **options)
        if kind == "backup":
            title = "选择加密迁移包"
            filters = [("栖台迁移包", "*.qitai")]
        elif kind == "manifest":
            title = "选择项目清单"
            filters = [("栖台项目清单", "qitai.json")]
        elif kind == "script":
            title = "选择本机服务的启动脚本"
            filters = [("启动脚本或 Vite 项目", "*.py *.js *.cjs *.mjs package.json")]
        else:
            title = "选择网页、文档或媒体文件"
            filters = [("网页与文档", "*.html *.htm *.pdf *.txt"),
                       ("图片", "*.jpg *.jpeg *.png *.gif *.svg *.webp *.avif *.bmp *.ico"),
                       ("音视频", "*.mp3 *.wav *.m4a *.ogg *.opus *.aac *.flac *.mp4 *.m4v *.webm *.mov *.ogv")]
        return filedialog.askopenfilename(title=title, filetypes=filters + [("所有文件", "*.*")], **options)
    finally:
        root.destroy()


# A web browser receives dropped bytes, never a trustworthy original folder path.
# This fixed, local Windows Forms dialog returns a path, not a command to execute.
_DROP_FORM = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$form = [System.Windows.Forms.Form]::new()
$form.Text = '栖台 · 关联原项目'
$form.StartPosition = 'CenterScreen'
$form.Width = 530
$form.Height = 240
$form.TopMost = $true
$form.AllowDrop = $true
$zone = [System.Windows.Forms.Label]::new()
$zone.Dock = 'Fill'
$zone.AllowDrop = $true
$zone.TextAlign = 'MiddleCenter'
$zone.BackColor = [System.Drawing.Color]::FromArgb(231,246,241)
$zone.ForeColor = [System.Drawing.Color]::FromArgb(10,104,88)
$zone.Font = [System.Drawing.Font]::new('Microsoft YaHei UI',12)
$zone.Text = "将一个文件或项目文件夹拖到这里`n`n只读取路径，返回栖台后再确认添加"
$form.Controls.Add($zone)
$enter = {
    param($sender, $evt)
    if ($evt.Data.GetDataPresent([System.Windows.Forms.DataFormats]::FileDrop)) {
        $evt.Effect = [System.Windows.Forms.DragDropEffects]::Copy
    }
}
$accept = {
    param($sender, $evt)
    $paths = $evt.Data.GetData([System.Windows.Forms.DataFormats]::FileDrop)
    if ($paths.Count -ne 1) { $zone.Text = '每次请拖入一个文件或目录，批量管理请使用扫描。'; return }
    $form.Tag = $paths[0]
    $form.Close()
}
foreach ($control in @($zone, $form)) {
    $control.add_DragEnter($enter)
    $control.add_DragDrop($accept)
}
try {
    [void]$form.ShowDialog()
    if ($form.Tag) { [Console]::Write([string]$form.Tag) }
} finally {
    $form.Dispose()
}
"""


def dropped_path():
    if os.name != "nt":
        raise ValueError("此系统请在添加页面直接选择文件或文件夹，或粘贴原路径。")
    program = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run([program, "-NoProfile", "-NonInteractive", "-STA", "-Command", _DROP_FORM],
                              creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=300, check=True).stdout.decode("utf-8")
    except subprocess.TimeoutExpired:
        return ""
    except (OSError, subprocess.CalledProcessError, UnicodeError) as exc:
        raise ValueError("无法打开系统拖放窗口，请直接选择文件或文件夹。") from exc


def pick_path(kind: str) -> str:
    """Tk owns the main thread of a short-lived process, separate from aiohttp."""
    if kind == "drop":
        return dropped_path()
    if kind not in ("file", "folder", "script", "manifest", "root", "backup"):
        raise ValueError("请选择文件、项目文件夹或启动脚本。")
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("ab") as log:
            # The Windows embedded runtime does not ship Tk. Qitai.exe owns
            # native dialogs in a short-lived STA process with redirected stdout.
            command = [str(LAUNCHER)] if BUNDLED else [_python(), "-B", str(ROOT / "desktop.py")]
            result = subprocess.run(
                [*command, "--pick", kind],
                cwd=ROOT, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=log, timeout=300, check=True,
            )
        return result.stdout.decode("utf-8")
    except subprocess.TimeoutExpired:
        return ""
    except (OSError, subprocess.CalledProcessError, UnicodeError) as exc:
        raise ValueError("无法打开文件选择器，请手动粘贴路径。") from exc


def _healthy(port=8787):
    conn = HTTPConnection("127.0.0.1", port, timeout=0.6)
    try:
        conn.request("GET", "/health", headers={"Host": f"localhost:{port}"})
        response = conn.getresponse()
        if response.status != 200:
            return False
        data = json.loads(response.read(4096))
        return isinstance(data, dict) and data.get("app") == "qitai"
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        conn.close()


def _runtime_ok():
    if sys.version_info < (3, 10):
        return False
    try:
        import aiohttp
        import cryptography
    except ImportError:
        return False
    match = re.match(r"(\d+)\.(\d+)", aiohttp.__version__)
    return bool(match and tuple(map(int, match.groups())) >= (3, 12))


def _launch(open_browser):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as log:
        try:
            if not _healthy():
                if not _runtime_ok():
                    print(sys.executable, "需要 Python 3.10+ 和 aiohttp 3.12+。", file=log)
                    return 2  # The batch file can try the Windows py launcher.
                child = subprocess.Popen(
                    [_python(), "-B", str(ROOT / "server.py")], cwd=ROOT,
                    creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT,
                )
                deadline = time.monotonic() + 15
                while not _healthy():
                    if child.poll() is not None:
                        raise RuntimeError("栖台启动失败，请确认 8787 端口未被其他程序占用。")
                    if time.monotonic() > deadline:
                        raise RuntimeError("等待栖台启动超时。")
                    time.sleep(0.2)
            if open_browser:
                import webbrowser
                if not webbrowser.open(URL):
                    raise RuntimeError("请在浏览器打开 " + URL)
            return 0
        except Exception:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), file=log)
            traceback.print_exc(file=log)
            return 10


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--pick":
        path = _dialog(sys.argv[2]) or ""
        sys.stdout.buffer.write(path.encode("utf-8"))
    else:
        sys.exit(_launch("--background" not in sys.argv))
