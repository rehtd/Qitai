# 栖台独立反馈服务

适合小规模自托管。依赖 Python 3.10 及以上的标准库和 SQLite。服务仅绑定本机 IPv4 回环地址，不需要项目源码、项目目录、栖台配对数据库或分享服务的权限。

## 部署前准备

1. 选择一个只承载反馈页面的 HTTPS 域名。示例使用 `feedback.example.org`。DNS、证书和隧道由部署者管理。
2. 在 Ubuntu 上创建独立的无特权系统用户及同名组 `qitai-feedback`，停用交互登录。再创建只用于读管理密钥的系统组 `qitai-feedback-admin`。
3. 将 `__init__.py`、`server.py`、`store.py`、`admin_rpc.py` 和 `public/` 的四个静态文件置于 `/opt/qitai-feedback/feedback_service/`。应用文件及其父目录由 root 拥有。运行账号只能读取应用。
4. 创建 `/etc/qitai-feedback/`，属主属组为 `root:qitai-feedback-admin`，权限 0750。首次安装只在服务器本地生成 32 个随机字节，编码为 64 个小写十六进制字符，保存至 `admin.key`，属主属组同上，权限 0640。密钥不得写入安装包、命令参数、聊天或日志。升级时保留原密钥。
5. 将 `qitai-feedback.service.txt` 复制到 `/etc/systemd/system/qitai-feedback.service`，把示例域名替换为实际域名。该模板使用 `StateDirectory` 创建独立的 `/var/lib/qitai-feedback/`，权限 0700，操作系统限额 256 MiB 内存。服务进程通过附加组读取管理密钥。

首次安装时可用以下命令在 **服务器本地** 创建密钥。须已建好目录和系统组，以 root 执行。命令不会覆盖已有文件。

```sh
python3 -I - <<'PY'
import grp, os, secrets
group = grp.getgrnam("qitai-feedback-admin").gr_gid
os.umask(0o077)
with open("/etc/qitai-feedback/admin.key", "x", encoding="ascii") as key:
    key.write(secrets.token_hex(32) + "\n")
    key.flush()
    os.fchown(key.fileno(), 0, group)
    os.fchmod(key.fileno(), 0o640)
PY
systemctl daemon-reload
systemctl enable --now qitai-feedback.service
```

## 公开入口与管理隔离

- 公开入口只将所选域名转发至 `http://127.0.0.1:18761`。Cloudflare Tunnel 或本机受信代理须保留原始 Host，将 `X-Forwarded-Proto` 覆盖为实际入站协议，并覆盖 `CF-Connecting-IP` 为真实客户端地址。无该地址时，所有访客共享本机限额。终止明文 HTTP 请求或将其重定向到 HTTPS，不缓存响应，不开启正文或敏感头日志。代理与云平台自己的日志保留须另行检查。
- 管理接口只使用 `127.0.0.1:18762`，要求独立 Bearer 密钥，拒绝浏览器 Origin 和 Cookie。不得把此端口加入隧道、反向代理、端口映射或防火墙放行规则。
- 可建立专用受限 SSH 身份，加入 `qitai-feedback-admin` 组，禁用密码及转发，仅允许指定管理公钥。使用强制命令 `/usr/bin/python3 -I -B /opt/qitai-feedback/feedback_service/admin_rpc.py`，建议配合 OpenSSH 的 `restrict` 和服务端 `ForceCommand`。此身份不应读写数据目录、修改应用、密钥或 SSH 授权文件。SSH 账号须支持运行固定命令。客户端应验证服务器主机密钥。
- 管理程序每次读取一份 UTF-8 JSON 到 EOF，例如 `{"action":"stats","data":{}}`，仅接收 `stats`、`list` 和 `update`。它只请求固定回环地址并输出一份 JSON，不接受外部主机或命令。浏览器无需接触管理员密钥。
- 服务在同一进程内处理两个监听端口。两端分别鉴权、限流和限制并发，共用同一数据库与进程权限。应仅与可信本机用户共处，避免在多租户主机上直接复用此部署。

本机检查可先使用以下请求，将域名替换为实际值。随后通过外部 HTTPS 再次验证首页、静态资源、健康端点，并确认外部访问管理路径会失败。

```sh
curl --fail -H 'Host: feedback.example.org' -H 'X-Forwarded-Proto: https' http://127.0.0.1:18761/health
```

