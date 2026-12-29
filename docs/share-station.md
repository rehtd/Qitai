# 独立分享站部署与维护

[收发操作指南](v2.1.md) · [协议说明](share-protocol.md) · [访客临时体验](sharing-options.md) · [回归测试](testing.md)

分享站保存发布者明确选中的内容、版本和授权。它可以单独运行，不需要栖台管理程序、作者的项目库、安卓签名材料或本机管理凭据。普通访客只用浏览器。发布者在自己的电脑上生成快照并主动上传。站点运营者能读取内容，负责域名、存储、流量、可用性和举报处理。本项目没有预设公共服务器。

## 选择部署方式

| 方式 | 对外暴露的服务 | 网页体验 |
| --- | --- | --- |
| 电脑端「新建分享 → 电脑直连」 | 用户选择的私网地址，分享服务按需启动 | 使用独立动态端口。作者电脑需保持在线 |
| 独立站仅绑定本机或可信私网 | 单独启动的 HTTP 服务 | 体验另用动态端口，需要私网能访问。只适合可信网络 |
| 独立站加公网 HTTPS 入口 | 只对外开放 HTTPS 反向代理 | 只配置分享域名时提供文件分享。运行静态项目需额外配置独立通配域名 |

站点运行期间只维护一个服务进程。SQLite、内容对象、临时上传和配额共用一个本地持久化目录。请使用可信、独占、可写的目录，不要与 `.state`、网盘同步盘、项目目录或 Web 根目录混用。指令中的域名、编号和路径均为示例。

## 在本机试用

### Windows 分发包

在安装或解压后的 `Qitai.exe` 所在目录打开 PowerShell。第一个终端运行服务，第二个终端创建绑定码。

```powershell
.\Qitai-Station.cmd serve
```

```powershell
.\Qitai-Station.cmd invite --name "我的分享站" --seconds 900
```

默认数据位于 `%LOCALAPPDATA%\Qitai-Station\.station`。如需自定义，每条命令均在操作名之前加 `--data "D:\QitaiShare\.station"`，或者在两个终端设置相同的 `QITAI_STATION_DATA`。Windows 命令使用发行包自带的 Python。退出栖台管理端不代表独立进程已停止。

### 源码版

从源码仓库根目录运行。使用 Python 3.10 或更新版本。完整的电脑端环境已含下列依赖。单独部署可在独立虚拟环境中只安装这两个库。

```bash
python -m pip install "aiohttp>=3.12,<4" "cryptography>=42"
python share_station.py --data .station serve --bind 127.0.0.1 --port 9686
```

第二个终端同样使用这个目录。

```bash
python share_station.py --data .station invite --name "我的分享站" --seconds 900
```

1. 打开 `http://127.0.0.1:9686/v1/status`。应看到 `app` 为 `qitai-station`，`protocol` 为 `1`。`web` 为 `true` 时可运行静态项目。
2. 在同一台电脑的栖台打开「分享中心 → 分享站 → 绑定分享站」。填根地址 `http://127.0.0.1:9686` 和一次性绑定码，核对信任提示后确认。绑定码默认 15 分钟，仅可使用一次，私下交给获准发布者。没有开放匿名上传。
3. 新建分享，发布到刚绑定的站点。用新的浏览器会话打开链接。退出作者电脑上的栖台管理程序后，独立进程仍可提供访问。要在作者整台电脑关机后继续访问，需把站点部署到另一台在线设备。
4. 私网设备间使用时，把 `--bind` 和绑定根地址改为这台机器的实际私网 IPv4 地址。两个终端访问同一数据目录。HTTP 不提供传输加密，跨地点优先使用 Tailscale 等可信私网或 HTTPS。

按 Ctrl+C 停止独立服务。请不要把 `127.0.0.1` 的链接发给异地用户。直连地址变化时不要转发电脑管理端口来补救。

## 公网 HTTPS 部署

准备一个专用的访客域名和证书，例如 `share.example.org`。静态网页还需独立的作品域名，例如 `*.works.example.net`，并为通配域名配置 DNS 和证书。建议使用独立的注册域，避免与管理、登录系统或既有 Cookie 共用网站。不要使用父域 Cookie。作品子域名由站点按作品、授权代次和版本生成。

先启动本机上游服务。仅提供文件时省略 `--apps-domain` 参数。

```bash
python share_station.py --data /srv/qitai-private/.station serve \
  --bind 127.0.0.1 --port 9686 \
  --public-url https://share.example.org --apps-domain works.example.net
```

公网入口只能使用 HTTPS 根地址，不接受子路径或带账号的 URL。作品使用标准 HTTPS 端口 443。发布者和收件客户端按域名验证，公网域名需有可访问的公网解析。私网直连请使用数值 IPv4 地址加非特权端口。

### 反向代理要求

