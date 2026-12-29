# 用 qitai.json 接入项目

栖台会在电脑上读取项目清单，预填入口、名称和外观。预览时不会启动程序、联网下载依赖或共享文件。先检查入口和脚本，再决定是否保存及允许手机访问。

## 试用示例

1. 在电脑端点「添加项目」→「从 qitai.json 添加」。
2. 选择 [examples/hello/qitai.json](../examples/hello/qitai.json)，点「预览项目」。
3. 确认目录指向示例的 `public` 文件夹，保存后打开「随手计数」。点两次「+1」会显示 2。
4. 如需在已配对的手机上使用，在电脑端勾选手机访问。两台设备可各自打开页面，示例计数只保留在当前页面中。

也可以将 `examples` 设为扫描目录，点「发现本机项目」查看示例。清单可随项目一起移动。新位置需要重新选取，栖台保存的是添加时确认的电脑路径。

## 编写清单

在项目目录里新建名为 `qitai.json` 的 UTF-8 文件，最大 64 KiB。使用标准 JSON，字段名不可重复。静态项目建议将可公开的网页资源单独放入发布目录。

```json
{
  "name": "项目看板",
  "version": "1.0.0",
  "description": "查看待办与完成情况",
  "category": "工具",
  "icon": "chart",
  "color": "teal",
  "runtime": {
    "type": "static",
    "entry": "dist",
    "spa": true
  }
}
```

除 `runtime` 外，上述字段均可省略。文本使用单行字符串。

| 字段 | 取值 |
| --- | --- |
| `name` | 最多 60 个字符，默认使用项目目录名 |
| `version` | 最多 64 个字符的项目版本说明。不会触发安卓端更新 |
| `description` | 最多 150 个字符的简介 |
| `category` | 最多 20 个字符，默认「未分类」 |
| `icon` | `sound`、`music`、`book`、`person`、`globe`、`code`、`chart`、`photo`、`box`、`play`、`pen`、`heart` |
| `color` | `teal`、`blue`、`orange`、`rose`、`violet`、`green` |

## 选择入口

下表每个示例都能用作 `runtime` 的值。

| 类型 | 配置 |
| --- | --- |
| 包含 `index.html` 的目录 | `{"type":"static","entry":"public"}` |
| 自定义首页和地图资源 | `{"type":"static","entry":"out","startPage":"board.htm","assetTypes":["geojson"]}` |
| 已运行的 HTTP 服务 | `{"type":"service","url":"http://localhost:5173"}` |
| 独立网页或文件 | `{"type":"static","entry":"manual.pdf"}` |
| Python | `{"type":"python","entry":"app.py","port":8100}` |
| Node.js | `{"type":"node","entry":"server.mjs","port":8101}` |
| Flask | `{"type":"flask","entry":"app.py","port":5000}` |
| FastAPI | `{"type":"fastapi","entry":"main.py","port":8000}` |
| Vite | `{"type":"vite","entry":"package.json","port":5173}` |
| Streamlit | `{"type":"streamlit","entry":"dashboard.py","port":8501}` |
| 网站链接 | `{"type":"link","url":"https://example.org/"}` |

- `entry` 相对于清单目录，必须已经存在。拒绝上级目录、绝对路径、远程路径、隐藏文件及链接。清单不能指定任意命令、参数或授权。栖台会忽略 `trusted` 和 `shared`，默认关闭手机访问。
- 静态项目省略 `entry` 时使用清单目录。`dist/index.html` 与 `dist` 都会按目录接入，可读取该目录中的网页资源和 JSON，请勿混放私有文件。使用前端路由的单页应用可设置 `"spa": true`。单独选择其他 HTML、PDF、TXT、图片或音视频时，只会接入该文件。
- `service` 接入已运行的服务，指定 `port` 或本机 HTTP 根地址 `url`。不填 `entry` 或 `script`，栖台不会启动或关闭原进程。
- 按需启动的服务需要指定脚本和端口。Python、Flask、FastAPI 和 Streamlit 使用 `.py`，Node.js 使用 `.js`、`.mjs` 或 `.cjs`，Vite 使用项目内的 `package.json`。端口范围为 1024 至 65535，也可以使用本机根地址，例如 `"url": "http://127.0.0.1:8100"`。同时填写时端口必须一致。请自行准备运行环境和依赖，让服务监听本机地址及相应端口。启动脚本须由电脑端用户确认信任。脚本使用当前账户权限，请连同项目目录、解释器和依赖一起检查。
- 网站使用完整的 HTTP 或 HTTPS 地址，不能包含用户名和密码。本机服务请选对应的服务类型。

