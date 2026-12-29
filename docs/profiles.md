# 本机适配

已有项目若依赖固定端口、相对链接或手机专用脚本，可在本机配置适配，原项目文件保持不变。普通接入只需要[项目清单](manifest.md)或管理界面。

退出栖台后编辑 `.state/profiles.json`。所有入口使用电脑上的绝对路径，目录项目的 `entry` 应指向实际首页文件（默认为 `index.html`）。按本机路径调整下列示例后重新启动栖台。

```json
{
  "sites": [
    {
      "entry": "/home/demo/board/index.html",
      "preferredPort": 19120,
      "reuseIfIdentical": true,
      "allow": "index\\.html|main\\.js|style\\.css",
      "mobile": {"main.js": "compact.js"},
      "links": {"/guide.html": "/home/demo/docs/guide.html"}
    }
  ],
  "suggestions": [
    {
      "name": "本地看板",
      "kind": "static",
      "path": "/home/demo/board",
      "group": "工具",
      "icon": "chart",
      "color": "blue"
    }
  ]
}
```

- `preferredPort` 仅用于新添加的入口，已经保存的项目沿用原端口。`reuseIfIdentical` 允许在电脑端端口被占用时核对本机 HTTP 首页内容，仅在逐字节相同时复用。
- `allow` 是本机维护者提供的正则表达式，对最终资源相对路径做完整匹配，路径分隔符为 `/`。它只能缩小目录的可访问范围。按限制规则注册的项目在丢失规则时会拒绝提供内容，恢复配置后可继续使用。
- `mobile` 将资源的项目内相对路径映射到 `.state/adapters/` 内的脚本文件名。只接受字母、数字、下划线或短横线组成的名称及 `.js` 后缀。访问手机页面时追加到 JavaScript 文件末尾，或插入 HTML 的首个小写 `</body>` 前。脚本能读取该页面中的数据，只使用已审查的本机脚本。
- `links` 仅能跳转到已添加的静态项目。手机访问还会检查目标是否共享。
- `suggestions` 提供额外的本机候选。静态入口使用 `path`，服务入口使用 `script`、`runtime` 和 `url`。仅在相应路径存在且位于已选扫描目录内时显示，用户仍须确认接入和脚本权限。

这些规则仅从本机数据目录加载。项目清单和手机请求都无法配置适配脚本。切勿把本机配置、项目路径和私有适配脚本提交到仓库。