- 分享根域名与作品通配域名都路由到同一分享站，保留原始 Host、Origin、Cookie、Authorization、Range、Content-Length、Content-Type 和 `X-Qitai-Share`。不要为访客设置跨域放行。未知域名应由边缘层拒绝。
- 代理只转发独立分享站。绝不把管理端口 8787、项目端口、应用目录、对象目录或数据库映射到公网。
- 保留授权校验和响应安全头。禁用缓存及自动压缩，避免代理提前缓存整个文件。开启合理的上传体积上限和超时。在可信入口做速率、并发和资源限制。站点不信任客户端提供的转发地址。
- 站点依靠直连对端和作品限制验证尝试。反向代理后的多个访客可能共用一个限速桶。请在入口另按真实来源限速。避免记录请求体、授权头、Cookie 和链接，默认不添加第三方统计或脚本。

以下 Nginx 片段放入两个已有证书配置的 HTTPS 虚拟主机中。证书申请、匿名访问策略和入口限速由部署者处理。

```nginx
location / {
    access_log off;
    client_max_body_size 1024m;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header Connection "";
    proxy_set_header Accept-Encoding identity;
    proxy_cache off;
    proxy_request_buffering off;
    proxy_buffering off;
    proxy_read_timeout 90s;
    proxy_send_timeout 90s;
    gzip off;
    proxy_pass http://127.0.0.1:9686;
}
```

主站的 `/v1/status` 应为 200。未经作品启动授权的随机子域名应拒绝访问。验收时发布一个完全自包含的演示网页，用另一台网络独立的设备体验。测试密码、只读权限、更新、作者离线、新访客首次访问、撤销和中断下载。开发环境的本机 TLS 测试仅覆盖协议和浏览器行为。

### 可选容器方式

仓库提供 [Dockerfile](../packaging/station/Dockerfile) 和 [Compose 配置](../packaging/station/compose.yml)。在仓库根目录执行以下命令，整个终端会话保留环境变量。容器以非 root 用户运行，只把上游端口发布到宿主机回环地址。仍需配置前述 HTTPS 代理。

```bash
export QITAI_SHARE_URL=https://share.example.org
export QITAI_APPS_DOMAIN=works.example.net
docker compose -f packaging/station/compose.yml config --quiet
docker compose -f packaging/station/compose.yml up -d --build
docker compose -f packaging/station/compose.yml exec station \
  python -B share_station.py invite --name "示例分享站"
```

去掉 `QITAI_APPS_DOMAIN` 可部署纯文件站。`QITAI_SHARE_URL` 必填。使用命名卷 `station-data` 保存 `/data`。升级前先停止并备份命名卷，保留现有数据和域名，更新相同服务。不要删除卷。

## 站点管理

以下示例共用同一个 `--data`。管理员从站点所在主机执行，不要开放远程 shell 或构建任意命令执行接口。

```bash
python share_station.py --data .station owners
python share_station.py --data .station reports
python share_station.py --data .station disable OWNER_ID
python share_station.py --data .station remove OWNER_ID WORK_ID --confirm
```

- `owners` 查看作者编号及启用状态，`reports` 查看被标记的作品、版本和时间。重复报告按作品版本去重。内容不会自动发送给其他平台。
- `disable` 停止该发布凭据和所有对应链接。请先核对身份，此操作没有恢复旧链接的命令。
- `remove` 删除指定作者的整条分享及其历史版本。请先复核授权和编号，已交付的副本无法收回。常规撤销、换链、延期和清理也可以由作者在「我发出的」操作。
- 重置绑定时，作者应先撤销并删除该站点内的分享，再解除绑定。站点管理员按需停用旧作者编号并生成新的绑定码。单纯移除电脑里的凭据无法让站点停止已发布的内容。

| 服务参数 | Compose 环境变量 | 默认 MiB | 说明 |
| --- | --- | ---: | --- |
| `--quota-mib` | `QITAI_QUOTA_MIB` | 8192 | 每个发布身份的文件配额 |
| `--total-mib` | `QITAI_TOTAL_MIB` | 32768 | 全站文件配额 |
| `--traffic-mib` | `QITAI_TRAFFIC_MIB` | 16384 | 每个身份每日文件分发体积 |
| `--daily-mib` | `QITAI_DAILY_MIB` | 65536 | 全站每日文件分发体积 |

文件按作者和内容摘要去重，历史版本也占用空间。未提交发布约 24 小时过期，没有引用的对象约一小时后进入清理范围，定期清理约每 5 分钟运行。按 UTC 日统计，分发前按请求的文件区间或 ZIP 内文件体积预扣，断开连接不会自动返还。元数据、临时文件和数据库还需要额外磁盘空间，配额不能替代主机监控。单进程本地存储适合小规模邀请制站点。

## 备份和交接

停止独立服务后，将整个数据目录连同 SQLite、日志配套文件和 `objects/` 一并私密备份。同时保护原作者电脑数据目录的 `sharing/`，这里有发布私钥、管理凭据和接收记录。备份和部署包必须分开保管。只备份网页文件或 SQLite 将无法恢复完整内容。迁移时先在隔离目录验证，保持对外域名和证书有效，只启用一个可写站点。还原旧备份有可能恢复已撤销的链接，需要先在隔离环境核对并再次禁用或删除。

首发建议只邀请信任的作者。站点不提供后端执行、匿名上传、自动审核、在线解压、端到端加密、对象存储集群或公共作品广场。项目名称和说明由作者自行提供。生产部署还需自行准备备份、恢复演练、流量监控、滥用处理和用户联系渠道。
