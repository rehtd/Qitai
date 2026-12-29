# Windows 免环境安装与升级

栖台提供 Windows 10 / 11 x64 的当前用户安装包和免安装 ZIP。两者均带有栖台运行所需的 Python 和依赖，使用 Windows 的 .NET Framework、系统文件选择器和电脑上的默认浏览器。使用栖台本身无需单独安装 Python、Node.js、Tailscale、Java 或 Android SDK。

## 第一次使用

1. 从可信发行页取得 `Qitai-Setup-x64.exe`。可以用 PowerShell 的 `Get-FileHash .\Qitai-Setup-x64.exe -Algorithm SHA256` 比对发行说明中的 SHA-256。自行构建的安装器默认没有 Authenticode 发布者签名。内置完整性校验只能帮助发现损坏，不能替代核实来源。
2. 双击安装程序，选择是否创建桌面快捷方式，点击「安装」。安装到当前用户的 `%LOCALAPPDATA%\Programs\Qitai`，无需管理员权限。完成后选择打开，或在开始菜单搜索「栖台 Qitai」。
3. 在浏览器中点击「添加项目」，选择网页、项目文件夹或已运行的本机 HTTP 服务。需要运行 Python、Node.js 等后端时，仍需准备项目自己的运行环境和依赖。安装器不会自动安装这些环境。
4. 需要接入手机时，在「连接手机」选择可信局域网地址，按页面提示扫码。仅使用浏览器无需 APK。支持的安卓版本和绑定步骤请参见[安卓说明](../android/README.md)。

使用 ZIP 时，请将 `Qitai-Windows-x64.zip` 完整解压至独立目录，双击其中的 `Qitai.exe`。不要单独复制可执行文件，也不要把 ZIP 覆盖到安装程序管理的目录。两种发行形式共享当前 Windows 用户的数据和后台实例，移动免安装目录不会带走这些数据。

## 已有源码版用户

**原有源码版仍可照常打开。** 安装器不会扫描、复制或改写任何源码版的 `.state`。安装版第一次显示空项目库属于正常情况。若要继续使用原项目、配对和旧版签名，请照常从原目录启动。保留原有数据目录、用户项目文件、APK 和密钥备份。

发行版单独使用 `%LOCALAPPDATA%\Qitai\.state`。运行期间重复启动会返回本用户已运行的发行版。不要混用代码目录和数据目录，也不要直接把两套项目库合并。项目自己的网页存储通常和浏览器、访问地址及端口有关。

## 托盘与手机连接

在安装版和免安装版中，关闭网页后可双击通知区域的栖台图标返回。右键可打开「连接手机」「系统健康」「设置」，或确认后退出。登录自启时同样适用。系统可能将图标收入隐藏图标区。无桌面会话或设置环境变量 `QITAI_NO_TRAY=1` 时不显示托盘。

[设置里的版本与下载、Tailscale 指南](v1.8.md)可帮助更新和远程连接。要更换电脑，先在旧电脑通过[整机备份与迁移](MIGRATION.md)创建加密备份，并在新电脑的空库里预检。

## V2.1 分享

使用管理页「分享中心」发送和接收已发布版本。直连可直接使用。若有另一台常开 Windows 电脑，可以单独使用发行目录中的 `Qitai-Station.cmd` 运行分享站。同一命令行支持 `serve`、`invite`、`owners`、`reports`、`disable` 和 `remove`，参见[独立部署](share-station.md)。

升级前退出管理端和使用此安装目录的独立站点，分别备份管理数据目录（含 `sharing/`）与站点数据目录。默认站点数据目录为 `%LOCALAPPDATA%\Qitai-Station\.station`，它与电脑管理数据分开。卸载程序后请自行妥善保管这些文件。

## 升级、卸载与备份

- **备份**　先在电脑端设置中退出栖台后台。将 `%LOCALAPPDATA%\Qitai\.state` 完整备份到私密位置，其中可能含设备授权和签名密钥。另行备份原项目文件，并在项目支持时导出网页内的数据。
- **升级**　退出后台后双击新版安装器，点「更新」。安装器会校验内容，在临时目录准备新版本后替换程序。若发现后台占用、当前为更高版本、原目录无安装标记、链接、额外文件或修改过的程序文件，会停止并提示。请先备份且移走自定义内容，保留不确定用途的文件。程序目录只放发行文件。项目目录另选位置。
- **卸载**　在 Windows「设置 → 应用 → 已安装的应用」中找到「栖台 Qitai」，或运行安装目录中的 `Uninstall.exe`。卸载移除程序、归属于这份安装的快捷方式和登录启动项。项目、配对、密钥与数据目录会保留，重新安装后可以继续使用。
- **退出**　关闭浏览器标签页后，后台仍会运行。退出时请使用栖台自身的「设置」。若启动失败，查看数据目录中的 `launcher.log`。管理页实际端口记录在 `desktop.port`。

程序目录中的 `THIRD-PARTY.txt` 列出了随包分发的依赖和许可位置。发布前还需按[贡献指南](../CONTRIBUTING.md)检查许可和文件范围。

## 维护者构建与验收

在 Windows x64 上从干净源码树构建。准备开发版 Python 及依赖、Windows 自带的 .NET Framework x64 编译器、PowerShell，以及[按安卓构建说明](../android/README.md)生成的 `dist/Qitai-Universal.apk`。在仓库根目录执行以下命令。

```powershell
python -B tools/windows/build.py
python -B packaging/windows/build_setup.py
python -B packaging/windows/smoke_setup.py
```

第一步按锁定清单生成 `dist/windows/Qitai` 和免安装 ZIP。首次需要下载构建输入，已有校验通过的本地缓存后可以使用 `--offline`。第二步从同一份分发目录生成 `dist/Qitai-Setup-x64.exe`，输出文件大小和 SHA-256。第三步在一次性的临时目录中构建和运行隔离安装器，验证安装、清单保护、快捷方式、无系统 Python 运行、项目保留和卸载。测试使用临时开始菜单和桌面路径、替代注册表记录及独立应用数据目录，不会安装到开发者账户。第三步需要仓库开发环境的 `psutil` 用来确认临时端口的进程归属。

正式安装包还可单独检查。下面的命令只解压并校验文件，不注册应用。

```powershell
$check = Start-Process -FilePath .\dist\Qitai-Setup-x64.exe -ArgumentList '--verify','--quiet' -WindowStyle Hidden -Wait -PassThru
if ($check.ExitCode -ne 0) { throw "安装包校验失败" }
```
