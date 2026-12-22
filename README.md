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
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/github/v/release/Nathann-Yuu/LCSC3D-NaT-Yu?label=release&amp;color=007ec6" alt="Release"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml"><img src="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg" alt="Windows build"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest"><img src="https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6" alt="Windows 10 / 11 x64"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL--3.0-blue.svg" alt="License: AGPL-3.0"></a>
</p>

---

**面向硬件开发与 PCB 设计的 Windows 便携元件库工具。** 通过立创商城或 C 编号获取元件，按符号、封装、3D 模型、商品图片和 PDF 数据手册的顺序直接预览，并批量导出带 3D 模型的 Altium Designer / KiCad / Cadence 元件库及 STEP / OBJ / PDF 文件，可同时生成 Excel BOM 清单。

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

> 本项目基于原作者 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 维护，是非官方分支而非原作者的官方发布。原项目版权归原作者及贡献者所有；本分支遵循 [AGPL-3.0-or-later](LICENSE)，保留上游版权与 [第三方声明](app/licenses/THIRD-PARTY.md)，修改部分同样按该许可证提供。相关商标与元件数据权利说明见 [商标与非官方声明](TRADEMARKS.md)。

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

### 符号预览与合并视图入口

<p align="center">
  <img src="docs/images/readme/symbol-preview.png" alt="符号预览、五类预览切换与合并视图入口" width="100%">
</p>

<p align="center"><sub>符号预览直接呈现官方 SVG；标题栏依次排列「符号 / 封装 / 3D 模型 / 商品图片 / 数据手册」并保留「合并视图」入口，AD 目标下显示紧凑的符号风格选择框。</sub></p>

### 符号拆分与完整符号单元

<p align="center">
  <img src="docs/images/readme/symbol-split.png" width="49%" alt="符号拆分弹窗：所有IO、单元筛选与引脚别名">
  <img src="docs/images/readme/complete-symbol-unit.png" width="49%" alt="未勾选符号拆分时的完整符号单元弹窗">
</p>

<p align="center"><sub>「所有IO」查看全部引脚，选中单元仅显示对应引脚；双击单元重命名，双击引脚名称追加别名并保留原名。未勾选「符号拆分」时以「完整符号单元」编辑同一组引脚。</sub></p>

### 深色主题与 Cadence 导出

<p align="center">
  <img src="docs/images/readme/dark-workspace.png" width="49%" alt="深色主题工作台与保持原色白底的 AD 风格符号预览">
  <img src="docs/images/readme/cadence-export.png" width="49%" alt="Cadence 导出选项与未检测到 Cadence 安装提示">
</p>

<p align="center"><sub>深色主题仅作用于界面，符号预览保留白色画布与原始软件风格配色；未检测到 Cadence 时版本框直接显示「未检测到 Cadence 安装」，OrCAD / Allegro 选项保持可用。</sub></p>

### 启动支持弹窗

<p align="center">
  <img src="docs/images/readme/support-popup.png" alt="启动时显示的支持作者二维码弹窗" width="70%">
</p>

<p align="center"><sub>前 7 次启动自动弹出支持作者二维码，之后不再主动打开，仍可从「关于与支持」手动查看；点击空白仅收起二维码，左侧导航正常切换，右上角关闭或按 Esc 退出设置页。</sub></p>

### 合并视图 · 引脚 / 焊盘联动追踪

<p align="center">
  <img src="docs/images/readme/merged-view-tracking.png" alt="合并视图引脚联动高亮与追踪定位" width="100%">
</p>

<p align="center"><sub>点击符号引脚或封装焊盘时，两侧实际图形以翠绿色高亮，另一侧自动居中追踪并播放短暂定位光效；封装视图显示白色焊盘编号，底部显示引脚与焊盘尺寸。</sub></p>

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

- **统一的卡片式界面**：提供浅色 / 深色主题；符号预览保留白色画布，确保各软件符号风格配色准确；预览标题栏以统一的「封装校对」「3D 校对」「手册核对」状态胶囊呈现各维度结果，点击即可重新校对或打开手册核对弹窗。
- **设置中心**：整合为「外观与网络、AI 服务、日志与诊断、帮助、关于与支持」五页，修改即生效，前 7 次启动自动弹出「关于与支持」与支持作者二维码，之后不再主动打开，仍可随时从设置打开；点击空白收起二维码，左侧导航正常切换，右上角关闭或按 Esc 退出设置页；「外观与网络」页布局紧凑，无需右侧滚动条，侧栏版本号双行完整显示。
- **窗口与布局**：下载列表与预览分栏可拖动并双击恢复默认；预览画布切换内容时保持尺寸与位置稳定；托盘支持双击或右键菜单恢复；订单关键列与下载列表表头 / 内容居中，详情预览图随窗口自适应。

