# Notion Batch Exporter

一个本地运行的 Notion 批量 PDF 导出工具。它通过 Notion 官方 API 读取你明确授权给 Integration 的页面，不需要浏览器 Cookie，也不会把笔记上传到第三方导出服务。

从 v0.2 开始提供 Chromium 高保真渲染：页面封面、彩色 Emoji/自定义图标、文字颜色、块背景色、Callout、多栏、表格和深色主题会通过浏览器的打印引擎输出，视觉效果比轻量渲染器更接近 Notion。

v0.3 改进了终端体验，并把递归读取改为受限流保护的并发流水线：搜索结果以表格显示，读取和渲染都有实时进度、当前页面、数量与耗时。兄弟子页面可同时读取，而请求起始速率仍控制在 Notion 官方建议的平均每秒 3 次附近。

## 能做什么

- 一次传入多个 Notion 页面 ID 或 URL
- 按标题搜索，并在终端中多选页面
- 彩色搜索表格、动态进度条、导出耗时与结果摘要
- 递归导出一个页面下的所有普通子页面（`child_page`）
- 默认使用 3 个并发读取 worker，并统一处理限流和重试
- 输出独立 PDF、合并 PDF，或两者都保留
- Chromium 高保真模式与轻量 ReportLab 后备模式
- 页面封面、Emoji、图片图标、自定义 Emoji、原生图标颜色
- 完整的 Notion 文字色与块背景色，并支持 `--theme light|dark`
- 浏览器背景打印、多栏布局、Callout、Toggle 和附件卡片
- 保留父子层级目录，并生成机器可读的 `manifest.json`
- 支持常用内容：标题、正文、富文本、列表、待办、引用、Callout、代码、公式文本、表格、图片和附件链接
- 自动处理 API 分页，并按 `Retry-After` 重试限流请求
- 自动查找系统中的中日韩字体并嵌入 PDF；也可通过 `--font` 指定自己的 TTF/OTF/TTC 字体
- Chromium 默认使用接近 Notion 的系统字体栈，也可通过 `--font-family` 把已安装字体放在首选位置

## 为什么做这个工具

Notion 自带 PDF 导出，但官方目前只向 Business/Enterprise 方案提供 PDF 的 **Include subpages**。已有第三方工具中，有些要求粘贴浏览器 Cookie，有些是在线转换服务。这个项目选择官方 Integration Token + 本地渲染，重点是可审计、可批量和私密笔记不离开本机。

参考：

