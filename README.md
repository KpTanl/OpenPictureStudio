# OpenPictureStudio (OPS)

[简体中文](README.md) | [English](README.en.md) | [Français](README.fr.md)

<p align="center">
  <img src="resources/assets/logo.png" width="112" alt="OpenPictureStudio">
</p>

<p align="center">
  <a href="https://github.com/KpTanl/OpenPictureStudio/releases/latest"><img src="https://img.shields.io/github/v/release/KpTanl/OpenPictureStudio?label=Download" alt="下载最新版本"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20%C2%B7%2064--bit-0078D6" alt="Windows 10/11 64 位">
  <a href="https://github.com/KpTanl/OpenPictureStudio/actions/workflows/ci.yml"><img src="https://github.com/KpTanl/OpenPictureStudio/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/Original_source-MIT-yellow.svg" alt="原创源码 MIT 许可"></a>
</p>

**从光影出发，让每一种灵感都有成为作品的可能。**

OpenPictureStudio（OPS）是一个以专业图像处理为基础的开源 AI 图像创作平台。它连接相机记录的真实与创作者心中的画面，将 RAW 调色、局部蒙版、非破坏式编辑、AI 修图助手与批量处理融入同一套创作流程，并向 AI Agent 协作、整组自动处理、图层合成、生成式创作与开放插件生态持续发展。

**对普通用户，创作从轻松上手开始。** 从日常照片的曝光与色彩调整，到借助 AI 助手探索画面风格，OPS 希望让创作意图更容易化为具体操作。修好一张照片，也可以成为认识光影、发现个人表达的起点。

**对专业创作者，细节始终值得认真对待。** 从 RAW 中发掘色彩与层次，以局部蒙版雕琢光影，通过非破坏式编辑与历史记录反复推敲，再将成熟的调整用于整组作品。OPS 重视参数的可控、过程的可追溯与结果的一致，让技术承载判断，让工具跟随创作。

**对开发者，开放意味着能够亲手拓展工具的边界。** 围绕“Everything is Plugin”的长期方向，OPS 将逐步完善图像操作、工作流与项目模型的扩展契约，让算法、模型和创作工具能够接入同一个平台。从解决自己的一个具体需求，到分享一种新的创作方法，每一次扩展都可以成为他人的起点。

**对 AI Agent，图像创作需要可调用、可编排、可检查的工具。** OPS 已有的 AI 修图助手是协作的起点，未来将进一步连接工具调用、工作流执行与项目上下文，让外部 Agent 无需打开桌面界面，也能围绕创作目标组织处理、预览与导出，并把结果交回创作者审阅。人的意图、专业工具与 AI 的执行能力，将在同一份作品中相遇。

