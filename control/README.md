# 栖台单人内测授权服务

此处只管理一个发布者的分享额度。好友访问网页时，页面内容和接口流量不经过这台授权服务器。客户端负责核对网关、访客身份和人数，并在授权失效时关闭入口。授权服务无法阻止取得隧道管理权限的人自行开站，所以它只适用于受信的单人内测。不要把同一份身份发给其他开发者。

## 两种接入方式

- 默认使用受限 SSH 命令。`bootstrap.py` 生成 Ubuntu 安装脚本，`rpc.py` 只处理约定的配额操作。此方式不需要启动 HTTP 服务。
- 可选使用回环 HTTP 服务。已具备受保护的控制网络时，按下文配置。它单独使用另一套本地密钥和数据库。

同一发布者只启用一种方式，始终连接一份持久化额度库。切换方式前停止分享并迁移额度库，避免重复发放。两种方式都无须项目副本、项目路径、访问链接、微信账号、安卓签名凭据或 Cloudflare 管理密钥。

## 额度与失效

- 一个发布者最多同时持有 2 份租约，任意连续 24 小时最多成功创建 10 份。主动撤销会归还并发位置，已使用次数仍计入 24 小时额度。
- 每次申请有效期为 60 至 7200 秒，上限 1 至 10 位访客。具体分享可设置更短时限和更小人数。栖台对后端单人链接等场景的限制仍然适用。
- 租约含 15 分钟的入口准备时间。客户端每 30 秒发送一次心跳。距上次成功续租或创建达到 90 秒后，旧租约无法恢复。绝对截止时间不会因续租推迟。
- 额度库只保存成功租约的随机编号和时间信息。为了拒绝已撤销或过期的编号再次申请，每天最多保留 10 条新记录。数据库时间异常、存储错误和锁定超时都应暂停发放。请保持主机时间同步。
- 客户端不应在远程授权失败时切换到另一个额度库。要改用其他分享方式，请单独选择并确认。

## 受限 SSH 命令

从可信工作副本运行 `python -B -m control.bootstrap <专用公钥文件>`，先审阅输出，再在目标主机控制台执行。该脚本需要 Ubuntu 自带的 Python 3、OpenSSH 服务及管理员权限，遇到已有的 `qitai-pilot` 账户或目录会停止。只传入新生成的 Ed25519 公钥。不要发送私钥或复用管理员登录凭据。

脚本创建无管理员权限的系统身份和只读程序。公钥限定为运行 `rpc.py`，禁用交互终端和端口转发。客户端固定服务器主机密钥并通过标准输入发送一次请求，读取回复后断开。状态检查需要返回 `qitai-pilot-v1:ok`。主机指纹变化时先通过云控制台独立核实，禁止跳过主机身份验证。

临时停发和拒绝续租时，在服务器创建 `/var/lib/qitai-pilot/state/disabled` 空文件。删除该开关文件后可再次受理请求。永久收回身份时，先停止所有分享，再由管理员禁用该专用公钥。请保留 `state/leases.sqlite3` 的一致备份，不要清空额度记录来处理故障。

## 可选的回环 HTTP 服务

本方案只支持单一可信发布者，Linux 下建议用独立的非 root 身份运行。示例面向 Ubuntu 22.04 和 Python 3.10 或更新版本。请从仓库根目录执行。新建身份和目录前检查名称、路径和端口未被占用。示例不会修改防火墙或开放公网端口。

```sh
sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin qitai-control
sudo install -d -m 0755 /opt/qitai-control/control /etc/qitai-control
sudo install -m 0644 official_quota.py /opt/qitai-control/
sudo install -m 0644 control/__init__.py control/http_server.py /opt/qitai-control/control/
sudo install -m 0644 control/qitai-control.service.txt /etc/systemd/system/qitai-control.service
```

使用独立随机生成的 32 字节密钥，以 64 个小写十六进制字符写入私有文件。通过已认证的管理通道将同一专用密钥安全交给受信的客户端，将服务器端文件设为只允许服务账户读取。不要在命令行、环境变量、网页或仓库中粘贴密钥值。以下示例假定已安全准备文件 `/root/qitai-pilot-http.key`。

```sh
sudo install -o qitai-control -g qitai-control -m 0400 /root/qitai-pilot-http.key /etc/qitai-control/owner.key
sudo systemctl daemon-reload
sudo systemctl enable --now qitai-control.service
sudo systemctl is-active qitai-control.service
```

服务仅绑定 `127.0.0.1:18764`。通过受信的管理通道访问，不要公开该 HTTP 端口。使用 HTTPS 入口时应核对证书，在边缘限制访问来源、请求速率和体积，禁止缓存、重定向及记录授权头和请求体。单进程最多处理 8 个并发请求，每分钟最多接受 60 次 POST 请求，单次正文最多 512 字节。过载时可能直接断开连接。

所有请求使用 POST、`Content-Type: application/json` 和 `Authorization: Bearer <专用密钥>`。租约编号 `lease` 由客户端为每次创建随机生成，必须为 32 个小写十六进制字符。只允许下表列出的字段。

| 路径 | 请求字段 | 用途 |
| --- | --- | --- |
| `/v1/acquire` | `lease`、`ttl`、`limit` | 创建租约，后两项为整数 |
| `/v1/renew` | `lease` | 续租 |
| `/v1/release` | `lease` | 归还并发名额，可重复调用 |

成功返回 200 和 `{"ok":true}`。认证失败返回 401，租约重复或失效返回 409，超过配额返回 429，存储失败或停用返回 503。服务账户读取的 `/etc/qitai-control/disabled` 存在时，拒绝创建和续租，仍允许归还。轮换专用密钥后需重启此服务。停止服务时运行 `sudo systemctl disable --now qitai-control.service`，保留私有目录和额度库供后续恢复。

## 隔离测试

在仓库根目录运行 `python -B -m unittest discover -s tests -p "test_official_quota.py"`。测试使用临时密钥、回环端口和临时 SQLite 文件，不请求云服务，也不会占用实际内测额度。
