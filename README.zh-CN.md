# Local PDF Redaction（本地 PDF 真脱敏工具）

[English](./README.md) | 简体中文

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](./LICENSE)
[![不上传](https://img.shields.io/badge/data-never--uploaded-purple)]()
[![官方网站](https://img.shields.io/badge/官方网站-GitHub%20Pages-2ea44f)](https://ai-zh.github.io/local-pdf-redaction/)
[![浏览器版](https://img.shields.io/badge/网页-PDF%20与图片脱敏-10b981)](https://ai-zh.github.io/local-pdf-redaction/studio.html)

**从 PDF 底层永久删除敏感文字，而不是只在文字上画一个黑框。**

🌐 官方网站：<https://ai-zh.github.io/local-pdf-redaction/>  
🧪 浏览器工作台：<https://ai-zh.github.io/local-pdf-redaction/studio.html>

很多“PDF 脱敏”只是添加黑色矩形覆盖视觉内容，但原始文字仍保留在 PDF 文本层中，可以被复制、搜索、索引或重新提取。Local PDF Redaction 基于 PyMuPDF 的 redaction 能力，真正删除底层文本、处理受影响的页面像素、清理文档元数据，并生成 JSON 处理报告。

> ⚠️ 当前版本仍处于早期阶段。工具可以提高处理效率，但不保证检出全部敏感内容；正式对外提供文件前，请务必人工复核。

## 浏览器版

GitHub Pages 官网已提供浏览器工作台：[`/studio.html`](https://ai-zh.github.io/local-pdf-redaction/studio.html)。它使用自托管的 MuPDF.js/WebAssembly 与 Tesseract.js/WebAssembly，在本机完成识别、逐项确认、PDF Redaction 注解应用、扫描件 OCR、图像像素抹除、图片重新编码、常见元数据清理和结果下载，文件不会上传到服务器。

- 支持文本型 PDF、扫描件/图片型 PDF（浏览器内中英文 OCR），以及 PNG/JPG/WebP/BMP 图片输入。
- 生成结果后先在工作台内预览：可在预览图上按住并拖动，画出黑色矩形手动补涂漏识别区域，支持撤销和清空；点击“应用涂黑并更新文件”后才写入导出文件（PDF 使用真正的 Redaction 注解，图片直接涂抹像素），报告记录 `manual_redactions`。
- 命中列表只对同页完全相同的内容合并计数；关键词支持中英文逗号、分号和换行分隔；大于 5000px 的图片导出仍保留原始分辨率。Python 核心（CLI/桌面版）按字符级坐标精确删除命中子串。

- 图片在浏览器内用 Canvas 涂抹命中像素后重新编码，不保留 EXIF；导出的 JSON 报告记录 `source_kind` 与 OCR 使用情况。
- OCR 引擎与语言包自托管在 `docs/vendor/tesseract/`，只在需要时加载，不依赖 CDN 或云端 OCR；OCR 可能受清晰度、旋转和版式影响而漏识，导出后请人工放大复核。
- 批量目录、TIFF 输入、PDF 附件/表单字段深度清理等请使用本地 Sidecar/桌面版或 CLI。

> **许可提示：**项目原创源码按 [LICENSE](./LICENSE) 提供，但 PyMuPDF、MuPDF 和 MuPDF.js 采用 AGPL-3.0/商业双授权。若要重新分发二进制、提供托管服务或用于专有软件，请先核对依赖许可，或向 Artifex 获取商业授权。

## 本地网页 / 桌面 Sidecar

处理大文件、文件夹批量任务或需要附件/表单深度清理时，可运行 Python Sidecar：

```bash
pip install -e .
pdf-redact-web
```

服务只监听带随机令牌的 `127.0.0.1` 地址，并自动打开本机工作台；识别、OCR、Redaction 和报告均复用 Python 核心，不经过外部服务器。使用 `--browser` 回退模式时，关闭浏览器标签页后本地服务会在约 2 秒宽限后自动退出（刷新页面会取消退出）；点击页面上的“退出应用”则立即退出。闲置任务每小时自动清理。Windows 桌面版可从 [GitHub Releases](https://github.com/AI-ZH/local-pdf-redaction/releases/latest) 下载，已内置 OCR 语言包（英文、简体中文、繁体中文），扫描件无需另外安装 Tesseract；也可在 Windows 上运行 `scripts/build_windows.ps1` 自行打包。

## 终端演示

![终端演示：扫描并脱敏合成 PDF](./docs/demo-terminal.gif)

## 脱敏前后对比

以下示例数据均为程序生成的虚构信息。

| 脱敏前 | 脱敏后 |
|---|---|
| <img src="./docs/demo-before.svg" alt="脱敏前 PDF" width="520"> | <img src="./docs/demo-after.svg" alt="脱敏后 PDF" width="520"> |

## 功能特性

- **真正删除文本层**：不是简单添加黑色遮盖框。
- **扫描件 OCR**：可选接入 Tesseract，对纯图片/扫描页面进行识别并处理对应图像像素。
- **图片文件脱敏**：支持 PNG/JPG/WebP/BMP/TIFF 截图与照片，自动 OCR 后直接抹除命中像素；输出重新编码，不保留 EXIF/GPS 等元数据。
- **全本机处理**：文件无需上传到任何第三方服务，断网也能用。
- **内置检测规则**：
  - 电子邮箱；
  - 中国大陆手机号，支持可选 `+86` 前缀；
  - 带校验位验证的居民身份证号；
  - 通过 Luhn 校验的银行卡/支付卡号；
  - 可选的 IPv4 地址、带账号密码的 URL。
- **自定义关键词**：支持项目代号、姓名、案号、合同编号等精确文本。
- **脱敏报告**：JSON 报告只包含命中数量和掩码示例，不保存原始敏感值。
- **元数据清理**：清理常见文档属性和 XMP 元数据。
- **多语言命令行**：支持英语、简体中文、西班牙语、法语、阿拉伯语、俄语、葡萄牙语。
- **安全写入**：禁止输出路径覆盖输入文件；覆盖已有输出需要显式添加 `--force`。
- **自动化测试**：测试会重新提取输出 PDF 文本，验证敏感内容确实不存在。

## 支持的界面语言

| 参数 | 语言 |
|---|---|
| `en` | English |
| `zh-CN` | 简体中文 |
| `es` | Español |
| `fr` | Français |
| `ar` | العربية |
| `ru` | Русский |
| `pt` | Português |

可通过 `--lang` 参数或 `PDF_REDACT_LANG` 环境变量切换界面语言。敏感信息规则具有明显的国家和格式差异；当前内置规则优先支持通用标识以及中国手机号、身份证号、银行卡号，后续可扩展更多国家和地区规则包。

## 安装方法

### Windows PowerShell

```powershell
git clone https://github.com/AI-ZH/local-pdf-redaction.git
cd local-pdf-redaction

py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

### macOS / Linux

```bash
git clone https://github.com/AI-ZH/local-pdf-redaction.git
cd local-pdf-redaction

python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

OCR 为可选能力。Windows 桌面版已自带语言数据；直接使用命令行或 Python Sidecar 时，需要安装 Tesseract（语言包）：

```bash
# Debian/Ubuntu，并安装简体中文语言包
sudo apt install tesseract-ocr tesseract-ocr-chi-sim

# macOS
brew install tesseract tesseract-lang
```

## 快速开始

生成虚构示例 PDF：

```bash
python examples/create_sample.py
```

执行中文脱敏：

```bash
pdf-redact examples/sample-sensitive.pdf \
  -o examples/sample-redacted.pdf \
  --lang zh-CN \
  --keyword PROJECT-ALPHA-2026 \
  --report examples/redaction-report.json \
  --force
```

只扫描、不生成新 PDF：

```bash
pdf-redact input.pdf --dry-run --lang zh-CN
```

启用全部内置规则：

```bash
pdf-redact input.pdf -o output.pdf --rules all
```

从文件加载关键词：

```bash
pdf-redact input.pdf \
  -o output.pdf \
  --keywords-file keywords.txt \
  --report report.json
```

`keywords.txt` 使用 UTF-8 编码，每行一个关键词；以 `#` 开头的行作为注释。

OCR 语言未显式指定时会按本机已安装的语言数据自动选择：同时有 `eng` 与 `chi_sim` 时优先 `eng+chi_sim`，否则依次尝试 `eng`、`chi_sim`、`chi_tra` 或第一个可用语言。OCR 零命中时会提示可尝试的语言参数。

对扫描件/纯图片 PDF 启用 OCR：

```bash
pdf-redact scanned.pdf \
  -o scanned-redacted.pdf \
  --ocr \
  --ocr-lang eng+chi_sim \
  --ocr-dpi 300
```

只有在页面本身已有文本层、但你仍希望强制 OCR 时，才需要添加 `--ocr-all-pages`。

对截图或照片等图片文件脱敏（图片会自动启用 OCR；无损格式输出 PNG，JPEG 来源输出 JPG，也可用 `.pdf` 输出）：

```bash
pdf-redact screenshot.png \
  -o screenshot.redacted.png
```

（该示例无需写 `--ocr-lang`：本机同时装有中英文语言数据时会自动使用 `eng+chi_sim`。）

批量处理整个文件夹（支持 PDF 与图片；输出 `<原名>.redacted.<扩展名>`）：

```bash
pdf-redact inbox/ -o out/ --recursive --report reports/
```

目录中已存在的输出默认跳过（加 `--force` 覆盖）；单个文件失败不会中断其余文件，结束后汇总成功/跳过/失败数量，有失败时退出码为 1。`--report` 在批量模式下视为报告输出目录，每份文件生成一份 `<原名>.redaction-report.json`。


## 命令参数

```text
pdf-redact 输入.pdf -o 输出.pdf [选项]

--rules LIST          逗号分隔的规则名，或使用 all。
--lang CODE           en、zh-CN、es、fr、ar、ru、pt 或 auto。
--keyword TEXT        额外脱敏关键词，可重复传入。
--keywords-file FILE  UTF-8 关键词文件。
--report FILE         输出 JSON 报告路径。
--ocr                 对扫描件/纯图片页面启用 OCR。
--ocr-lang CODE       Tesseract 语言，例如 eng 或 eng+chi_sim；省略时按本机语言数据自动选择。
--ocr-dpi DPI         OCR 渲染 DPI，默认 300。
--ocr-all-pages       对所有页面执行 OCR，而不仅是判定为扫描件的页面。
--dry-run             仅扫描，不写入脱敏 PDF。
--recursive           输入为目录时递归处理子目录。
--force               覆盖已存在的输出文件。
--keep-attachments    保留 PDF 内嵌附件（默认连同书签/批注/链接/表单值一起清理）。
--list-rules          查看全部检测规则。
--version             显示版本号。
```

默认启用规则：

```text
email, phone_cn, id_card_cn, bank_card
```

可选规则：

```text
ipv4, url_credentials
```

## 报告隐私设计

JSON 报告不应成为第二份泄露源，因此只记录：

- 输入/输出路径；
- 页数和命中数量；
- 启用的规则；
- 扫描件、附件等警告；
- 掩码示例，例如 `z***@example.com`。

报告不会保存原始身份证号、银行卡号、手机号或自定义关键词。如果业务上需要保留“原文—脱敏值”映射表，请将其作为独立敏感文件加密保存。

## 实现原理

1. 使用 PyMuPDF 提取文字和坐标；扫描页可选用 Tesseract OCR。
2. 执行带校验器的正则规则和用户关键词匹配。
3. 按优先级、匹配长度处理重叠命中。
4. 在对应文字区域添加真正的 redaction 标注。
5. 应用 redaction，删除文本并处理相交的图片像素。
6. 清空文档元数据，使用垃圾回收和压缩参数另存。
7. 自动化测试重新提取输出 PDF 文本，确认敏感值不存在。

## 当前限制

- **OCR 准确率限制**：扫描质量、页面旋转、语言包和 DPI 都会影响识别效果；OCR 漏检仍可能导致敏感像素残留，扫描件输出必须人工复核。
- **姓名和地址**：这类信息依赖上下文且容易误判，建议通过 `--keyword` 提供已知姓名、地址或编号。
- **嵌入附件与残留结构**：默认会删除嵌入附件，并清理含敏感值的书签、批注、链接和表单字段；若业务上确需保留合法附件，用 `--keep-attachments`，然后自行复核该附件是否含敏感信息。
- **加密 PDF**：需要先自行解密，本工具不提供密码破解。
- **不提供绝对保证**：不同 PDF 生成器可能包含隐藏图层、注释、附件、嵌入字体或特殊结构。正式分发前请人工复核并自行验证文本提取结果。

## 开发测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

不安装命令直接运行：

```bash
PYTHONPATH=src python3 -m local_pdf_redaction --help
```

## 后续路线

- [ ] OCR 版面分析与更多语言包优化
- [x] 浏览器版内置 OCR（中英文）与图片输入脱敏
- [x] 文件夹批量处理
- [ ] 更多国家/地区 PII 规则包
- [ ] 可复用脱敏模板
- [ ] 桌面拖拽界面
- [ ] 支持 DOCX 输入
- [ ] 可选的本地大模型实体复核

## 参与贡献

欢迎提交检测规则、测试、翻译、文档改进和 Issue。新增检测规则时建议同时提供：

1. 应命中的有效样例；
2. 不应命中的相似无效样例；
3. 验证输出 PDF 文本层已删除该值的测试。

## 开源协议

[GNU AGPL-3.0-or-later](./LICENSE)

这是有意选择：PyMuPDF / MuPDF / MuPDF.js 采用 AGPL-3.0 或商业双授权，因此当你分发编译好的程序、或把它做成对外提供服务的网站时，整体应当遵循 AGPL。AGPL 保障你自由使用、研究、分享和修改本项目；若你修改后通过网络提供给别人使用，需要向使用者提供修改后的源码。

- 个人使用、单位内部使用、科研用途：不受限制。
- 分发修改后的版本，或对外运营公共服务：需按 AGPL 公开你的源码。
- 嵌入闭源商业产品或闭源服务：可申请商业授权，见 [COMMERCIAL.md](./COMMERCIAL.md)。

第三方组件保留各自许可，详见 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