- [Notion 官方导出说明](https://www.notion.com/help/export-your-content)
- [Notion API：递归读取 block children](https://developers.notion.com/reference/get-block-children)
- [Notion API：Search by title](https://developers.notion.com/reference/post-search)

## 安装

需要 Python 3.10 或更高版本。

```bash
cd notion-batch-exporter
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m playwright install chromium
```

Windows PowerShell 激活虚拟环境：

```powershell
.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m playwright install chromium
```

如果使用已经打包好的 wheel，在原来的虚拟环境中升级即可：

```bash
source notion-export-venv/bin/activate
python -m pip install --upgrade ./notion_batch_exporter-0.3.0-py3-none-any.whl
python -m playwright install chromium
notion-export --version
```

## 配置 Notion 权限

1. 在 [Notion Integrations](https://www.notion.so/profile/integrations) 创建一个 Internal Integration。
2. Capabilities 只需开启读取内容的权限。
3. 打开要导出的根页面，点击右上角 `...` → `Connections` / `Add connections`，添加刚创建的 Integration。
4. 把 Token 放进环境变量。不要提交到 Git，也尽量不要直接写在命令行参数里。

macOS / Linux：

```bash
export NOTION_TOKEN='ntn_xxx'
```

Windows PowerShell：

```powershell
$env:NOTION_TOKEN='ntn_xxx'
```

## 使用

搜索已授权页面：

```bash
notion-export search "会议记录"
```

搜索后交互式多选，递归导出子页面，同时保留独立 PDF 和合并 PDF：

```bash
notion-export pick "会议记录" --recursive --mode both -o ./exports
```

推荐显式启用高保真模式：

```bash
notion-export pick "会议记录" --recursive --mode both \
  --renderer chromium --theme light --workers 3 -o ./exports
```

第一次使用 Chromium 模式前需要执行：

```bash
python -m playwright install chromium
```

`--renderer auto` 是默认设置：优先使用 Chromium；如果浏览器尚未安装，会退回轻量 ReportLab 并在终端和 `manifest.json` 中给出警告。`--renderer chromium` 则会在浏览器缺失时直接报错，适合确保导出没有悄悄降级。

选择时可输入 `1,3-5` 或 `all`。

直接批量导出多个页面：

```bash
notion-export export \
  "https://www.notion.so/Workspace/Page-A-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" \
  "yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy" \
  --recursive \
  --mode separate \
  -o ./exports
```

只生成一个合并 PDF：

```bash
notion-export export PAGE_ID --recursive --mode merged \
  --renderer chromium --merged-name "项目笔记.pdf" -o ./exports
```

如果输出目录中已经有同名 PDF 或 `manifest.json`，工具会停止以避免误覆盖。确认需要替换时显式添加 `--force`。

### 递归导出速度

默认 `--workers 3` 会并行读取同一层级的多个子页面。它主要节省逐页等待网络响应的时间；单个页面内部仍需要递归读取 block，而且 Notion API 规定 Integration 平均每秒约 3 个请求，所以页面特别多时不会线性无限加速。工具会统一安排请求间隔，并在收到 `429` 或服务器临时错误时按 `Retry-After` 退避。

一般保持默认值即可。网络延迟较高、子页面很多时可以尝试 `--workers 4` 或 `--workers 5`；这只增加同时等待响应的页面数，不会提高 API 请求的计划起始速率。若希望最保守地逐页读取，可用 `--workers 1`。

参考：[Notion API request limits](https://developers.notion.com/reference/request-limits)

### 字体

Chromium 默认字体栈已经尽量贴近 Notion：macOS 会优先使用系统界面字体，并为中文回退到苹方；Windows 会回退到 Segoe UI / 微软雅黑。通常不需要设置。

若 Notion 中使用的字体已经安装在电脑上，可把字体族名放到首选位置：

```bash
notion-export export PAGE_ID -r --renderer chromium --font-family "PingFang SC"
```

Notion API 不会返回页面当前选择的 Serif / Mono 外观，因此工具不能自动识别这一项；需要时可手动选择已安装的字体。最终字形也取决于运行 Chromium 的这台电脑上是否真的装有该字体。

轻量 ReportLab 渲染器使用字体文件路径：

```bash
notion-export export PAGE_ID -r --renderer reportlab \
  --font /path/to/NotoSansCJK-Regular.otf
```

查看全部选项：

```bash
notion-export --help
notion-export export --help
```

## 输出结构

```text
exports/
├── 根页面--12345678.pdf
├── 根页面--12345678/
│   ├── 子页面 A--aaaaaaaa.pdf
│   └── 子页面 A--aaaaaaaa/
│       └── 孙页面--bbbbbbbb.pdf
├── notion-notes.pdf       # --mode both/merged 时存在
└── manifest.json
```

文件名附带页面 ID 的前 8 位，避免重名覆盖。`manifest.json` 记录页面 ID、原始 URL、父子关系、PDF 路径和所有警告，便于确认是否有内容未被支持。

## 已知边界

- Chromium 模式会尽量复刻 Notion，但不是 Notion 客户端截图：API 不提供页面封面的焦点位置，也不提供原生 Notion 图标的 SVG，因此封面采用居中裁切，原生图标使用同色线框近似；Emoji、图片图标和自定义 Emoji 可以直接还原。
- 深色模式是导出参数，不是从 Notion 账户读取的主题；使用 `--theme dark` 明确选择。
- 普通 `child_page` 会递归导出；`child_database` 不会自动遍历数据库行，以免意外导出整个大型数据库。需要时用 `search` / `pick` 选择数据库中的页面，或把页面 ID 直接传给 `export`。
- Notion API 尚未覆盖的 block 类型会以占位内容显示，并写入 `manifest.json` 的 `warnings`。
- Notion 托管的图片和文件使用短期签名 URL；工具会在读取页面后立即下载。失败项会保留为链接并记录警告。
- Integration 看不到未分享给它的页面。出现 404 时，优先检查页面的 Connections 设置。

## 测试

```bash
python -m pip install -e '.[dev]'
pytest -q
```

基础测试不需要 Notion Token，覆盖页面 ID/URL 解析、多选语法、HTML 视觉字段、中文 PDF 渲染、PDF 合并和清单生成。Chromium 端到端测试需要先安装浏览器。

## 安全说明

- 工具只调用读取接口，不会修改或删除 Notion 内容。
- Token 只通过请求头发往 `api.notion.com`。
- 图片会从 Notion API 返回的签名地址下载。
- 导出结果可能包含敏感信息，请自行保护输出目录。

## License

MIT
