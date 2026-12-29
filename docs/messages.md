# 栖台消息中心与项目接入

适用版本为 1.9。电脑端保存消息、运行定时计划。已配对的设备通过局域网或 Tailscale 同步。栖台可以和原有推送渠道并行使用，接入新渠道不会替项目关闭其他推送。

## 第一次使用

1. 打开电脑端的消息页面，进入「推送管理」并点「发送消息」。
2. 在「发送来源」选中一个已允许移动设备访问的项目。选「栖台」会将消息发给所有已配对设备。仅电脑可见的项目不会把消息发送给手机。
3. 填写标题和正文。可以添加本机图片、音视频或 PDF。若已绑定项目，还可以添加「打开项目」按钮。
4. 在已配对手机的消息页确认是否收到。要接收系统通知，还要允许 Android 通知并启用栖台的通知功能。
5. 在「消息设置」调整来源订阅、免打扰时段和通知预览。关闭某一来源的订阅会停止该来源的提醒，历史记录和后续消息仍可查阅。

阅读状态、收藏、归档、完成标记、稍后提醒和消息设置按同一台电脑的消息库共享。稍后提醒会将消息恢复为未读、未归档和未完成。批量已读只处理未归档消息，可限定来源。时间使用电脑本地时区，免打扰可以跨午夜，起止相同表示全天。

消息内容的传输和通知会受到网络、后台调度与系统权限影响。发送成功只表示电脑已保存消息。Android 最近消息的离线缓存有条数和容量限制，连接电脑后可翻阅更早记录。请勿将消息提醒当作唯一的紧急告警渠道。

## 三种通用接入方式

| 场景 | 入口 | 适用方式 |
| --- | --- | --- |
| 每天提醒、每周复盘 | 推送管理 → 新建计划 → 固定消息 | 在表单中填写内容和重复时间 |
| 已有报表或 JSON 接口 | 推送管理 → 新建计划 → 本地 JSON 文件或 HTTPS 接口 | 配置单个文件的绝对路径或接口网址 |
| 任务结束、构建完成等事件 | 推送管理 → 项目接入 | 项目用独立令牌调用 HTTP API 或 Python SDK |

### 计划和数据源

先选择重复的星期，再填写每天的一个或多个时间，例如 `08:30, 18:00`。每天最多 48 个时间，本机最多 200 个计划。电脑端运行时约每 30 秒检查一次。当天错过多个时间时，只补发最近一次。失败后约 1 分钟和 5 分钟各重试一次。电脑重启后保留已执行状态。暂停会停止自动运行，仍可以手动「立即运行」。移除计划不删除已有消息。

每次读取一个不超过 512 KiB 的 UTF-8 JSON 文档。包含 `title` 和 `content` 的对象按消息格式处理。其他 JSON 内容原样作为结构化正文展示，标题使用计划名称。可以直接以这些文件作为数据源试用。

- [图表示例](../examples/messages/chart.json) 展示一周阅读记录。
- [任务示例](../examples/messages/task.json) 支持完成及稍后提醒。
- [简报示例](../examples/messages/brief.json) 使用 Markdown 正文和固定的 `externalId`。再次执行时同一计划会跳过这期内容。每期使用不同的编号即可持续发送。

本机文件必须为普通 `.json` 文件，避开符号链接、隐藏目录、共享路径和私有配置文件。公网接口需要 HTTPS。内网可使用明确的私有 IP、Tailscale 地址或本机回环地址。接口需要直接返回 HTTP 200 及未压缩的 JSON。读取超时为 15 秒，不跟随重定向，不附带登录 Cookie。请使用专门的报表接口，避免把密钥写在网址中。

### Python SDK

项目只需复制 [sdk/qitai.py](../sdk/qitai.py)，依赖 Python 标准库。在电脑端「项目接入」为该项目生成发送令牌。令牌只在生成时显示一次，将它放在发送进程的环境变量 `QITAI_TOKEN` 中，避免写入代码、网页、截图和日志。

```python
from qitai import notify

receipt = notify(
    "报表已生成",
    "本次共处理了 36 条数据。",
    externalId="report:2026-04-01:batch-17",
    actions=[{"action": "open_project", "label": "打开报表"}],
)
print(receipt["id"], receipt["duplicate"])
```

在源码仓库根目录运行 `python examples/messages/notify.py` 即可发送[示例构建报告](../examples/messages/notify.py)。示例使用本地日期作为编号的一部分，同一天重复执行会返回同一条消息。

SDK 默认连接 `http://127.0.0.1:8787`。自定义端口可设 `QITAI_URL`。显式填入受信任的 HTTPS 基础地址时，SDK 会在其后追加 `/api/inbox/push`。此用法要求中转服务已实现相同协议，应使用中转服务自己的凭据。默认电脑端的项目写入接口仅接受本机请求。Tailscale 和局域网用于配对设备连接，不能直接在另一台电脑上使用本机发送令牌写入。

`Client(token=..., url=..., timeout=10).send(...)` 适合多项目调用。网络中断或部分临时服务端错误会触发最多两次短暂重试，同一次调用会复用编号。跨进程重试请自行保留稳定的 `externalId`。调用失败时捕获 `PushError`，可读 `status` 判断 HTTP 状态。连接失败时状态为 0。SDK 不会自动排队等待电脑开机。

### HTTP 写入协议

向 `http://127.0.0.1:8787/api/inbox/push` 发送 POST，请求体小于 512 KiB。以下为配置好环境变量后的 PowerShell 示例。

