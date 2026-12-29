# 用真实开源项目做兼容性测试

适用于栖台源码版。在「设置 → 开发者工具 → 自动化测试中心 → 测试范围」选择「真实项目」，点击「开始测试」。完成后点开记录，再展开项目看固定版本、逐项操作、限制、截图和单项复测命令。所有数据来自临时账户与示例内容。

## 选择范围

| 范围 | 何时选用 | 命令 |
| --- | --- | --- |
| 6 项本地测试 | 常规接入、离线与代理改动，无需 Docker | `python -B -m qa --suite compat-local --open` |
| 7 项含 Docker | 另测真实 Linux 容器端口的接入与清理 | `python -B -m qa --suite compat --open` |

兼容性测试会执行第三方程序。请先阅读对应脚本，使用可信副本和独立测试环境。下载只在显式准备时进行。日常的完整回归、源码自动监测和普通拉取请求不会执行这些第三方应用。兼容性报告独立展示，不替代发布前的完整回归。其截图不计作常规回归录像。

## 首次准备

建议在一次性开发环境中使用 Python 3.13、Git、Node.js 24 与 npm。AI 用例另建虚拟环境，要求 Python 3.12 至 3.14 和当前平台适用的锁定二进制包。示例命令在源码根目录执行。

```sh
python -m pip install -r qa/requirements.txt
python -m playwright install chromium
python -B -m qa.compat --list
python -B -m qa.compat --prepare --local
python -B -m qa --suite compat-local
```

需要容器时，先启动本机 Linux 容器引擎。确认 Docker CLI 连接的是本机 Unix 套接字或 Windows 命名管道。使用以下命令拉取固定摘要镜像，然后再运行七项。

```sh
python -B -m qa.compat --prepare --case docker
python -B -m qa --suite compat
```

也可用 `python -B -m qa.compat --prepare` 一次准备全部。单项排查示例为 `python -B -m qa.compat --case react --out test-output/drawdb-01`，输出目录须为空或尚未创建。单项命令提供截图和结果 JSON，套件还生成 HTML 报告并记录历史。GitHub 仓库可手动触发 Real project compatibility 工作流，在临时 Linux 运行器上重新准备并验证。运行器只归档本次报告目录。

## 可选的离线 Docker 测试环境

在 Windows x64 普通账户下，也可以用一个预先审核的本地组件目录替代宿主机容器引擎。此路径适合开发者维护测试机。默认准备仍使用本机 Docker，已有缓存需要先移开才能更换运行方式。栖台不会安装系统服务或自动下载虚拟机。

```sh
python -B -m qa.compat --prepare --case docker --vm-kit "D:/qitai-qa-offline"
python -B -m qa --suite compat
```

示例目录仅用于说明。准备时自行从可信来源获取下列材料，组件和文件清单的预期摘要在 [compat_guest.py](../qa/compat_guest.py) 中。

- `qemu/` 放置 Windows x64 QEMU 11.2.0 归档中解出的 `qemu-system-x86_64.exe`、117 个 DLL、28 个 BIN 和 15 个 ROM 文件，平铺在同一层。上游自解压包的 SHA-256 为 `43314f79211c787b33cbee2647fd7dadeb95d805643c34613279663177a1e64a`。
- `alpine.iso` 使用 Alpine Linux 3.24.4 x86_64 virt，另从该盘原样取出 `boot/vmlinuz-virt` 和 `boot/initramfs-virt`。
- `docker.tgz` 为 Docker 29.10.2 Linux x86_64 静态发行包。`memos.tar` 为 `neosmemo/memos:26.11.3` 的 linux/amd64 镜像归档，保留该标签。请从受信任的镜像源导出。临时机只在镜像 ID 匹配后启动服务。
- 每轮使用双核、2 GiB 内存的临时机，磁盘只读，无宿主目录挂载，无外网访问，只向本机转发服务端口。容器共享的是这台临时机的网络。退出时销毁临时机，检查端口已关闭。此结果验证真实镜像与业务流程，宿主机 Docker CLI 和引擎生命周期另测。

## 样例与边界