**[下载 Windows 安装包](https://github.com/KpTanl/OpenPictureStudio/releases/latest)** · [界面预览](#界面预览) · [核心亮点](#核心亮点) · [主要能力](#主要能力) · [快速上手](#快速上手) · [技术架构](#技术架构) · [系统要求](#系统要求) · [Roadmap](#roadmap) · [文档目录](open-docs/README.md)

> Windows 10/11（64 位）· 界面与安装器支持简体中文、English 和 Français · 核心看图、编辑与本地 AI 均支持离线使用。
>
> 各版本功能更新与安装包见 [Release 说明](https://github.com/KpTanl/OpenPictureStudio/releases/latest)。

## 界面预览

| 看图模式 · 浏览、缩放与星级筛选 | 编辑工作区 · 同窗调色、蒙版与历史 |
| :---: | :---: |
| [![OpenPictureStudio 看图模式（英文界面）](.github/assets/readme/viewer.png)](.github/assets/readme/viewer.png) | [![OpenPictureStudio 编辑工作区（英文界面）](.github/assets/readme/workspace.png)](.github/assets/readme/workspace.png) |

| 人像美颜 · 初始参数（84% 缩放） | 人像美颜 · 调整后细节（131% 缩放） |
| :---: | :---: |
| [![美颜面板初始参数，84% 缩放（英文界面）](.github/assets/readme/beauty-default.png)](.github/assets/readme/beauty-default.png) | [![美颜参数调整后放大查看，131% 缩放（英文界面）](.github/assets/readme/beauty-adjusted.png)](.github/assets/readme/beauty-adjusted.png) |

## 核心亮点

- **显卡加速，没有显卡也能用**：Windows 上用 wgpu／D3D12 在显卡上计算调色、蒙版、裁切、美颜和传统降噪。显卡通过启动自检后自动启用。没有合适的显卡，或者显存不够时，改用 Rust 多线程加 AVX2 在 CPU 上计算。
- **大图也能顺手编辑**：画布按屏幕实际显示的像素计算。放大到完整分辨率时，只读回屏幕上露出的那一块。超出显存的大图，在调色、蒙版、裁切旋转、美颜和传统降噪下会自动分成条带在显卡上计算。在测试电脑上，1.33 亿像素的图 0.1–0.3 秒出适屏画面，3–4 秒导出 PNG。
- **非破坏式编辑与成组处理**：所有调整都可以撤销、重做，并保存为 `.opsproj` 项目。可以把一张照片的调整同步到整组照片，也可以批量排队导出。
- **本地 AI 工具与修图助手**：超分辨率、降噪、去模糊、抠图、人像美颜和证件照在本机运行，模型下载后可离线使用。修图助手的调整写进同一份编辑历史，可以撤销，也可以先比较 A／B 两个方案再采用。
- **三语安装与升级**：安装器有简体中文、English 和 Français。升级时程序还开着，可以在安装器里直接关闭它。

## 主要能力

| 工作环节 | 功能 |
| --- | --- |
| 看图与选片 | 常见图片与相机 RAW、胶片条／网格、星级与标记、联动比较、关键词与智能集合 |
| RAW 与调色 | 相机预览／原彩／OPS 观感、曝光与白平衡、曲线、8 通道色彩混合、滤镜 |
| 局部编辑 | 渐变、画笔、擦除、主体与人脸区域蒙版；裁切、旋转及形状裁切 |
| AI 工具 | 超分辨率、降噪与去模糊、抠图、人像美颜、证件照，以及可将调整写入历史的修图助手 |
| 成组处理 | 同步选定调整、统一增减曝光、按拍摄信息建议分组、曝光匹配与 RAW 白平衡对齐 |
| 项目与导出 | 自动草稿、`.opsproj` 项目、批量队列、格式与尺寸转换、透明 PNG／16 位 TIFF、多图 PDF |

<details>
<summary>完整功能列表</summary>

### 看图与选片

- **常见格式与相机 RAW**：JPEG、PNG、BMP、GIF、WebP、TIFF、ICO、PPM/PGM/PBM 直接打开；相机 RAW 支持 CR2、CR3、NEF、NRW、ARW、RAF、DNG、ORF、PEF、RW2，涵盖佳能、尼康、索尼、富士、奥林巴斯、宾得、松下等品牌。
- **RAW 先看预览与大图快显**：打开 RAW 时先显示相机内嵌预览，解码完成后替换；打开超大分辨率常规照片时优先呈现屏幕适配画面，随后无闪烁补齐整幅细节。RAW 可选择相机预览、原彩或 OPS 观感显示，其他格式可选择原彩或 OPS 观感，两类设置分别保存。
- **筛选与比较**：胶片条与网格两种浏览方式；星级评分和“保留／排除”标记；按星级、标记、文件类型、编辑状态和交付状态筛选；两张照片可并排按原尺寸联动比较。
- **图库**：为照片添加关键词，用普通集合和按条件自动更新的智能集合整理照片。
- **照片信息**：拍摄参数、设备、源文件详情和直方图，RAW 同样适用。
- **常用小功能**：旋转翻转、设为壁纸、文件关联；深色、浅色、米色三套主题；界面支持简体中文、English 和 Français。

### 编辑

- **调色台**：
  - 色温、色调、曝光、对比度、高光、阴影、白色、黑色。
  - 纹理、清晰度、去朦胧、自然饱和度、饱和度。
  - RGB 与单通道色调曲线、8 通道色彩混合（可用吸管在画面上点选颜色）、实时直方图和一键自动调整。
- **滤镜**：8 个内置滤镜（OPS 观感、鲜明、暖调、冷调、胶片、电影、黑白、高反差黑白），深浅用一个强度滑块调；在滤镜上还能加色彩分级、褪色、柔光、暗角和颗粒。可以导入 `.cube` LUT，把调好的效果存成自己的滤镜，也能导出到别的电脑。
- **局部蒙版**：线性渐变、径向渐变、画笔与擦除、选择主体、面部皮肤、眼睛、嘴唇、背景和整张照片；同一蒙版可由多个区域添加或减去组合，每个蒙版单独调整。
- **OPS 观感**：OPS 自行定义的影像风味，体现对色彩、明暗和层次的审美取向，为 RAW、JPG、PNG 等照片提供具有 OPS 风格的创作起点。它是一个内置滤镜，可以调强度、换成别的滤镜或去掉，也可以继续调整曝光、曲线与局部蒙版。
- **构图**：自由裁切与旋转、网格裁切、形状裁切和套索。
- **历史与项目**：多级撤销重做，历史面板可回到任意一步，编辑栈列出当前各步处理；按住即可对比原图（沿用当前裁切与旋转）；编辑可保存为 `.opsproj` 项目。

### 成组照片

- **成组调整**：以一张照片为样板，把选定的调整同步到所选照片或全部筛选结果，也可以统一增减曝光；每一批都可以撤销、重做或重试未成功的照片。
- **照片组与校准**：按拍摄时间、机型和镜头建议分组；对同组照片给出曝光匹配和 RAW 白平衡对齐建议，预览后统一应用。

### AI 工具

- **画质增强**：Real-ESRGAN 超分辨率（2×、4×、4K）与 NAFNet 降噪、去模糊，也可按原尺寸修复；亮度噪点与颜色噪点分别调节。
- **抠图**：U2Net 识别主体，另有按颜色抠图与套索抠图；可优化边缘，输出透明或纯色背景。
- **人像美颜**：基于人脸关键点，提供皮肤（磨皮、提亮、红润、锐化）、脸型（瘦脸、瘦鼻）、眼部（大眼、眼距）和精修（美白牙齿、祛痘祛斑、去眼袋）四组调节，支持一键自动与预设推荐。
- **证件照**：一寸、二寸、护照、签证、社保等尺寸预设与自定义尺寸；可更换背景色、按人脸位置自动构图，并支持排版。
- **AI 修图助手**：多会话，支持对话、规划、调整和 Agent 模式。助手的调整直接写进编辑历史，和手动调整一样可以撤销、重做或接着改；需要两个方案时生成 A／B 候选，在助手面板里对比，点“采用”后才写入。可以附一张参考图，也可以保存命名风格和偏好供以后使用。
- **模型与 GPU 计算**：显卡图像计算随安装包内置，显卡通过自检后自动加速调色、蒙版、裁切、美颜等处理。在“设置 → 性能与内存”可以选“优先 GPU”或“仅 CPU”，设置显存缓存，并查看 GPU、CPU 和显存占用。本地 AI 模型在“设置 → 工具与模型”下载、导入、卸载和设为默认。要用显卡加速 AI 模型推理，在“设置 → 运行环境”安装 DirectML 运行环境，重启后生效。

</details>

<details>
<summary>项目、草稿与输出细节</summary>

- **项目与草稿**：编辑自动保存为草稿，下次打开同一张照片继续；保存为 `.opsproj` 项目时一并保存处理步骤与历史。
- **保存结果**：由你决定覆盖原图还是另存副本；输出先写入临时文件并校验，再替换目标，失败或取消都不会损坏已有文件。
- **批量导出**：选好照片和输出预设后加入导出队列；入队时固定当时的编辑，之后再改照片不影响已入队的项目。队列可暂停、取消和重试失败项，完成记录可查询。
- **格式处理**：JPG、PNG、WebP、BMP、TIFF 互转；JPG 可指定目标文件大小（KB）；尺寸支持保持比例、裁切填满、补边适配和直接拉伸。
- **高位深与 PDF**：支持 16 位 TIFF 并保留透明度；多张图片可按顺序合并为一个 PDF。

</details>

## 安装与运行

### 下载 Windows 安装包

1. 打开 [最新版本](https://github.com/KpTanl/OpenPictureStudio/releases/latest)，在 **Assets** 中下载 `OpenPictureStudio-<版本>-setup.exe` 和同名 `.exe.sha256` 文件。
2. 核对安装包的 SHA256，双击 EXE，在安装向导里选择简体中文、English 或 Français，按提示完成安装。
3. 启动 OpenPictureStudio，打开照片或文件夹。安装版无需另装 Python 或 Rust；AI 模型和可选的 GPU 推理运行环境在设置中按需下载。

当前安装包未作代码签名；SmartScreen 出现提示时，核对来源和 SHA256 后按系统提示操作。[安装与升级指南](open-docs/installation.md)包含校验命令、首次运行提示、PowerShell 下载安装方式与升级说明。

### 升级与版本检查

直接运行新版安装包即可覆盖升级。程序还开着时，安装器会停在关闭页面，点 **“关闭程序并继续”** 即可；未保存的编辑会照常提示保存。现有设置、自定义资料目录、模型和项目会保留。增量更新与全面覆盖更新的区别见[安装与升级](open-docs/installation.md)。

从 0.18.0 起，安装版可以在程序里更新：顶栏出现“新版本”时点它下载，下载完成后点 **“重启并更新”**。安装版启动后自动检查一次正式版，运行中每小时再查一次，可在“设置 → 常规”关闭，或在“设置 → 关于”手动检查。检查和下载只连接 GitHub，发送应用版本及必要 HTTP 信息，GitHub 可见 IP 与请求时间。

### 快速上手

1. **打开与筛选**：打开一张照片或一个文件夹，用胶片条／网格浏览，按星级和“保留／排除”筛选。
2. **编辑**：进入编辑工作区，调整曝光、色彩和构图；需要时添加局部蒙版或美颜。处理步骤保留在历史中，可以撤销、重做和按住对比原图。
3. **保存与交付**：另存成品，或把选定照片加入批量导出队列；保存 `.opsproj` 项目可保留处理步骤和历史，便于继续编辑。

```mermaid
flowchart LR
    A[打开照片或文件夹] --> B[评分与筛选]
    B --> C[调色与局部调整]
    C --> D[批量导出]
    C --> E[保存 .opsproj 项目]
    E --> C
```

## 编辑工作流与 AI Agent

非破坏式调色、局部蒙版、历史记录与 `.opsproj` 项目共同保留编辑过程；成品通过保存或导出生成。内置助手支持对话、规划、调整与 Agent 模式，适用工具的调整进入同一份编辑历史，A／B 候选经“采用”后写入。

当前助手已覆盖调色、美颜、选片、成组和导出等能力；更多工具覆盖、外部 Agent 接口与完整离屏工作流见[路线图](open-docs/roadmap.md)。专业像素图层、破坏式编辑与生成式编辑属于后续发展方向。

### AI 服务与隐私

AI 修图助手使用你在“设置 → AI 服务”中配置的连接和模型，未配置时不会发出请求。密钥通过 Windows DPAPI 加密后保存在本机。

默认首轮附带当前照片的预览，可改为原始画面或“不发送照片”。文字、参数和照片分析按所选上下文发送；会话、附件和风格保存在本机。配置步骤、完整发送规则与常见连接问题见[AI 服务与隐私指南](open-docs/ai-services.md)。

## 技术架构

```mermaid
flowchart TD
    UI["PySide6 桌面界面"] --> APP["Application 应用服务 · 调度 / 预算 / 缓存"]
    APP --> CORE["Core · Image Engine / Workflow Engine / Project Model"]
    APP --> GPU["wgpu / D3D12 通用 GPU（整幅与分条带）"]
    APP --> AI["DirectML AI 推理"]
    CORE --> CPU["Rust / Rayon / AVX2 SIMD 原生 CPU"]
    CORE --> PY["Python / NumPy 兼容路径"]
```

- **界面与核心**：桌面界面用 **Python／PySide6**。Image Engine 负责图像操作，Workflow Engine 负责流程编排，Project Model 负责项目保存。CPU 和显卡按同一套颜色、透明度和几何规则计算。
- **显卡计算（wgpu／D3D12）**：启动后在后台挑选显卡并做数值自检，通过后启用。自检结果存在本机，下次启动更快。显卡计算和 DirectML 模型推理共用一份显存预算。超出显存的大图在支持的工具下改为分条带计算。
- **CPU 计算（Rust + Rayon + AVX2）**：调色、色彩转换、曲线、RAW 转换、滤波、重采样和显示输出由 Rust 多线程计算。CPU 支持 AVX2 时自动启用，否则用通用 Rust 代码。
- **少算重复的部分**：工作流检查点、代理预览、按可见区域读回和源图磁盘缓存，都用来避免重复计算。

详见[架构与原生加速](open-docs/architecture.md)与[系统要求与性能](open-docs/performance.md)。

## 系统要求

| 项目 | 基础使用建议 | 推荐配置 | 更优建议 |
| --- | --- | --- | --- |
| 系统 | Windows 10/11，64 位 | Windows 10/11，64 位 | Windows 10/11，64 位 |
| CPU | x64，现代多核 CPU | 7 代英特尔 i5 或 1 代锐龙及更强处理器 | 12 代英特尔处理器或 5 代锐龙处理器及更强处理器 |
| 内存 | 8 GB，面向浏览和轻量编辑 | 16 GB，面向 RAW 与多工具编辑 | 32 GB 及以上，面向高像素、多蒙版和批量任务 |
| GPU | 支持 DirectX 12 的集成显卡（或 2 GB 显存独显） | 4 GB 显存及以上独显（如 GTX 1650 及以上） | 6–8 GB 显存及以上独显（如 RTX 2060 及以上） |
| 存储 | 可用空间 3 GB | 可用空间 6 GB，建议使用 SSD | 可用空间 12 GB，建议使用 SSD |

以上配置可作为选择电脑的参考。不同配置适合处理多大的照片、显存与内存怎么分配，以及显卡和 CPU 的实测耗时，见[系统要求与性能](open-docs/performance.md)。

## Roadmap

写代码的 AI Agent 发展得快，是因为编程有开放的工具接口和共享的操作历史。图像创作也需要这样的基础。OPS 从专业照片处理出发，做人和 AI Agent 共用的开放平台：人可以手动编辑，也可以指挥 AI；AI 可以提建议，也可以直接修改。

| 发展阶段 | 主要方向 |
| --- | --- |
| 一 · Agent 成为创作伙伴 | AI Agent 理解画面、你的需求和风格，提出建议，选择工具，完成更精细的编辑；外部 Agent 也能直接调用 OPS 的工具 |
| 二 · 每个人的 AI 工作室 | 你定下风格和处理要求，AI Agent 自动完成整组照片的编辑；满意的修图可以存成流程，在后台批量运行 |
| 三 · 图层、合成与生成式 AI | 在现有修图之上加入图层、合成和生成式 AI，同时清楚地区分原始拍摄内容和 AI 生成的内容 |
| 四 · 开放扩展生态 | Everything is Plugin：提供公共 API 与插件 SDK，人和 AI Agent 都能创造工具，也能使用别人分享的工具 |

性能、稳定性与兼容性持续贯穿各阶段。项目愿景、分阶段规划与技术演进见[完整发展路线图](open-docs/roadmap.md)。

<details>
<summary><strong>常见问题</strong></summary>

<details>
<summary><strong>安装后还需要安装 Python 或 Rust 吗？</strong></summary>

Windows 安装包自带运行所需的依赖，安装完成后即可使用。AI 模型和可选的 GPU 推理运行环境在设置中按需安装。

</details>

<details>
<summary><strong>可以离线使用吗？</strong></summary>

照片浏览、调色、裁切、项目保存和导出可离线使用；本地 AI 工具准备好模型与运行环境后，也可离线处理。下载模型、检查更新和调用在线 AI 修图助手需要网络。

</details>

<details>
<summary><strong>必须有独立显卡吗？</strong></summary>

不需要。看图、调色和全部基础编辑在纯 CPU 下均可完整运行；当电脑具备支持 DirectX 12 且通过自检的显卡时，通用图像计算（wgpu／D3D12）会自动启用，也可以在“设置 → 性能与内存”切换为“仅 CPU”。需要 GPU 加速本地 AI 模型推理时，可在“设置 → 运行环境”按需安装 DirectML 运行环境，重启后生效。

</details>

<details>
<summary><strong>为什么 RAW 刚打开时，颜色或亮度会发生变化？</strong></summary>

打开 RAW 时会先显示相机内嵌预览，完整解码后再按所选显示方式更新画面。在“设置 → 图片显示”中，可为 RAW 选择“相机预览”“原彩”或“OPS 观感”；其他格式的显示方式单独设置。

</details>

<details>
<summary><strong>什么是 OPS 风格？</strong></summary>

OPS 风格在界面中称为“OPS 观感”，是 OPS 自行设定的一种影像风味，包含对色彩、明暗、对比和层次的审美取向。选择它，就能以 OPS 的整体风格为起点，再融入自己的创作判断。

OPS 观感是一个内置滤镜，支持 RAW、JPG、PNG 等格式。

| 位置 | 作用 |
| --- | --- |
| 设置 → 图片显示 | 选“OPS 观感”时，新打开的照片自动加上滤镜“OPS 观感”；选“原彩”时不加 |
| 滤镜 | 点“OPS 观感”加上，点“无”去掉；用“强度”调深浅 |
| 调色 → 观感 | 只对 RAW 显示。“标准”让 RAW 的起点接近相机直出，“原彩”不加这层底子 |

OPS 观感和其他滤镜一样随项目保存，也用在导出结果里。这项处理在本机完成，无需下载 AI 模型。

用旧版本编辑过的照片，画面保持不变，调色里显示“OPS 观感（旧版）”。点“改用滤镜”就换成新的滤镜，画面会略有变化。

</details>

<details>
<summary><strong>怎么用滤镜？</strong></summary>

在编辑工作区打开“滤镜”。缩略图用的就是这张照片，已经带上前面的调色。

- 点一个滤镜就加上它，点“无”去掉。每点一次记一步历史。
- 用“强度”调深浅。
- 下面的色彩分级、褪色、柔光、暗角和颗粒，可以在滤镜上继续调。
- “导入…”可以导入 `.cube` LUT 或 `.opsfilter` 滤镜。
- “存为滤镜…”把现在的效果存成自己的滤镜，可以起名、分类。勾选“包含当前调色”，会把对比度、曲线、色彩混合、鲜艳度和饱和度一起存进去。
- 右键自己的滤镜，或点“⋯”，可以重命名、改分类、导出、删除。导出成 `.opsfilter` 可以带到别的电脑；导出成 `.cube` 可以给其他软件用。

</details>

<details>
<summary><strong>调整照片会直接覆盖原图吗？</strong></summary>

浏览、调参和保存编辑草稿不会覆盖原图。生成成品时，可选择另存副本或保存到原路径；需要保留原始文件时，请另存到新的文件名或输出目录。

</details>

<details>
<summary><strong>关闭后还能继续编辑吗？</strong></summary>

编辑会自动保存为本图草稿，重新打开同一张照片可继续。另存为 `.opsproj` 项目可明确保存处理步骤和历史；需要分享或交付成品时，保存或导出为 JPG、PNG、TIFF 等图片格式。

</details>

<details>
<summary><strong>为什么有些 AI 工具提示缺少模型？</strong></summary>

在“设置 → 工具与模型”中下载或导入所需模型，再在工具面板中选择。AI 抠图和证件照的 AI 换背景使用 U2Net；证件照的保留原背景、裁切、尺寸调整和排版不需要模型。安装版的模型默认保存到 `%APPDATA%\OpenPictureStudio\OpenPictureStudio\models`；已保存的项目按准确的模型版本恢复。

</details>

<details>
<summary><strong>AI 修图助手需要怎样配置？</strong></summary>

在“设置 → AI 服务”中添加连接，填写服务地址、所需的 API 密钥和模型，再在助手中选择已配置的模型。参考图分析需要模型支持图片输入，Agent 工具需要开启工具调用能力。本地超分辨率、降噪、抠图等工具使用单独下载的模型。详细步骤见[AI 服务与隐私指南](open-docs/ai-services.md)。

</details>

<details>
<summary><strong>AI 助手会发送照片吗？</strong></summary>

配置服务后，默认首轮会发送当前照片的预览；可以在输入框下方选择“不发送照片”。完整发送规则见[AI 服务与隐私](open-docs/ai-services.md)。本地 AI 工具使用下载到本机的模型。

</details>

<details>
<summary><strong>大图编辑卡顿或提示内存不足怎么办？</strong></summary>

默认情况下，画布预览按屏幕像素计算，超出单卡显存的大图在支持的工具链下会自动启用 GPU 分条带计算。如需进一步控制内存或显存占用，可在“设置 → 性能与内存”中将画布预览模式改为“始终 1600 预览”，调整显存缓存或软件内存占用上限，并减少预加载范围或暂停其他批量任务。预览模式只影响编辑时的画布显示，导出尺寸仍由输出设置决定。配置建议见[系统要求与性能](open-docs/performance.md)。

</details>

<details>
<summary><strong>模型和缓存占用空间，可以清理或更换位置吗？</strong></summary>

在“设置 → 存储空间”中可查看占用、清理缓存和更改资料位置；清理与迁移按提示在下次启动时执行。模型通过“设置 → 工具与模型”卸载；项目重新使用该模型计算时，需要安装对应版本。

</details>

<details>
<summary><strong>发现新版本会自动安装吗？</strong></summary>

不会。有新版本时只在顶栏提醒，你点“下载”才会下载，点“重启并更新”才会安装。[安装指南](open-docs/installation.md)中的 PowerShell 命令也只有在你主动执行时才会下载安装包。

</details>

</details>

## 贡献、许可证与第三方声明

### 问题反馈

请在 [GitHub Issues](https://github.com/KpTanl/OpenPictureStudio/issues) 中附上应用版本、Windows 版本、复现步骤，以及相关截图或日志。公开提交前请检查附件中的个人信息和服务密钥。

运行日志默认写在 `%APPDATA%\OpenPictureStudio\OpenPictureStudio\logs\openpicturestudio.log`，安装版和源码运行相同。日志位置、单份大小（默认约 2 MB）和保留的旧日志份数（默认 3 份）可在“设置 → 存储空间”修改，那里也能直接打开日志所在的文件夹。反馈问题时附上日志，便于定位。

### 许可证与第三方依赖

原创代码采用 [MIT License](LICENSE)，第三方依赖、模型和资源分别遵循各自许可。当前使用 PySide6 Essentials、Shiboken 与 Qt；发行物附带 `THIRD_PARTY_NOTICES.txt`、`licenses/`、`SOURCE.txt`、`components.json` 及适用许可文本。

自 0.17.0 起，界面组件由 PyQt6 改为 PySide6，安装包不再整体按 GPLv3 分发。0.16.1 及更早版本的许可以该版本随附文件为准。详见[许可证与第三方组件](open-docs/licensing.md#从-pyqt6-迁移到-pyside6)。标志与真实产品截图的来源见[素材来源](.github/assets/readme/SOURCES.md)。

### 文档导航

| 文档 | 内容 |
| --- | --- |
| [安装与升级](open-docs/installation.md) | 校验、SmartScreen、三语向导、覆盖升级与修复 |
| [AI 服务与隐私](open-docs/ai-services.md) | 连接与模型配置、助手使用、照片发送与资料保存 |
| [开发与构建](open-docs/building.md) | 源码运行、原生模块、安装包与 CI |
| [架构与原生加速](open-docs/architecture.md) | 当前分层、CPU 兼容与 GPU 管线演进 |
| [图像插件接口](open-docs/image-plugins.md) | 受信插件注册、`image/1` 协议、辅助产物与样例 |
| [系统要求与性能](open-docs/performance.md) | 配置建议与图像处理实测性能 |
| [路线图](open-docs/roadmap.md) | 产品愿景、发展阶段与技术演进 |
| [许可证与第三方组件](open-docs/licensing.md) | MIT、Qt、模型与对应源码 |
