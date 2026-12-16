<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lcsc3d-logo-dark.svg">
    <img src="app/assets/branding/lcsc3d-logo.svg" width="360" alt="LCSC3D">
  </picture>
</p>

**简体中文** | [English](README.en.md)

# LCSC3D NaT Yu：元件库与 3D 模型导出工具

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

> **原作者与项目来源**
>
> 本项目的原作者是 [@Travelerrrrrr](https://github.com/Travelerrrrrr)，上游仓库为 [Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D)。本仓库 [Nathann-Yuu/LCSC3D-NaT-Yu](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu) 是基于上游代码的私有修改分支，不是原作者的官方发布。本分支以 **LCSC3D NaT Yu** 名称发布，版本号独立递增，以避免与原作者发行版混淆。
>
> 原项目的代码、文档及相关资源版权归原作者及贡献者所有。本分支保留上游的 [AGPL-3.0-or-later](LICENSE) 许可证、版权声明和 [第三方声明](app/licenses/THIRD-PARTY.md)，修改部分同样按 AGPL-3.0-or-later 提供。使用、分发或修改本项目时，请同时遵守许可证中的源码提供和版权声明保留要求；如需官方版本或上游支持，请访问上游仓库。

**面向硬件开发与 PCB 设计的 Windows 便携工具：从立创商城或 C 编号获取元件，预览 3D 模型、符号、封装、商品图片和数据手册，并批量导出带 3D 模型的 Altium Designer / KiCad 元件库及 STEP / OBJ / PDF 文件。**

下载 `LCSC3D.exe` 即可运行，无须安装 Python，也无须安装目标 EDA 软件。默认开启封装关联 3D 模型：AD PcbLib 与 KiCad 9/10 封装内嵌 STEP，KiCad 8 提供外置模型模式。

**[下载 Windows 程序](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.exe)** · [完整源码包](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.zip) · [使用说明](app/README.md) · [问题反馈](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

## 本分支优化升级

本分支在保持原版 LCSC3D 核心能力的基础上，重点优化界面交互、元件信息完整性、预览能力、网络稳定性与资源占用：

- **更顺手的界面布局**：账号登录使用顶部切换的微信扫码、账号密码与手机验证码登录卡片，扫码支持过期刷新，多客编账号在原生界面选择；深色主题采用层次清晰的分层蓝灰背景；设置改为独立分页弹窗，支持主题、配色、按钮文字颜色、字体与字号即时预览；弹窗与下拉菜单统一边框；下载列表与预览区可拖动分栏并双击恢复默认占比；「载入列表 / 清空输入」独立排列，输入框加高，长列表与下载列表使用滚动展示；「开始下载 / 取消」合并为单一切换按钮。
- **更完整的元件信息**：下载列表自动显示并补全型号 / 模型、品牌、库存与美元单价；元件目录缺少库存或单价时从商城公开信息补全，遇到瞬时 TLS / 网络错误自动重试；查询失败会明确提示，不静默覆盖已有信息。
- **更强的预览与数据手册能力**：新增应用内 QtPdf 数据手册预览，支持翻页、适应宽度、以光标或视图中心为锚点的缩放、系统打开与保存到导出目录；PDF 查找和下载遇到网络瞬断或文件不完整会自动重试；3D 模型、符号、封装、商品图片和数据手册均可直接切换预览。
- **更稳定的下载与导出**：商城、PDF 与模型请求支持取消和旧响应过滤；AD / KiCad 符号库与封装库支持合并、追加、工程库导入和修改前自动备份；缺少 3D 模型时仍导出可用二维封装；诊断日志可隔离打包且不收集登录凭据。
- **性能与资源管理**：本地 WebGL 渲染 3D 模型、直接渲染官方 SVG；数据手册和模型使用应用数据目录中的有界缓存，减少重复下载；后台查询与预览异步执行，不阻塞界面操作。

## 主要功能

### 元件获取与下载列表

- 输入 C 编号（换行、空格或逗号分隔）后载入列表，也可从搜索、收藏、购物车和订单勾选导入；再次载入会去重追加，保留已有器件、勾选状态和下载结果。
- 自动查询型号 / 模型、品牌、库存与美元单价；下载列表可勾选、全选、反选、删除和预览。
- 导出控制区提供单一「开始下载 / 取消」切换按钮，显示逐器件进度与结果；左右分栏可拖动调整宽度，双击中间分隔线恢复默认比例。
- 支持 STEP、OBJ、PDF 数据手册，以及 AD / KiCad 的符号库和封装库格式组合。

### 立创商城

商城页面覆盖 **搜索商品、分类与筛选、我的收藏、购物车、我的订单**，以及将器件 **导入下载列表**：

- **搜索商品**：按 C 编号、型号或关键词搜索；浏览官方分类，按品牌、封装、器件参数、价格、库存等条件筛选；底部操作栏与收藏页、购物车一致，并可在每页下拉框选择 10 / 20 / 50 个结果；搜索表格与收藏、购物车统一，只读显示单价、库存与状态，不提供数量输入框或递增量，加购使用商品默认起订量；支持分页与跨页选择；支持直接点击行或使用 Ctrl / Shift 多选，首列勾选框仅作状态提示；单价、库存与状态等数值列居中显示；右侧商品详情采用左图右信息布局，展示描述、品牌名称、商品编号、商品封装、商品类别与可用资源，商品参数以左右双栏「属性 / 参数值」表格展示并自动换行；商品简介悬停预览采用圆角卡片样式，宽度按内容自适应收缩、最大 520 像素，长简介自动换行并随内容增高；四个商城子页面表格仅在图片列悬停预览商品大图、在商品简介列悬停显示简介卡片，其余列不显示悬浮提示，点击商品编号列可复制编号；各子页面表头高度统一。
- **我的收藏**：支持微信扫码、账号密码或手机验证码登录，多客编账号在原生页面选择后获取账号收藏，搜索已收藏器件，添加或取消收藏，并加入下载列表或购物车；采用与购物车统一的全宽表格设计，不显示右侧预览面板，展示图片、商品编号（内容居中）、商品简介、单价、库存与状态，库存列只读显示库存数量，不提供数量输入框与递增量；鼠标悬停缩略图可查看商品大图；支持直接点击行或 Ctrl / Shift 多选；底部操作栏与购物车统一，左侧为全选与已选统计，右侧主操作固定为「加入下载列表」。
- **购物车**：支持切换立创商城的多个购物车并按分组筛选商品，购物车与分组选择框单行紧凑排列；查看商品图片、商品编号（内容居中）、商品简介、单价、库存与状态，库存列只读显示库存数量，不提供数量输入框、小计与递增量，数值列居中显示；可移除商品或加入下载列表，也可用系统浏览器打开商城购物车继续结算；不提供新建购物车、重命名、分组管理等商城管理操作；支持直接点击行或 Ctrl / Shift 多选，鼠标悬停缩略图可查看商品大图；底部操作栏与收藏页统一。
- **我的订单**：按关键词和状态查询订单，在原表格区域查看器件、物品、图片、数量、单价与金额；设备明细支持图片悬停预览、商品简介卡片和点击商品编号复制，返回订单列表按钮位于标题栏右侧；勾选器件即可加入下载列表，支持 Ctrl / Shift 多选，返回时保留筛选、页码与位置。
- 中文模式使用立创商城国内账号与人民币资料；English 模式使用 LCSC International 搜索、英文资料与美元价格，国际站账号在 LCSC.com 管理。

### 消息与窗口

- **消息**：集中查看软件弹出的通知，按类型筛选、按标题或内容搜索、复制单条消息或清空记录；左侧消息列表与右侧消息详情分栏显示，保留最近 500 条。弹出通知以渐变边框彩带显示剩余停留时间，彩带随时间缩短；普通通知约 4 秒自动关闭，警告约 5 秒，带操作的通知约 6 秒。
- **账号与退出**：账号按钮弹出紧凑账号卡片，显示账号、登录会话状态与操作入口，点击弹层外空白处或切换窗口时自动关闭；登录凭证仅经系统加密保存在 `%LOCALAPPDATA%\LCSC3D\`，不保存密码与验证码。关闭主窗口前先确认当前下载、预览或商城后台任务状态，可选择取消、最小化到系统托盘继续运行或停止任务并退出；可勾选「记住我的选择，下次不再询问」记忆托盘驻留或退出程序，并可在设置中改回每次询问；有进行中任务时仍会提示确认。

### 预览与数据手册

- **五类预览**：3D 模型、符号、封装、商品图片和数据手册可在右侧直接切换，无须先下载；切换时预览画布尺寸与位置保持稳定，不发生明显位移。
- **3D 模型**：本地 WebGL 渲染官方模型，支持拖动旋转、滚轮缩放和右键平移。
- **符号与封装**：直接显示官方 SVG，支持缩放、拖动和平移；AD 模式可切换嘉立创 / AD 符号风格，多单元符号可选择单元，KiCad 目标固定 KiCad 风格。
- **商品图片**：支持多张原图切换、缩放和拖动，双击缩略图可打开原图。
- **数据手册**：应用内使用 QtPdf 预览，支持翻页、缩放、适应宽度、系统打开及保存到导出目录；Ctrl+滚轮或缩放按钮以光标 / 视图中心为锚点缩放。

### 导出与 3D 模型

| 目标 | 导出格式 | 模型保存 |
| --- | --- | --- |
| Altium Designer | 原生 `.SchLib` / `.PcbLib` | 默认将 STEP 内嵌到 `.PcbLib` |
| KiCad 9 / 10 | `.kicad_sym` / `.pretty` 内 `.kicad_mod` | 默认将 STEP 内嵌到封装 |
| KiCad 8 | `.kicad_sym` / `.pretty` 内 `.kicad_mod` | 使用 `.pretty/LCSC3D.3dshapes/` 外部模型 |

- 符号和封装可独立导出或合并，支持多单元、字符串引脚编号、常见贴片 / 通孔封装、焊盘、钻孔、槽孔、铜区和过孔。
- 合并与追加：保留或替换同名库，按需保留单器件副本；可追加已有库，配置工程配套目录与库名，并将指定库导入 `.PrjPcb` / `.kicad_pro` 工程库表。
- 缺少 3D 模型时仍可导出二维封装；转换中的近似与失败原因显示在结果和日志中。AD 暂不生成 IntLib。

### 设置、日志与更新

- **设置** 为独立弹窗，按外观、网络、日志与诊断、关于与支持、备份分页，保存后立即生效。
- **外观**：简体中文 / English、跟随系统 / 浅色 / 深色、预设或自定义配色、按钮文字颜色、系统或已安装字体、10–24px 字号（默认 12px）。
- **网络与日志**：商城和更新可分别使用系统代理或直连；支持日志等级、打开日志目录、打包诊断日志与清除日志，诊断包不收集登录凭据，清除后继续记录和捕获崩溃。
- **备份与更新**：修改已有 AD / KiCad 库前自动备份，可在设置中恢复或清理；启动后台检查更新，也可手动检查，下载并校验 SHA-256 后重启更新。
- 配置、会话、日志、缓存、备份和更新文件统一位于 `%LOCALAPPDATA%\LCSC3D\`，用户选择的导出目录单独设置。

## 使用范围

- Windows 10 / 11 x64；下载、商城和在线预览需要联网，3D 预览需要支持 WebGL 的显卡驱动。
- 预览和导出用于辅助选型与设计，生产使用前仍需按数据手册核对引脚、电气类型、尺寸与封装。

## 源码运行与构建

开发环境为 Windows x64、Python 3.12+。

```powershell
git clone https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu.git
cd LCSC3D-NaT-Yu
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app/requirements-test.txt
.\.venv\Scripts\python.exe app/main.py
```

开发时运行 `app/build.ps1` 对改动范围执行定向回归并构建便携程序；发布前运行 `app/build-release.ps1` 执行全量回归并构建。开发与发布流程见 [贡献指南](CONTRIBUTING.md)。

## 许可证、数据来源与反馈

项目代码采用 [AGPL-3.0-or-later](LICENSE)，原项目版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及上游贡献者所有；本分支的修改同样遵循该许可证。依赖声明见 [第三方声明](app/licenses/THIRD-PARTY.md)。符号、封装和模型来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/) 与 [EasyEDA 官方库](https://easyeda.com/)；软件许可证不替代元件数据自身的版权与使用条件。

问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)，建议附上 C 编号、LCSC3D 版本、AD / KiCad 版本、所选格式、错误提示与截图；如需日志，可在 **设置 → 日志与诊断** 打包诊断文件。

## 鸣谢

首先感谢原作者 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 创建并开源 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D)，以及上游所有贡献者的工作。也感谢 [uPesy/easyeda2kicad.py](https://github.com/uPesy/easyeda2kicad.py) 为 EasyEDA / LCSC 元件到 KiCad 的转换提供思路和参考。