<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lc-lib-logo-dark.svg">
    <img src="app/assets/branding/lc-lib-logo.svg" width="360" alt="LC-Lib Conversion Tools">
  </picture>
</p>

<p align="center">
  <b>简体中文</b> · <a href="README.en.md">English</a>
</p>

<h1 align="center">LC-Lib Conversion Tools</h1>

<p align="center"><i>Design By Insight, Not Hindsight</i></p>

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="docs/images/release-badge.svg" alt="Release"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml"><img src="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg" alt="Windows build"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6" alt="Windows 10 / 11 x64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
</p>

---

**面向硬件开发与 PCB 设计的 Windows 便携元件库工具。** 通过立创商城或 C 编号获取元件，按符号、封装、3D 模型、商品图片和 PDF 数据手册的顺序直接预览，并批量导出带 3D 模型的 Altium Designer / KiCad 元件库及 STEP / OBJ / PDF 文件。

内置封装几何检查、阻容感 IPC-7351 标称比对、基于立创 EDA 库模型的 3D 模型尺寸/位置一致性校对，以及基于内嵌 PDF 数据手册人工确认尺寸的封装与 3D 手册核对。设置中的 AI 服务页目前为预留占位，并标明尚未开发。

下载单文件 `LC-Lib.Conversion.Tools.exe` 即可运行，或下载 `LC-Lib.Conversion.Tools-directory.zip` 解压一次后直接运行免解压目录版；均无需安装 Python 或目标 EDA 软件。默认将 STEP 模型关联到封装（AD PcbLib 与 KiCad 9/10 内嵌，KiCad 8 使用外置模型）。

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.exe"><b>下载 Windows 程序</b></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools-directory.zip">免解压目录版</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.zip">完整源码包</a>
  &nbsp;·&nbsp;
  <a href="app/README.md">使用说明</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues">问题反馈</a>
</p>

> 本项目基于原作者 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 维护，是非官方分支而非原作者的官方发布。原项目版权归原作者及贡献者所有；本分支遵循 [AGPL-3.0-or-later](LICENSE)，保留上游版权与 [第三方声明](app/licenses/THIRD-PARTY.md)，修改部分同样按该许可证提供。

## 界面预览

> 截图中的账号与本地路径已打码处理。

### 3D 校对 · 扫描过程

<p align="center">
  <img src="docs/images/readme/check-3d-scan.png" alt="3D 模型校对扫描过程" width="100%">
</p>

<p align="center"><sub>按“读取元件数据 → 获取立创模型 → 放置变换对齐 → 尺寸与标称比对”展示真实校对阶段，完成后输出结果卡片。</sub></p>

### 3D 校对 · 结果与关闭

<p align="center">
  <img src="docs/images/readme/check-3d-result.png" alt="3D 模型校对结果卡片与关闭校对按钮" width="100%">
</p>

<p align="center"><sub>存疑点以编号标记在俯视对齐图中并与列表对应；“关闭校对”位于结果卡片上边沿外侧，不遮挡卡片文字。</sub></p>

### 封装校对 · 画布扫描 HUD

<p align="center">
  <img src="docs/images/readme/check-footprint.png" alt="封装校对扫描 HUD" width="100%">
</p>

<p align="center"><sub>封装画布直接呈现焊盘定位、检查阶段与通过 / 存疑 / 异常结果，标题栏同步显示统一状态胶囊。</sub></p>

### 手册核对 · 内嵌 PDF 弹窗

<p align="center">
  <img src="docs/images/readme/datasheet-review.png" alt="手册核对弹窗、参数示意图与字段表" width="100%">
</p>

<p align="center"><sub>左侧内嵌数据手册 PDF，右侧提供参数示意图、候选值、页码与原文片段；弹窗可自由拖拽缩放，示意图会按识别到的封装类型切换，IC 与阻容感、二极管、晶体管等共用同一套字段。</sub></p>

### 工作台与 3D 模型预览

<p align="center">
  <img src="docs/images/readme/workspace-3d.png" alt="3D 模型预览与下载列表" width="100%">
</p>

<p align="center"><sub>批量载入器件，左侧管理下载列表，右侧直接预览立创 EDA 库关联的 3D 模型。</sub></p>