```powershell
$headers = @{
    'X-Qitai' = '1'
    'Authorization' = "Bearer $env:QITAI_TOKEN"
}
$payload = @{
    title = '构建完成'
    content = 'Android 和 Windows 均已通过测试'
    externalId = 'build:123'
} | ConvertTo-Json -Depth 8 -Compress

Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8787/api/inbox/push' -Headers $headers -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($payload))
```

成功时只返回 `{"id":"…","duplicate":false}`。相同来源和相同外部编号再次提交会返回原编号及 `duplicate:true`，原消息正文与阅读进度保持不变。项目令牌不能选择其他项目、读取消息、上传本机路径或修改用户阅读状态。项目配置变动可能使原有令牌失效。更换或撤销令牌立即停止接受原有令牌。

| HTTP 状态 | 建议处理 |
| --- | --- |
| 400 | 检查消息字段、格式与附件 |
| 401 | 检查 Bearer 令牌和项目授权 |
| 403 | 检查本机地址、请求头、来源与项目范围 |
| 413 | 缩减请求体，较大内容使用链接 |
| 429 | 每个项目在 60 秒内最多尝试 60 次，等待后重试 |

电脑本机的管理接口信任本机运行环境。发送令牌只限制 `inbox/push` 的调用权限。应仅在可信环境运行栖台，避免向公网暴露电脑管理端。

## 消息格式

| 字段 | 内容 |
| --- | --- |
| `title` | 必填，最多 200 字符 |
| `summary` | 可选摘要，最多 2000 字符 |
| `format` | 默认 `text` |
| `content` | 正文，默认空字符串 |
| `externalId` | 推荐使用稳定的业务编号，主动推送上限 256 字符，定时数据源上限 200 字符 |
| `notify` | 默认为 `true`。传 `false` 可静默入库 |
| `actions` | 最多 8 个操作。每项含 `action` 和 `label`，标签最多 60 字符 |
| `attachments` | 最多 20 个附件。外部发送者使用 `type`、`url` 和可选的 `name` |

`text`、`html`、`markdown`、`code` 和 `task` 的正文使用字符串。HTML 阅读器只显示受支持的排版内容。`link` 接受完整 HTTP 或 HTTPS 网址。`json` 接受任意合法 JSON。`table` 可使用 `{"columns":["项目","进度"],"rows":[["示例","完成"]]}`。`chart` 可使用 `{"labels":["周一","周二"],"values":[2,5],"type":"line"}`。使用 `bar` 可显示柱形图。

`image`、`gallery`、`video`、`audio` 和 `pdf` 可搭配附件。远程附件示例为 `{"type":"pdf","url":"https://example.org/report.pdf","name":"报告"}`。外部链接按需联网打开。仅电脑主人直接发送和固定计划支持本机附件路径。电脑保存本机附件副本，单个文件上限 64 MiB，每条合计 128 MiB，缓存总上限 2 GiB。设备只接收文件名、类型、大小及校验信息，读取时需验证消息权限。Android 自动缓存的单件上限为 32 MiB，总预算为 96 MiB。更大的文件请在连接电脑时查看。

操作包括 `done`、`snooze`、`open_project` 和 `link`。打开项目要求消息已绑定项目。链接需另填绝对地址 `url`，仅支持 HTTP 或 HTTPS，不能包含账号密码。项目令牌与定时数据源均不能指定本机附件文件。

## 配对设备与维护

管理端和设备接口均采用 JSON POST，带 `X-Qitai: 1`。手机还要携带设备凭据 `X-Device`。以下接口均以 `/api/inbox/` 为前缀。普通项目集成只需上文的 `push`。

| 接口 | 请求与返回 |
| --- | --- |
| `list` | `source` 为空表示全部。`filter` 支持 `all`、`unread`、`saved`、`archived`。`query` 搜索消息。`limit` 为 1 至 200，`offset` 从 0 开始。结果含 `items`、`total`、`unread`、`nextOffset` 和 `sources` |
| `sync` | 最近变更和临近提醒，含归档。单页最多 50 条，消息内容合计约 6 MiB |
| `get` | 传 `id`，返回 `item` |
| `update` | 传 `id` 和一个或多个状态字段 `read`、`saved`、`archived`、`done`、`snoozeUntil`，返回 `item` |
| `read-all` | 可传 `source`，返回本次修改的 `count` |
| `file` | 传 `id` 及其附件的 `sha256`，返回二进制文件，支持 HTTP Range |
| `settings` | 空对象读取设置和订阅来源。可提交 `quiet`、`quietStart`、`quietEnd`、`hidePreview` |
| `subscribe` | 传 `source` 及布尔值 `subscribed`，返回设置和来源 |

消息编号为 32 位小写十六进制。时间字段 `created`、`updated`、`snoozeUntil`、`notifyAt` 按 Unix 秒表示，`snoozeUntil: 0` 取消稍后提醒。来源可以是 `system`、`project:<项目编号>` 或独立接入的全局来源。以 `settings` 返回的 `sources` 为准。翻页使用 `nextOffset`，直到达到 `total`。

消息库和附件位于栖台私有数据目录下的 `inbox` 子目录。做手工备份前请退出电脑端并一起复制该目录，不要将其提交到公开仓库。定时计划可能包含本机路径和接口地址。项目数据、历史消息及设备凭据应一并按私有数据保管。

从源码根目录运行 `python -B -m unittest discover -s tests -p test_inbox.py -v` 可在临时目录和回环地址上验证消息接入、授权、重试、附件与重启恢复。