## 接口和隐私

所有 POST 都使用 `application/json`，上限 16 KiB，拒绝重复字段和未声明字段。成功返回 `ok=true`，失败返回 `ok=false` 和简短的 `error`。公开 GET 只支持首页、三个资源文件与 `/health`。静态地址不带查询参数。

| 接口 | 可见范围和行为 |
| --- | --- |
| `POST /v1/feedback` | 同源表单或原生客户端。提交分类、操作阶段、结果、星级、文字、平台、版本和系统主版本。支持可选的版本类型、连接状态、是否配对及是否存在项目四项诊断。返回编号和一次性显示的私密回执。 |
| `POST /v1/status`、`/v1/delete` | 仅凭回执查询回复与状态或删除整条记录。查询不返回原文或诊断。回执仅以摘要存储，服务端无法找回。 |
| `POST /v1/event`、`/v1/forget` | 仅此两项允许无凭据跨域调用。只在用户同意后记录启动、添加、配对、打开、回访、配对失败，以及平台、版本和系统主版本。撤回请求使用当前随机标识，重复调用安全。 |
| `POST /v1/admin/list` | 按状态查询，默认每页 50，最多 100。相似数为同组其他反馈数。 |
| `POST /v1/admin/update` | 按编号更新回复和状态，支持 `new`、`doing`、`fixed`、`closed`。 |
| `POST /v1/admin/stats` | 仅返回近 30 个自然日的汇总及常见问题的短文本样本，不返回客户端标识。 |

- 反馈和回复上限各 1200 字。纯评分需 1 至 5 星，其他类型须有文字。服务拦截常见链接、日志、路径、联系方式和密钥格式，模式匹配仍可能误报或漏报。请提示用户主动移除敏感内容。管理界面将所有输入作为纯文本显示。
- 客户端使用 16 个随机字节的小写十六进制编码，最迟每 30 天换新。服务器将其作为 HMAC 输入，仅存摘要及事件所在自然日，无法凭反馈编号或回执直接查询事件。撤回时先请求 `/v1/forget` 删除当前标识的记录，再清除本地标识。旧标识的记录按期清除。
- 本应用不保留原始 IP、UA 或访问日志。限流使用进程内随机密钥生成的分桶摘要。每来源 10 分钟最多提交 10 次，事件及撤回共 120 次/分钟，其他请求共 180 次/分钟。公开和管理入口每分钟总量分别为 1200 次与 240 次，同时处理上限分别为 12 和 4 个连接。代理层仍应配置请求超时和防滥用策略。
- 反馈保留 90 天，事件保留最近 30 个自然日。启动、访问数据库和每小时清理过期记录。最多 5000 条反馈、100000 条事件，达到各自上限暂停对应新增，仍可查阅、回复、删除和撤回。请将备份也纳入保留和删除策略。

## 统计口径

以 UTC+8 自然日计。新增客户端指窗口内首次观察到的标识数，客户端可更换、撤回或未参与，不能据此推断实际用户数。事件来自自愿上报，可能遗漏、重复或人为构造。

- `events.total` 是事件条数。其余客户端指标按标识去重，同一标识可能出现在多个版本或系统组。版本与系统主版本分别列前 10 项。每日趋势包含反馈、事件、活跃及新增标识数。
- `funnel` 只计算按启动、添加、配对、打开顺序到达的标识。安卓端常跳过添加，使用 `events.milestones` 分平台独立查看各步到达数。
- 回访以窗口内首次启动为起点。只把已完整观察次日或第七日的标识计入对应分母，目标日内出现任意事件即计回访。当前未结束的自然日不作目标日。
- 相似反馈在同一分类和操作阶段最近 250 条中比较开头最多 180 个字母或数字组成的相邻字符对。常见问题显示分组数量和最新样本。相似度只供人工归类参考。

## 测试和撤回

在仓库根目录运行 `python -B -m unittest discover -s tests -p "test_feedback_service.py" -v`。测试使用临时数据库和本机随机端口，不需要真实密钥或云账号。

回滚时先移除该域名的公开入口，禁用专用管理公钥，再执行 `systemctl disable --now qitai-feedback.service`。保留数据和原密钥。升级前停止服务并按需要加密备份 SQLite 数据库，恢复时验证版本与文件权限。部署过程无需修改项目文件、配对配置或公网分享通道。
