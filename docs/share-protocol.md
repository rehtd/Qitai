# 栖台分享协议 v1

该协议用于接入私有站点和开发独立收件客户端。参考实现见 [Python 协议](../sharing/protocol.py)、[站点](../sharing/station.py)、[发布端](../sharing/publisher.py)和 [Android 接收端](../android/src/cn/qitai/hub/ShareProtocol.java)。下文的编号均为占位符。集成测试使用独立测试目录和合成作品，避免连接真实用户的数据。

## 信任与地址

`GET /v1/status` 返回 `{"app":"qitai-station","protocol":1,"web":true}`。公开站点使用完整 HTTPS 根地址，作品使用独立域名。只在明确授权的可信私网上支持数值 IPv4 加端口的 HTTP 地址。请拒绝重定向、用户信息、非预期查询参数和额外路径。站点没有栖台管理 API。不要转发配对凭据、管理端 Cookie 或 APK 发布密钥。

分享地址格式为 `https://share.example.org/s/WORK#SECRET`。作品号是 24 位小写十六进制字符串。`SECRET`、绑定码、发布令牌和访客令牌分别使用独立的 32 字节随机值，编码为无填充的 43 位 URL 安全 Base64。井号后的凭据不进入请求路径，浏览器验证页面应立即从地址栏移除。命令行和错误日志不要打印原链接、令牌、口令或请求体。

客户端请求使用 `X-Qitai-Share: 1`、`Accept-Encoding: identity` 和 UTF-8 JSON，二进制上传除外。授权请求使用 `Authorization: Bearer TOKEN`。浏览器验证后只设置受限的 HttpOnly Cookie。不能用访客凭据进行发布操作，不能用站点发布令牌控制栖台客户端。

## 发布事务

| 方法和相对地址 | 输入 | 结果与约束 |
| --- | --- | --- |
| POST `/v1/bind` | `code`、`key` | 一次性绑定，返回 `owner`、`token` 和 `label`。仅独立站点提供 |
| POST `/v1/begin` | `work`、`package`、`policy` | 返回内容摘要 `hash`、缺失摘要数组 `missing` 和 `committed`。仅比较当前发布身份的对象 |
| PUT `/v1/blob/WORK/HASH/SHA256` | 文件字节，`application/octet-stream`，明确 Content-Length | 站点核对暂存任务、体积和内容摘要。返回 `stored` |
| POST `/v1/commit` | `work`、`hash` | 全部文件就绪后原子提交，返回 `hash`、`revision`。重复确认当前版本不产生新版本 |
| POST `/v1/abort` | `work`、`hash` | 只取消匹配的待发布版本。通过 `published` 和列表判断是否已有作品 |
| POST `/v1/list` | 空对象 | 当前发布身份的作品与使用量。提交响应丢失时先对比作品和摘要 |
| POST `/v1/history` | `work` | 已提交的摘要列表和最近管理事件 |
| POST `/v1/manage` | `work`、`action` 和相应参数 | `renew` 用新 `ttl`，`rotate` 用新凭据摘要 `secret`。`rotate`、`revoke`、`delete` 均需 `confirm: true` |

首次 `policy` 使用 `secret`（链接凭据 ASCII 字节的 SHA-256 小写十六进制）、`password`（可选，访问密码经受信任传输交给站点做口令校验）、`ttl`（秒，0 为长期）、`slots`、`download`、`follow`。后续发布沿用作品原有策略。链接固定时不能追加版本。跟随链接按连续版本号发布，作品类型不能更换。版本说明和许可属于签名清单。

## 签名清单

`package` 恰好包含 `payload`、`key` 和 `signature`，三项均用标准带填充 Base64。`payload` 是清单原始 UTF-8 字节，`key` 为 P-256 公钥的 DER SubjectPublicKeyInfo，`signature` 为对这些原始字节的 ECDSA/SHA-256 DER 签名。版本 `hash` 是清单字节的 SHA-256 小写十六进制值。Android 直接验证接收到的签名字节。发布端需与 `sharing.protocol.encoded` 一致，按键排序、紧凑 JSON、原生 Unicode，不输出浮点特殊值。

| 字段 | 约束 |
| --- | --- |
| `app`、`work`、`revision`、`created` | 固定 `qitai-share-v1`、作品号、从 1 开始的整数版本、Unix 秒 |
| `title`、`author`、`description`、`license`、`note` | 字符上限依次为 80、80、800、120、600。前两项必填。公开显示时按纯文本处理 |
| `kind`、`entry`、`spa` | `files` 的入口为空，路由回退关闭。`web` 的入口为根目录 HTML 或 HTM，须出现在清单里 |
| `files` | 1 至 6,000 行，每行只有 `path`、`size`、`sha256`。按数组下标取文件，可按摘要复用内容 |

拒绝未知结构、绝对路径、名称冲突、保留名称、上级跳转和链接。路径规则与资源类型以 `validate`、`valid_path` 和 `WEB_TYPES` 为准。单文件最多 1 GiB，所有逻辑文件大小之和最多 4 GiB，有重复内容也计入。原始清单最多 2 MiB。版本摘要不同且版本号相同、版本倒退、签名身份变化或清单与链接不匹配时，停止更新并保留现有副本。

## 访客与收件客户端

1. 用户主动确认后，POST `/s/WORK/enter`，正文提供原始 `secret` 和可选 `password`。已有有效访客会话时再次使用，可复用名额。原生客户端不发送浏览器 Origin，从 JSON 的 `session` 获取本次访问令牌。浏览器使用同源验证，由站点管理会话 Cookie。
2. GET `/s/WORK/info` 获取 `policy`、`hash`、`revision` 及 `package`。检查更新可追加 `?known=HASH`，内容未变时省略 `package`，仍应更新到期时间。只有用户选择收藏并订阅后才做后台检查。首次用可信渠道核对公钥，后续按来源、作品号和已保存的公钥验证。
3. 浏览器可以 GET `/s/WORK/preview/HASH/INDEX` 获取允许预览的普通文件。作者开放下载后，GET `/s/WORK/file/HASH/INDEX` 下载单项，GET `/s/WORK/archive/HASH` 获取流式 ZIP。索引从 0 开始，单文件支持单区间 Range。收件客户端按清单逐文件获取，不自动解压外部归档。
4. 网页体验需用户主动打开。POST `/s/WORK/launch/HASH` 加空对象，返回独立来源的短时一次性启动地址。不要把启动地址当作分享链接。POST `/s/WORK/report/HASH` 加空对象可请求管理员复核当前版本。
5. 保存前让用户确认差异和体积。写入独立暂存目录、检查每个文件长度与摘要、提交前再核对版本。未完成的内容不能替换当前版本。本机有改动时必须单独保存。收到的项目禁止自动运行、安装或取得管理权限。

常见错误包括请求校验失败（400）、无授权或被禁止（401、403）、文件不存在（404）、版本变化（409）、会话失效（410）、范围无效（416）、流量或频率上限（429）、存储暂不可用（503）。客户端不得依赖具体中文错误文案。断开后先确认已提交的版本再重试。不要在来源不可用时移除本地副本。

## 兼容性自测

在源码根目录执行 `python -B -m unittest discover -s tests -p "test_station*.py"`、`python -B tests/station_volume.py` 和 `python -B android/tests/test_sharing.py`。浏览器与模拟器的环境准备见[测试手册](testing.md)。面向第三方部署时还要在实际 TLS、代理和存储环境复核上传限制及跨域体验。