## 自定义目录

假设项目文件夹中有 `qitai.json` 和 `out`，后者包含 `board.htm`、`assets/main.js`、`city.geojson`、`data/summary.csv`、`data/raw.csv` 和 `drafts`。想让网页读取汇总数据、保留原始数据和草稿的隐私，可以使用以下清单。

```json
{
  "name": "城市地图",
  "runtime": {
    "type": "static",
    "entry": "out",
    "startPage": "board.htm",
    "assetTypes": ["geojson", "csv"],
    "exclude": ["data/raw.csv", "drafts"],
    "spa": true
  }
}
```

- `startPage` 是发布目录第一层的 HTML 或 HTM 文件名。默认使用 `index.html`。如果首页在子目录里，请选择该子目录作为 `entry`。SPA 路由回退仅适用于缺少对应文件的页面路径。
- `assetTypes` 在默认 Web 资源之外，按扩展名开放目录和子目录中的同类文件。可选 `csv`、`tsv`、`geojson`、`topojson`、`glb`、`gltf`、`bin`、`ktx2`、`data`、`apng`、`m3u8`、`m4s`。请使用小写并省略前导点。仅选择项目确实需要的类型。栖台负责提供文件，格式能否渲染仍取决于网页、解码器和设备。
- `exclude` 按相对路径排除指定文件或整个目录，忽略大小写，目录不加末尾斜杠。最多 64 项，每项最多 512 个字符，总计 8 KiB。拒绝通配符、上级路径和首页。原有的私有文件、隐藏文件和本机访问限制依然生效。
- 以上三项可在电脑端「目录首页与资源范围」中设置。设置影响在线文件、离线清单和访客预览。修改访问范围后请重新生成访客链接，已保存到其他设备的内容无法远程收回。
- 项目清单只提供添加时的建议。对已添加的项目，请在栖台编辑相应配置。栖台分配的访问端口属于本机设置，不从清单自动指定。

## 扫描规则

可以选择单个项目所在的目录，也可以选择包含多个项目的上级目录。扫描只生成建议。添加、启动和允许手机访问都需另行确认。

- 栖台查看所选目录、直接子项目和常见发布目录 `dist`、`build`、`output`、`public`、`docs`、`out`、`www`、`wwwroot` 和 `site`。识别到 `package.json`、`app.py` 等开发标记时，跳过源码入口及开发用的 `public` 目录。开发目录下的普通子目录需要清单，下述工作区除外。
- 对于同一仓库中的多个项目，栖台还会查看所选目录或直接子项目下 `apps`、`packages`、`sites`、`projects` 的直接成员及其发布目录。只展开一层工作区。例如选择 `Projects` 后可以发现 `Projects/shop/apps/store/out/index.html` 和 `Projects/shop/packages/charts/qitai.json`。
- 若项目或工作区内有 `qitai.json`，只读取该清单，停止猜测该目录及其下级项目。清单损坏时跳过该项目，可直接选择清单查看错误。想发现多个包时，建议把清单放在各个包内，或直接选择工作区目录扫描。
- 没有清单时只尝试识别静态 HTML。优先检查 `index.html`，跳过隐藏项、链接、常见依赖、疑似私有文件以及依赖相邻资源的独立单页。隐私筛选可能有遗漏，分享前仍需自行检查。

每个扫描根目录最多检查 120 个下级项目或工作区位置，各目录枚举最多 256 个条目，每处最多尝试 10 个 HTML 文件，每个文件限 256 KiB。每个扫描根目录最多给出 40 条建议。若项目使用其他目录布局、发布目录更深或超出扫描限制，可直接选取发布目录、添加清单或另设更具体的扫描目录。
