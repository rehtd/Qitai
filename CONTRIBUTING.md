# 参与栖台开发

通用逻辑使用示例项目和临时目录验证。新项目若能通过清单或项目类型接入，请优先扩展这些通用接口。仅适用于一台电脑的路径、启动参数和网页改动放在[本机适配](docs/profiles.md)中。

## 反馈一个问题或建议

无需账号可在[体验中心](https://feedback.rehtd.top/)提交普通反馈并保留回执。不要公开回执。需要公开讨论时使用 GitHub。

从[新建反馈](https://github.com/rehtd/Qitai/issues/new/choose)选择「报告使用问题」或「提出功能建议」。可先[搜索已有反馈](https://github.com/rehtd/Qitai/issues)，同样的问题可在原帖补充环境差异。公开反馈会对其他人可见，涉及异常授权、信息泄露或更新安全时请按[私密报告流程](SECURITY.md)处理。

遇到连接问题时，在电脑端打开「设置 → 连接诊断与反馈」，选择具体现象，按提示检查后点「重新检测」。如需帮助，可核对预览，点「复制报告」再手动粘贴到普通问题中。这一步不自动提交，报告也不是必填项。请另外说明手机系统、安卓 App 版本或浏览器、局域网或私有组网，以及哪一步出现了问题。不要发送完整的「系统健康」结果。

## 第一次参与

- 可在「设置 → 新手指南」添加示例「随手计数」，或运行[只提供端口的时钟](examples/port-only/README.md)。静态页面和进度同步可用 [examples/hello](examples/hello/qitai.json)。这些示例都无需提供私人项目。
- 提交缺陷时，写明栖台版本或提交号、系统与安装方式、使用的客户端、复现步骤、期望结果和实际结果。涉及手机时补充安卓版本、连接方式以及是否已配对。涉及端口时，说明由谁启动服务、电脑浏览器能否打开原入口、失败发生在项目打开还是访客访问。使用示例地址代替实际地址。
- 请只摘录已经脱敏的必要报错。不要附上原始日志、录屏、二维码、完整链接、`.state/`、数据库、密钥或真实项目。详见[数据与隐私](PRIVACY.md)。授权、隐私泄露等安全问题请先按[安全问题报告流程](SECURITY.md)私下处理。
- 提交改动时说明解决的场景、兼容性影响和已运行的测试，标明未验证的平台。界面变动可附使用合成数据的前后截图。提交前确认有权按仓库的 [Apache-2.0 许可证](LICENSE)提供贡献，保留所需的第三方声明。

## 代码目录

| 模块 | 职责 |
| --- | --- |
| `server.py`、`desktop.py`、`network.py` | 管理端、设备授权、私网地址发现与桌面启动 |
| `library.py`、`catalog.py`、`manifest.py` | 项目索引、端口分配、按需扫描、清单校验 |
| `static_apps.py`、`services.py`、`imports.py` | 文件访问范围、本机进程与代理、导入副本 |
| `local_ports.py`、`smart.py`、`web/smart.js` | 同账号开发端口候选、项目识别与接入预览 |
| `operations.py`、`web/operations.js` | 服务诊断、本机配对检查和脱敏报告 |
| `profiles.py` | 可选的本机规则与手机适配 |
| `offline.py`、`OfflineStore.java`、`OfflineSync.java` | 签名清单、移动端文件存储和增量同步 |
| `distribution.py`、`discovery.py`、`web/guide.js` | 本地与 GitHub 版本、私网发现、连接指引 |
| `migration.py`、`web/migration.js` | 加密导出、预检与空实例恢复 |
| `progress.py`、`web/qitai-sync.js` | 逐项目启用的进度接口和浏览器客户端 |
| `phone_visitors.py`、`visitors.py`、`visitor_service.py`、`visitor_http.py`、`share_files.py`、`guest/`、`tunnels.py` | 单项目授权、访客页面、文件范围及可选隧道 |
| `sharing/protocol.py`、`source.py`、`publisher.py`、`receiver.py` | 发布清单和签名、快照、发布与接收事务 |
| `share_station.py`、`sharing/station.py`、`sharing/store.py`、`sharing/delivery.py` | 独立站点、存储与可撤销下载，参阅[部署指南](docs/share-station.md) |
| `web/exchange.js`、`sharing/assets/`、`android/src/cn/qitai/hub/Share*.java`、`ReceivedActivity.java` | 电脑发布管理、访客页与安卓独立接收 |
| `web/` | 浏览器和安卓共用的项目管理界面 |
| `releases.py`、`mobile.py`、`android/` | 资源签名与发布、安卓客户端及构建工具 |
| `examples/`、`tests/` | 可公开示例和隔离测试 |

## 分发版

用 `python -B tools/check_source.py` 核对 Git 文件清单和敏感路径。用 `python -B tools/check_version.py` 检查桌面、安卓和迁移助手版本。版本升级时同步调整该脚本中的发布基准。可追加 `--apk dist/Qitai-Universal.apk --aapt2 <aapt2 路径>` 检查实包。源码也可以从[公开仓库](https://github.com/rehtd/Qitai)获取。请另外检查提交历史和作者信息，源码检查仅验证当前内容。

公开客户端的构建入口是 `python -B android/build.py`，请查看 [Android 构建和签名](android/README.md)。[Windows 构建和验收](docs/windows.md)使用锁定的运行时与依赖、明确列出的公开资源和统一 APK。每次发行请在隔离环境中验证安装、升级与卸载，单独核对内嵌 APK 与发布 APK 的 SHA-256，核实源码归档不含用户数据。请勿上传旧包迁移助手、临时签名测试包、设备授权或签名目录。静态发行源导出功能需使用独立身份。发布前同时回归旧版升级、新装配对、未配对项目导入、只读分享和两台手机独立互传。

### 发行渠道与兼容性

- 公开发行使用三段数字标签，如 `v2.5.0`。测试版本在 GitHub Releases 中标记为预发布，避免在标签中追加 `-beta` 等后缀。请勿把草稿作为公开下载地址。
- 保留 `Qitai-Setup-x64.exe`、`Qitai-Universal.apk` 和可选的 `Qitai-Windows-x64.zip` 文件名，核对 GitHub 发行附件提供的 SHA-256 摘要。测试渠道从近期发行记录中选择同时带有合格 Windows 安装程序和安卓 APK 的最高版本，可包含正式版。正式渠道检查最新正式版。
- 更新前确认旧用户有可行的升级路径。特别检查端口接入仍默认仅电脑可见，更新不会重置既有项目、设备授权、签名身份或用户选择的发行渠道。切回正式渠道只影响后续检查。

## 本机验证

完整发版前可使用[自动化测试中心](docs/testing.md)进行一键回归，结果保存在 Git 忽略的 `test-output/`。命令行可通过 `python -B -m qa --suite quick` 运行基础检查。

在仓库根目录使用独立的 Python 环境。持续集成覆盖 Python 3.10 和 3.13，JavaScript 语法检查使用 Node.js。下面以 Windows 为例。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

在 macOS 或 Linux 上，可用 `python3 -m venv .venv` 创建环境，再运行 `. .venv/bin/activate` 和 `python -m pip install -r requirements.txt`。只改端口接入时可先运行以下测试。

```sh
python -B -m unittest discover -s tests -p "test_smart.py"
python -B -m unittest discover -s tests -p "test_discovery25.py"
python -B -m unittest discover -s tests -p "test_services.py"
python -B -m unittest discover -s tests -p "test_visitors.py"
```

核对关键行为时，使用隔离的项目库和[端口示例](examples/port-only/README.md)。确认无需目录即可登记已运行的服务，初始仅电脑可见，撤销临时体验后无法继续请求接口，原服务仍能在电脑上独立打开。排查端口推荐时，验证只读取当前账号适用的监听信息，不向候选服务发起请求。修改反馈报告时，在 `tests/test_support.py` 为新增状态补充固定取值及缺失状态测试，确认返回结果不包含原始异常、路径、网络地址、令牌或项目内容。完整基础检查可运行以下命令。

```sh
python -B -m unittest discover -s tests
python -B android/tests/test_build.py
node --check web/app.js
node --check guest/gate.js
```

修改界面、配对、共享或项目启动流程时，另行运行浏览器测试。测试在本机回环地址启动临时服务，不要求运行正式实例。

```sh
python -m pip install playwright
python -m playwright install chromium
python -B tests/smoke.py
python -B tests/smart_smoke.py
python -B tests/discovery_smoke.py
python -B tests/support_smoke.py
python -B tests/first_session.py
python -B tests/offline_smoke.py
python -B tests/share_smoke.py
python -B tests/phone_visitor_smoke.py
python -B tests/share_https.py
python -B tests/exchange_smoke.py
python -B tests/station_https.py
```

可选安装 `opencv-python` 以验证页面实际渲染的二维码。修改安卓客户端或发布格式时，参照 [Android 指南](android/README.md)运行 JVM 验证。构建测试 APK 请使用临时 `--data-dir` 和 `--out`，保留正式实例的签名和发布记录。

## 提交与发版

- 为新行为和错误分支添加测试。回归测试请使用合成数据，清理截图中的设备信息、地址和配对码。
- 清单字段变动请同步更新示例和[清单文档](docs/manifest.md)。项目预览不能启动程序。旧安卓客户端应仍能读取项目列表。
- 在仓库运行 `python -B tools/check_source.py` 检查已跟踪文件的工作树内容。对准备分发的源码包再运行 `python -B tools/check_source.py path/to/source.zip`。工具只读，检查许可和必备文档、文件类型、路径及常见凭据特征，不能替代人工审阅，也不检查 Git 历史。未跟踪的新文件请在打包前另行核对。
- 提交前检查 `git diff --cached --check` 和 `git ls-files`。发行前检查第三方资源的授权及提交历史中的敏感信息，并核对归档内的许可证和第三方声明。
- 建议使用 `git archive --format=zip --output=Qitai-source.zip HEAD` 导出源码，再解压到空目录做一次启动测试。请勿打包本机数据和 APK。

修改[分享协议](docs/share-protocol.md)时需同步检查 Python 和 Java 的签名、清单、来源限制和版本比较，运行 `python -B android/tests/test_sharing.py`。发布身份、手机更新身份、接收者配对凭据互相独立。新增站点文件时同时维护 `.dockerignore`、容器配方、最小分发测试和 Windows 打包白名单。不要在演示中使用个人账号、真实项目或实际访问链接。

分享回归只使用合成目录、回环网卡和模拟隧道。运行这些测试无需启用公网服务或登录第三方账户。新增分享方式时请覆盖撤销、过期、重启和中途断开。