### 元件获取与下载列表

- 输入 C 编号或从商城导入器件，自动补全型号、品牌、库存与参考单价；中文界面优先读取立创商城国区人民币单价（`¥`，优先使用已保存的登录会话，其次使用立创 EDA 元件数据中的国内站人民币参考价），English 使用 LCSC International 美元单价（`US$`）；支持换行、空格和逗号分隔，重复载入自动去重追加。
- 支持勾选 / 反选、删除已勾选器件、预览、取消与批量下载；首列复选框可单击独立勾选，点击其他区域与商城表格一致仅选中并勾选当前行、取消其他行，支持 Ctrl / Shift 多选；删除列表记录不会删除已下载文件。
- 默认导出目录为便携 EXE 同级的 `LCSC3D\downloads`，也可在界面中自行选择。

### 立创商城

- 覆盖 **搜索商品、分类筛选、我的收藏、购物车、我的订单** 及 **器件导入下载列表**。
- **搜索商品**：按 C 编号、型号或关键词搜索，对当前页结果按分类、品牌和封装进行本地筛选；支持分页、跨页勾选、只读单价 / 库存 / 状态与商品图文预览，并可点击复制商品编号。
- **我的收藏**：支持微信扫码、账号密码或手机验证码登录（全部在应用内原生界面完成），登录后可搜索收藏、添加或取消收藏，并导入下载列表或购物车；默认记住登录，登录会话使用系统加密保存。
- **购物车**：支持切换多个购物车与按分组筛选，选择框始终显示准确数量（清空后显示 `(0)`，刷新 / 移除后同步更新），查看商品图片、编号、简介、参考单价、库存与状态，可移除商品、导入下载列表或在系统浏览器中打开商城继续结算；订单筛选等下拉框使用统一主题样式，最多显示 6 行并将选中项居中。
- **我的订单**：查看订单列表与订单明细，关键列居中显示。
- **导入下载列表**：搜索、收藏与购物车均可勾选多个器件一键导入下载列表；中文使用立创商城，English 切换 LCSC International。

### 五类预览与合并视图

- **符号 / 封装**：官方 SVG 预览，支持缩放、平移和适应窗口；官方尚未绘制时显示「暂未绘制…」中性占位；AD 目标可切换嘉立创 / AD 符号风格与多单元符号；启用「符号拆分」后，符号预览按拆分后的单元依次显示真实引脚图形并保留引脚别名；官方已提供多单元的符号会禁用二次拆分；符号预览在深色主题下仍保留白色画布，确保嘉立创 / AD / KiCad 风格颜色不被改写。
- **3D 模型 / 商品图片 / PDF 数据手册**：3D 模型支持旋转、缩放与平移，旧版元件接口缺失时从官方封装记录解析模型关联；商品图片支持切换、缩放与拖动，商城搜索受限时从官方商品页补全图片信息；PDF 使用内嵌 QtPdf 预览，支持翻页、缩放、适应宽度与保存，官方详情页受限时回退 LCSC 国际站的数据手册链接。
- **合并视图**：三栏并排显示符号、封装与 3D 模型；点击引脚或焊盘会联动高亮两侧实际图形、显示白色焊盘编号，并让另一侧自动居中缩放追踪、播放短暂的角标锁定与十字扩散扫描定位光效；热点中心锚定在引脚线条 / 焊盘本体上而非名称文字；底部显示引脚编号、名称与焊盘尺寸。
- 预览按「符号 / 封装 / 3D 模型 / 商品图片 / 数据手册」排列；3D 与符号 / 封装预览使用系统 WebView2 运行时，商城表格悬停可查看图文简介。

### 校对与手册核对