### PDF 数据手册在线预览

<p align="center">
  <img src="docs/images/readme/datasheet-pdf.png" alt="应用内 PDF 数据手册预览" width="100%">
</p>

<p align="center"><sub>应用内翻页、缩放与适应宽度，随时核对手册参数；放大后可按住空格键切换手型拖动平移。</sub></p>

### 立创商城 · 收藏与购物车

<p align="center">
  <img src="docs/images/readme/store-favorites.png" alt="立创商城收藏与图文简介预览" width="100%">
</p>

<p align="center"><sub>收藏、购物车、搜索与订单统一为清晰表格，支持分页、跨页勾选、商品编号点击复制与悬停图文简介。</sub></p>

<p align="center">
  <img src="docs/images/readme/store-cart.png" alt="立创商城购物车与商品简介预览" width="100%">
</p>

<p align="center"><sub>一屏浏览图片、编号、简介、参考单价、库存与状态，勾选后可直接导入下载列表。</sub></p>

## 核心特性

### 界面与交互

- **统一的卡片式界面**：提供浅色 / 深色主题；预览标题栏以统一的「封装校对」「3D 校对」「手册核对」状态胶囊呈现各维度结果，点击即可重新校对或打开手册核对弹窗。
- **设置中心**：整合为「外观与网络、AI 服务、日志与诊断、帮助、关于与支持」五页，修改即生效，首次启动打开「关于与支持」；「外观与网络」页布局紧凑，无需右侧滚动条，侧栏版本号双行完整显示。
- **窗口与布局**：下载列表与预览分栏可拖动并双击恢复默认；预览画布切换内容时保持尺寸与位置稳定；托盘支持双击或右键菜单恢复；订单关键列与下载列表表头 / 内容居中，详情预览图随窗口自适应。

### 元件获取与下载列表

- 输入 C 编号或从商城导入器件，自动补全型号、品牌、库存与参考单价；中文界面优先读取立创商城国区人民币单价（`¥`，优先使用已保存的登录会话，其次使用立创 EDA 元件数据中的国内站人民币参考价），English 使用 LCSC International 美元单价（`US$`）；支持换行、空格和逗号分隔，重复载入自动去重追加。
- 支持勾选 / 反选、删除已勾选器件、预览、取消与批量下载；删除列表记录不会删除已下载文件。
- 默认导出目录为便携 EXE 同级的 `LCSC3D\downloads`，也可在界面中自行选择。

### 立创商城

- 覆盖 **搜索商品、分类筛选、我的收藏、购物车、我的订单** 及 **器件导入下载列表**。
- **搜索商品**：按 C 编号、型号或关键词搜索，对当前页结果按分类、品牌和封装进行本地筛选；支持分页、跨页勾选、只读单价 / 库存 / 状态与商品图文预览，并可点击复制商品编号。
- **我的收藏**：支持微信扫码、账号密码或手机验证码登录（全部在应用内原生界面完成），登录后可搜索收藏、添加或取消收藏，并导入下载列表或购物车；默认记住登录，登录会话使用系统加密保存。
- **购物车**：支持切换多个购物车与按分组筛选，选择框始终显示准确数量（清空后显示 `(0)`，刷新 / 移除后同步更新），查看商品图片、编号、简介、参考单价、库存与状态，可移除商品、导入下载列表或在系统浏览器中打开商城继续结算；订单筛选等下拉框使用统一主题样式，最多显示 6 行并将选中项居中。
- **我的订单**：查看订单列表与订单明细，关键列居中显示。
- **导入下载列表**：搜索、收藏与购物车均可勾选多个器件一键导入下载列表；中文使用立创商城，English 切换 LCSC International。

### 五类预览与合并视图

