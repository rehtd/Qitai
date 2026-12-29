# 静态网页如何保存跨设备进度

## 先试示例

1. 从 `examples/hello/qitai.json` 添加「随手计数」，允许手机访问。在「更多 → 跨设备进度」核对项目并确认开启。
2. 电脑打开示例，点「启用本页同步」，加一次，等到显示「第 1 版」。手机从已配对的项目库在线打开，启用本页同步，确认当前计数。
3. 在手机上修改后，回电脑点「立即同步」。两端都改过时，示例提供「使用电脑记录」与「保留当前计数」两种选择。冲突未解决前，电脑保留原记录，当前页面保留待提交的内容。
4. 安卓 V1.8 已下载的页面可以离线暂存。要提交离线改动，请在原来的电脑地址及项目端口下，重新从项目库**在线打开**同一项目。离线视图会隔离网络，即使手机恢复联网也无法直接访问电脑接口。

## 接入自己的 HTML

仅在可信项目上开启。每个项目 ID 对应一份共享 JSON 数据。所有获准打开该项目的已配对手机和电脑共用这一份数据，没有用户分组。项目里的第三方脚本也能调用同源接口。请勿写入密码、访问令牌或其他敏感内容。

```html
<script src="/__qitai_sync.js"></script>
<script>
async function finishLesson(lessonId) {
  const sync = window.QitaiProgress;
  // 先处理旧的离线改动。发生冲突时，页面应让使用者选择。
  const before = await sync.flush();
  if (before.conflict) return {server: before, local: sync.pending()};
  const result = await sync.commit(before.revision, {...before.values, lessonId});
  return result.conflict ? {server: result, local: sync.pending()} : result;
}
</script>
```

在页面调用处捕获请求失败，显示重试提示。电脑在项目目录之外保存 `.state/progress/<项目ID>.json`。关闭同步保留已有记录。更改项目入口或重新定位时会关闭同步，重新核对内容后才应开启。

| 方法 | 行为 |
| --- | --- |
| `read()` | 读取电脑记录。初始 `revision` 为 0，`values` 为空对象 |
| `commit(revision, values)` | 先在本页来源保存待提交记录，再尝试发送整份对象。成功后清除相同的待提交内容 |
| `queue(revision, values)` | 离线排队。每个来源保留最新一份完整快照，后一次会替换前一次 |
| `pending()` | 读取待提交记录，无记录返回 `null` |
| `flush()` | 发送待提交记录，没有待提交内容时读取电脑版本 |
| `discard()` | 清除这一来源的待提交记录。仅在用户选择放弃本地更改后调用 |

发生冲突时 `conflict` 为真，返回电脑端当前版本。用户选择以本机为准后，使用返回的新版本号再次提交。选择以电脑为准则先调用 `discard()` 再读取。不要用无条件重复写入来处理冲突。一个项目同时打开多个标签页时共享浏览器存储，应用应串行提交，避免在同一设备的多个标签页同时离线编辑。

## 不使用脚本时的协议

同源 `POST /__qitai_progress`，请求头 `Content-Type: application/json` 和 `X-Qitai-Sync: 1`，浏览器发送准确的 Origin。手机必须持有项目有效会话。空对象 `{}` 读取，`{"revision":0,"values":{"lessonId":4}}` 写入，返回 `{"version":1,"revision":1,"values":{"lessonId":4}}`。持久化快照连同元数据最多 64 KiB，适合小型进度和偏好。

过时版本返回 409 及当前记录。缺少权限或开关关闭返回 401 或 403。无效、过大或损坏的记录不会覆盖原文件。访客端没有同步接口。普通网页存储、历史学习记录和数据库不会自动上传。网页如需转移旧记录，请先提供预览和明确的用户选择。