- **统一状态胶囊**：标题栏「封装校对」「3D 校对」「手册核对」统一显示未核对 / 核对中 / 通过 / 已确认 / 存疑 / 异常，悬停可查看明细。
- **封装校对**：检查符号与焊盘编号一致性、焊盘重叠、钻孔与孔环、槽孔、多层焊盘、异常范围和丝印；两脚贴片阻容感按 IPC-7351 标称密度（B）比对并分级提醒，原厂推荐焊盘优先。画布以扫描 HUD 显示阶段与结果，校正在封装 SVG 加载完成后才执行；缺失封装时直接显示友好提示。
- **3D 校对**：按放置参数变换立创 EDA 库 OBJ 包络，与焊盘范围和名称中的 L/W/H 标注比对；在俯视对齐图上用编号标记错位、比例、90° 方向与尺寸偏差，待模型加载完成后出结果，缺失模型时在界面内提示而不再弹出原生错误框。
- **手册核对**：内嵌 PDF 弹窗左侧查看数据手册，右侧按封装类型切换参数示意图，并列出本地规则提取的候选值、页码与原文；不调用 AI，不猜测无标签尺寸；候选须人工对照原文确认并点击「保存并重新核对」后生效。
- **比对与范围**：确认后比对焊盘数量、间距、宽长、外沿跨距、插件内孔及 3D 本体尺寸 / 中心偏移，超容差提醒、超 2 倍容差异常。未包含 Pin1 语义或原厂 CAD / STEP 比对；校对不能确保完全准确，投产前请再次核对。
- **AI 服务**：设置中的 AI 服务页为预留占位，尚未开发；所有校对功能均不依赖 AI。

### 导出与 3D

- 支持批量下载并导出 Altium Designer `.SchLib` / `.PcbLib`、KiCad 8 / 9 / 10 与 Cadence OrCAD `.olb` / Allegro 封装库，支持合并、追加及工程库导入；追加配置以独立设置弹窗打开。
- **Cadence 兼容**：自动识别本机 SPB / OrCAD 16.6（32 位）及 17.2–24.x（64 位）工具链，版本选择框在已安装时显示「自动（最新：版本）」，未安装时显示「未检测到 Cadence 安装」，兼容说明改为悬停提示；OrCAD 符号库输出原生 `.olb`，本机未安装 OrCAD 时自动降级为 EDIF（`.edf` + `EDI2CAP.CFG`）；Allegro 封装库输出 `.dra` / `.psm` / `.pad` / `.ssm`，需本机安装 Allegro 并具备可用许可证，可按需绑定 STEP 模型。
- 默认将 STEP 模型关联到封装（AD PcbLib 与 KiCad 9/10 内嵌，KiCad 8 使用外置模型，Allegro 封装库按需绑定）；可勾选去除 STEP Logo 以剥离官方模型中的薄片标识几何（仅勾选 STEP，或勾选对应封装库并启用封装关联 3D 模型时可用），缺少模型时仍导出可用的二维封装。
- **符号拆分**：可勾选「符号拆分」并按引脚前缀 / 功能自动分组；「编辑分组…」弹窗左侧提供「所有IO」与各单元，选中单元时右侧仅显示该单元引脚，表头与编号 / 所属单元列居中；双击单元可重命名，双击引脚名称可追加别名（例如 `PD6/SCL/USB_DP/TIM3_CH1`，必须保留原名称，不能删除原名）；可上移 / 下移、合并或删除单元，以及把所选引脚移入当前单元、拆为独立单元或恢复自动分组；未勾选符号拆分时弹窗标题显示「完整符号单元」，左侧仅显示「所有IO」分组，仍可重命名与编辑引脚；保存的分组与引脚别名按器件编号记录，预览和导出均会应用，官方已有多单元符号禁用二次拆分并保持不变。
- 可勾选生成 Excel BOM 清单（`.xlsx`），记录物料编号、型号、品牌、封装、库存、单价、简介、状态与备注；支持仅生成 BOM 或与模型、库文件一起批量导出。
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
  <sub>感谢你支持 LC-Lib Conversion Tools 的开发与维护！ · 支付宝 / 微信<br>前 7 次启动会自动弹出该支持页面，之后不再主动打开，仍可从「关于与支持」手动查看；点击空白收起二维码，关闭或按 Esc 退出设置页。<br>您也可以选择直接赞助和支持原作者，在此再次感谢原作者的付出：<a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## 来源与许可

项目代码采用 [AGPL-3.0-or-later](LICENSE)，上游版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及贡献者所有。符号、封装、模型和商城资料来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/)、[EasyEDA 官方库](https://easyeda.com/) 与立创商城 / LCSC International，软件许可证不替代元件数据自身的版权与使用条件。本项目与上述平台及 EDA 厂商无官方关联，详见 [商标与非官方声明](TRADEMARKS.md) 与 [第三方声明](app/licenses/THIRD-PARTY.md)。问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)。