- **符号 / 封装**：加载官方 SVG 预览，支持缩放、平移与适应窗口；AD 目标下可切换嘉立创 / AD 符号风格与多单元符号，符号风格选择框采用紧凑固定宽度，不随预览栏拉伸。预览模式按钮按「符号 / 封装 / 3D 模型 / 商品图片 / 数据手册」排列。
- **3D 模型**：WebGL 渲染立创 EDA 库模型，支持拖动旋转、滚轮缩放、右键平移与适应窗口。
- **商品图片**：使用商城官方原图并平滑缩放，支持上一张 / 下一张、滚轮缩放、Ctrl+滚轮切换与拖动平移，切换时保留当前画面直到新图加载完成。
- **PDF 数据手册**：应用内 QtPdf 预览，支持翻页、缩放、适应宽度与保存；放大超出预览区域后可按住空格键切换手型拖动平移；数据手册优先通过官方 EDA 元件编号直连商城详情页解析，国内商品页受限时回退到 LCSC 官方国际站商品页的数据手册链接。
- **合并视图**：点击预览标题栏的「合并视图」打开独立弹窗，按「符号 / 封装 / 3D 模型」三栏并排展示；点击符号引脚或封装焊盘会联动把符号与封装中的实际引脚 / 焊盘图形用独立高对比翠绿色高亮（与红色焊盘、蓝色引脚文字形成明显区分，不叠加遮盖框或编号徽章），封装视图按官方焊盘属性叠加白色焊盘编号；底部显示引脚编号、名称、焊盘外沿尺寸与内孔直径；点击一侧引脚 / 焊盘时，另一侧视图会自动追踪并把对应图形居中、必要时适度放大，播放短暂的翠绿色扩散定位光效后保持实际元素高亮；符号与封装支持以光标为锚点的滚轮缩放、拖动平移与适应窗口，3D 模型支持旋转、缩放与平移。弹窗不置顶、不阻塞主窗口操作，可通过标题栏关闭按钮、底部「关闭」或 Esc 手动关闭。
- 3D 与符号 / 封装预览通过系统 Microsoft Edge WebView2 运行时渲染，商品参数采用双栏自动对齐，商城表格悬停可查看图文简介。

### 校对与手册核对

- **统一状态胶囊**：预览标题栏的「封装校对」「3D 校对」「手册核对」以统一状态显示（未核对 / 核对中 / 通过 / 已确认 / 存疑 / 异常），悬停可查看明细。
- **封装校对**：在封装预览与导出时自动检查符号引脚与焊盘编号一致性、焊盘重叠、钻孔与孔环、槽孔、多层焊盘、异常范围和丝印提示，并在封装画布以扫描 HUD 呈现真实检查阶段与结果；两脚贴片阻容感按 IPC-7351 标称密度（B）参考焊盘比对间距、长宽并分级提醒（原厂数据手册推荐焊盘优先于 IPC 参考值）。存疑 / 异常或手动校对时结果保留在画布上，点击结果卡片上边沿外侧的「关闭校对」收起。
- **3D 校对**：将立创 EDA 库关联的 OBJ 模型包络按放置参数变换后，与封装焊盘范围及封装 / 型号名称中的 L/W/H 标注比对，用俯视对齐图与编号标记显示错位、比例异常、90° 方向差异和尺寸偏差等存疑点；结果会等待 3D 模型在画布中加载完成后再显示并结束扫描。自动校对通过时结果自动收起，存疑 / 异常或手动校对时保留过程与结果，可点击结果卡片上边沿外侧的「关闭校对」收起。
- **手册核对**：点击「手册核对」状态胶囊打开独立的紧凑型内嵌 PDF 核对弹窗（不使用系统原生弹窗）。左侧显示数据手册 PDF，可翻页与缩放；右侧会根据识别到的封装类型（BGA / 栅格阵列、插件 / 通孔、四边引脚 IC、双边引脚 IC、片式两端封装，未识别时使用通用示意）切换对应参数示意图，标注 L / W / H / e / b / l / d / X / Y 与焊盘 / 引脚数量，并提供由本地规则从 PDF 文本提取的候选值、页码与原文片段（不调用 AI），支持外形图 / 推荐焊盘图的重复尺寸标注；不猜测无标签尺寸，重新提取会清除过期字段并对已确认值的差异给出待确认提示。点击候选可跳转到对应页；字段支持直接键入，清空即恢复未设置。弹窗默认更大、居中并可拖动边缘或四角等比例缩放；IC 与阻容感、二极管、晶体管等均使用同一套字段，按数据手册或推荐焊盘图填写对应尺寸，不适用项留空即可。
- **统计口径**：封装 / 3D 状态胶囊只统计原生几何与名称标注检查，手册核对胶囊与 HUD 摘要分别统计人工基准比对；指标栏分别显示异常与提醒数量；3D 包络按封装名称中的引脚跨度 `LS` 核对含引脚方向，已由人工基准覆盖的尺寸轴不重复生成名称标注结论。
- **人工确认与比对**：候选不会自动生效，须人工对照原文核对后点击「保存并重新核对」。确认后封装比对焊盘编号数、引脚间距、焊盘宽长、焊盘外沿跨距与插件焊盘内孔直径（单个焊盘宽长与内孔取带编号焊盘中位数，多边形 / 椭圆等不规则焊盘按外沿包络计算），跨距 X / Y 自动匹配坐标轴方向（记录轴对调标志）；3D 模型比对本体 L/W/H（允许 90° L/W 互换）与模型中心偏移；偏差超过容差提醒，超过 2 倍容差异常。检测到多个封装版本的数据手册不自动填充，需按当前封装手动填写。
- **数据范围**：未完成手册核对时仅校验立创 EDA 库 OBJ 与封装及名称标注；即使完成手册核对，当前也不包含 Pin1 极性 / 引脚语义核对或原厂 CAD / STEP 模型比对，不能确保与数据手册或实物完全一致。结果横幅底部常驻免责声明「校对不能确保一定准确，投产使用前请务必再次核对」。
- **AI 服务**：**设置 → AI 服务** 页当前仅为预留占位并明确标注 AI 功能尚未开发；封装检查、IPC 比对、手册核对与 3D 模型校对均不依赖 AI。