| 键 | 真实来源 | 实际验证 |
| --- | --- | --- |
| ai | [rembg](https://github.com/danielgatis/rembg/tree/9983c96b79c7a16dce60ca694b3561ebfe163f47) | 启动 Python 服务，通过电脑、配对手机和访客上传合成图，核对 U2NETP 的透明度及三份 PNG 字节 |
| vue | [tomatoClock](https://github.com/pythontryer/tomatoClock/tree/f1c0e1535fc59bdb17161ccb7972409e33bd2e03) | 上游发布目录，番茄计时、任务、习惯、统计、主题、刷新与隔离。窄屏触控失败时单列限制并验证键盘路径 |
| react | [drawDB](https://github.com/drawdb-io/drawdb/tree/b40e1bd4f268c31a53cc4950e30efbab3340f900) | npm 锁文件构建，单页路由、建表、字段、IndexedDB、刷新、ZIP 导出与访客副本 |
| wbo | [WBO](https://github.com/lovasoa/whitebophir/tree/83443d8d2511d88d293a958d2a3d097167dee3c7) | 独立 Node 服务，三个会话的实时绘制、WebSocket 回传和刷新重放 |
| memos | [Memos 26.11.3](https://github.com/usememos/memos/releases/tag/26.11.3) | 使用官方原生发行包和临时 SQLite，管理员初始化、私人笔记、手机独立登录与修改、标签回读和访客隔离 |
| tools | [simonw/tools · JSON String Extractor](https://github.com/simonw/tools/blob/d1d2f4265983fe761bfacbbbd808e1bbb8b1fc47/json-string-extractor.html) | 单独选取一个 HTML，验证无效输入纠错、嵌套 JSON 提取、换行及特殊字符，并核对同目录文件隔离与离线清单 |
| docker | [同一版本的容器](https://github.com/usememos/memos/tree/09a874553a767d0b627c430b896809cf4cf8c3e6) | 同样的业务操作，再核对回环端口映射与容器清理。原生版成功不能代替容器验证 |

- 每项均走真实栖台 HTTP 接口。独立空库完成配对、智能识别、私有接入、改名、分组、置顶、共享、打开、密码访客、撤销和移除，核对上游仍可用。后端只登记运行中服务的端口。只在回环地址模拟两条网络路径，不建立公网隧道。
- 单文件用例通过 `python -B -m qa.compat --prepare --case tools` 只下载 HTML 与 Apache-2.0 许可证，按[固定 SHA-256](../qa/compat_tools.py) 逐项校验。运行时用合成数据测试本地输入，不调用 GitHub Gist，也不操作系统剪贴板。
- 三个静态项目另复制到带中文和空格的临时目录。通过配对接口获取带随机挑战值的离线清单、下载全部允许的文件、核对大小与 SHA-256，再改动一个入口文件检查增量和回退。手机由 Chromium 触屏视口模拟。原生 APK、实体设备、断网存储与运营商网络应单独验证。
- 每个项目页面限制为同源请求。外部 CDN、统计等不会作为成功依据。上游自身布局、自动保存与可选资源的限制会随操作记录一并展示。通过只代表已列出的断言。受保护的配置名不会因此放行。可将自有应用的公开资源在构建时重命名，或选择自有服务的展示端口。展示端口会暴露该服务允许的接口，请使用专门的演示实例。
- Docker 只运行已准备的固定镜像，使用非特权用户、只读根目录、临时存储和随机本机端口。宿主引擎模式完成或业务断言失败时只按本轮返回的容器 ID 清理。宿主进程被强制终止时请核对遗留容器，名称前缀为 `qitai-qa-memos-`。不自动重启引擎或清理其他资源。

## 维护与排查

1. 缓存放在 `test-output/compat-cache/<键>-<提交前12位>`。准备成功写入版本和文件摘要，复测前检查一致性。缓存标记只用于发现残缺和意外变动，不提供可信执行环境。始终从可信来源准备，不接收他人制作的缓存。迁移电脑或升级 Python 后先移开对应缓存目录，再针对该项重新准备。镜像丢失时同样移开 docker 缓存并再次准备。
2. 缺少缓存、浏览器、引擎、业务断言或截图会导致该项未通过，其他独立项目继续。请展开失败项核对命令和日志。测试产物可能含故障信息，对外分享前先复核。仓库忽略整个 test-output，发布源码不附带第三方源码、模型、镜像或虚拟环境。第三方许可按各上游项目、权重及依赖分别核对。
3. 新增项目时在 `qa/suite.py` 的 COMPAT 中登记固定键，添加 `qa/compat_<键>.py`。提供 PROJECT、URL、40 位 REVISION、LICENSE、显式 prepare(cache) 和异步 run(case)。准备阶段固定版本并校验来源，执行阶段使用 case.service 或 case.static、case.guest、case.ok、case.shot 与 case.detach。限制写入 case.note。同步更新前端、用例清单和文档，先测失败清理，再测真实业务。