### 导出与 3D

- 支持 Altium Designer `.SchLib` / `.PcbLib` 与 KiCad 8 / 9 / 10 符号库、封装库，支持合并、追加及工程库导入。
- 默认将 STEP 模型关联到封装（AD PcbLib 与 KiCad 9/10 内嵌，KiCad 8 使用外置模型）；缺少模型时仍导出可用的二维封装。
- 修改已有库或工程前自动保留原文件副本，支持多器件合并导出与逐器件独立导出。

### 轻量分发、原生核心与诊断

- 3D 与符号 / 封装预览使用系统 WebView2 运行时，不再随包携带 Chromium，单文件 EXE 约 36 MB；同时提供免解压目录版（解压一次即可直接运行，无需每次启动解压）。
- 封装几何与 IPC 检查、IR 结构校验及 EasyEDA 自定义焊盘轮廓识别由随包提供的原生 CLI 核心经 JSON 协议执行，不可用时自动回退到内置实现。
- 网络重试、任务取消与旧响应过滤；支持日志等级调整、诊断打包与清除后继续记录；配置、日志与缓存统一位于 `%LOCALAPPDATA%\LCSC3D\`。

## 快速开始

下载并运行 `LC-Lib.Conversion.Tools.exe`，或解压 `LC-Lib.Conversion.Tools-directory.zip` 后运行目录中的 `LC-Lib.Conversion.Tools.exe`（Windows 10 / 11 x64）。

单文件 EXE 自更新会下载并替换自身；目录版在检查到新版后引导从发布页下载新的目录压缩包覆盖解压。下载、商城与在线预览需要联网；3D 与符号 / 封装预览需要系统 Microsoft Edge WebView2 运行时（Windows 11 自带，Windows 10 通常随 Edge 安装），3D 预览需要支持 WebGL 的显卡驱动。

详细操作见 [使用说明](app/README.md)，源码运行、构建与发布流程见 [贡献指南](CONTRIBUTING.md)。

## 赞助与支持

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="支付宝与微信收款二维码">
  <br><br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor.svg" height="32" alt="帮作者喂点Token~"></a>
  <br><br>
  <sub>感谢你支持 LC-Lib Conversion Tools 的开发与维护！ · 支付宝 / 微信<br>您也可以选择直接赞助和支持原作者，在此再次感谢原作者的付出：<a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## 来源与许可

项目代码采用 [AGPL-3.0-or-later](LICENSE)，上游版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及贡献者所有。符号、封装和模型来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/) 与 [EasyEDA 官方库](https://easyeda.com/)，软件许可证不替代元件数据自身的版权与使用条件。问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)。