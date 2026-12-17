<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lc-lib-logo-dark.svg">
    <img src="app/assets/branding/lc-lib-logo.svg" width="360" alt="LC-Lib Conversion Tools">
  </picture>
</p>

**简体中文** | [English](README.en.md)

# LC-Lib Conversion Tools

**Design By Insight, Not Hindsight**

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**面向硬件开发与 PCB 设计的 Windows 便携元件库工具。** 通过立创商城或 C 编号获取元件，直接预览 3D 模型、符号、封装、商品图片和 PDF 数据手册，并批量导出带 3D 模型的 Altium Designer / KiCad 元件库及 STEP / OBJ / PDF 文件。内置封装几何检查、阻容感 IPC-7351 标称比对、基于立创 EDA 库模型的 3D 模型尺寸/位置一致性校对，以及基于数据手册人工确认基准的封装与 3D 尺寸核对；设置中的 AI 服务页目前为预留占位并标明尚未开发。

下载单文件 `LC-Lib.Conversion.Tools.exe` 即可运行，或下载 `LC-Lib.Conversion.Tools-directory.zip` 解压一次后直接运行免解压目录版；均无需安装 Python 或目标 EDA 软件。默认将 STEP 模型关联到封装（AD PcbLib 与 KiCad 9/10 内嵌，KiCad 8 使用外置模型）。

**[下载 Windows 程序](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.exe)** · [免解压目录版](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools-directory.zip) · [完整源码包](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LC-Lib.Conversion.Tools.zip) · [使用说明](app/README.md) · [问题反馈](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

> 本项目基于原作者 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 维护，是非官方分支而非原作者的官方发布。原项目版权归原作者及贡献者所有；本分支遵循 [AGPL-3.0-or-later](LICENSE)，保留上游版权与 [第三方声明](app/licenses/THIRD-PARTY.md)，修改部分同样按该许可证提供。

## 品牌标识

软件名称为 **LC-Lib Conversion Tools**，使用「芯片立方体」标识。

- **设计目的**：区分本分支与原作者发布的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D)，明确本项目由独立分支维护，避免被误认为原作者的官方版本或获得原作者背书。
- **视觉特征**：蓝色圆角底板上为白色等距立方体，两侧各三枚引脚；立方体代表三维模型，引脚代表电子元器件。采用矢量路径与分面明暗，在浅色、深色主题及 16–256 px 尺寸下保持清晰。
- **使用范围**：应用于程序与 Windows EXE 图标、窗口标题栏、登录页、设置页「关于与支持」及中英文 README。

## 界面预览

> 截图中的账号与本地路径已打码处理。

<table>
  <tr>
    <td width="50%"><img src="docs/images/readme/workspace-3d.png" alt="3D 模型预览与下载列表"><br><b>工作台与 3D 模型预览</b>：批量载入器件，左侧管理下载列表，右侧直接预览官方 3D 模型。</td>
    <td width="50%"><img src="docs/images/readme/datasheet-pdf.png" alt="应用内 PDF 数据手册预览"><br><b>PDF 数据手册在线预览</b>：应用内翻页、缩放与适应宽度，随时核对手册参数。</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/readme/store-favorites.png" alt="立创商城收藏与图文简介预览"><br><b>商城 UI 优化</b>：收藏、购物车与搜索结果统一为清晰表格，悬停查看图文简介。</td>
    <td width="50%"><img src="docs/images/readme/store-cart.png" alt="购物车列表与商品简介预览"><br><b>购物车与图文预览</b>：一屏浏览图片、编号、简介、参考单价、库存与状态，勾选导入下载列表。</td>
  </tr>
</table>

## 核心特性

- **界面与交互**：统一重做的浅色 / 深色卡片 UI；设置整合为「外观与网络、AI 服务、日志与诊断、帮助、关于与支持」五页，修改即生效，首次启动打开「关于与支持」；下载列表与预览分栏可拖动；托盘支持双击或右键菜单恢复；订单关键列与下载列表表头/内容居中，详情预览图随窗口自适应。
- **下载列表**：输入 C 编号或从商城导入器件，自动补全型号、品牌、库存与参考单价；支持去重追加、勾选/反选、取消与批量下载；列表表头与内容统一居中显示。
- **立创商城**：覆盖 **搜索商品、分类筛选、我的收藏、购物车、我的订单** 及 **导入下载列表**；支持分页、跨页勾选、商品编号点击复制与图文预览；中文使用立创商城，English 切换 LCSC International。
- **五类预览**：3D 模型（WebGL）、符号、封装、商品图片与应用内 **PDF 数据手册在线预览**；3D 与符号/封装由系统 Microsoft Edge WebView2 运行时渲染，PDF 使用内置 QtPdf，支持翻页、缩放、适应宽度与保存；商品图片支持上一张 / 下一张、滚轮缩放与 Ctrl+滚轮切换；商品参数双栏自动对齐；数据手册优先通过官方 EDA 元件编号直连商城详情页解析，不受商城搜索接口重新鉴权影响。
- **导出与 3D**：支持 Altium Designer `.SchLib` / `.PcbLib` 与 KiCad 8 / 9 / 10 符号库、封装库，支持合并、追加及工程库导入；缺少模型时仍导出可用的二维封装。
- **封装与 3D 模型检查、手册核对**：在封装预览与导出时自动检查符号引脚与焊盘编号一致性、焊盘重叠、钻孔与孔环、槽孔、多层焊盘、异常范围和丝印提示，并在封装画布以扫描 HUD 呈现真实检查阶段与结果；两脚贴片阻容感按 IPC-7351 标称密度（B）参考焊盘比对间距、长宽并分级提醒（原厂数据手册推荐焊盘优先于 IPC 参考值）。3D 模型预览采用统一的画布扫描 HUD 与结果卡片：将立创 EDA 库关联的 OBJ 模型包络按放置参数变换后，与封装焊盘范围、封装/型号名称中的 L/W/H 标注比对，用俯视对齐图与编号标记显示错位、比例异常、90° 方向差异和尺寸偏差等存疑点；自动校对通过时结果自动收起，存疑/异常或手动点击状态胶囊重新校对时保留过程与结果，可在画布上点击「关闭校对」收起。预览标题栏以统一的「封装校对」「3D 校对」「手册核对」状态胶囊呈现各维度结果（未核对 / 核对中 / 通过 / 已确认 / 存疑 / 异常），点击封装/3D 胶囊重新执行校对，点击「手册核对」胶囊打开内嵌 PDF 的核对弹窗：左侧直接显示数据手册 PDF（可翻页与缩放），右侧列出由本地规则从 PDF 文本提取的候选尺寸及页码与原文片段（不调用 AI），点击候选可跳转到对应页，人工对照原文确认后保存。确认后封装比对焊盘编号数、引脚间距、焊盘宽长与外沿跨距，3D 模型比对本体 L/W/H（允许 90° L/W 互换）与模型中心偏移，超出容差提醒、超出 2 倍容差异常；检测到多个封装版本的数据手册不自动填充，需按当前封装手动填写。**数据范围**：未完成手册核对时仅校验立创 EDA 库 OBJ 与封装及名称标注；即使完成手册核对，当前也不包含 Pin1 极性/引脚语义核对或原厂 CAD/STEP 模型比对，不能确保与数据手册或实物完全一致；结果横幅底部常驻免责声明「校准不能确保一定准确，投产使用前请务必再次核对」。**设置 → AI 服务** 页当前仅为预留占位并明确标注 AI 功能尚未开发；封装检查、IPC 比对、手册核对与 3D 模型校对均不依赖 AI。
- **轻量分发与原生核心**：3D 与符号/封装预览使用系统 WebView2 运行时，不再随包携带 Chromium，单文件 EXE 约 36 MB；同时提供免解压目录版（解压一次即可直接运行，无需每次启动解压）；封装几何与 IPC 检查、IR 结构校验及 EasyEDA 自定义焊盘轮廓识别由随包提供的原生 CLI 核心经 JSON 协议执行，不可用时自动回退到内置实现；Python 界面只负责交互与胶水。
- **稳定与诊断**：网络重试、任务取消与旧响应过滤；日志等级调整、诊断打包与清除后继续记录；配置、日志与缓存统一位于 `%LOCALAPPDATA%\LCSC3D\`。

## 快速开始

下载并运行 `LC-Lib.Conversion.Tools.exe`，或解压 `LC-Lib.Conversion.Tools-directory.zip` 后运行目录中的 `LC-Lib.Conversion.Tools.exe`（Windows 10 / 11 x64）。单文件 EXE 自更新会下载并替换自身；目录版在检查到新版后引导从发布页下载新的目录压缩包覆盖解压。下载、商城与在线预览需要联网；3D 与符号/封装预览需要系统 Microsoft Edge WebView2 运行时（Windows 11 自带，Windows 10 通常随 Edge 安装），3D 预览需要支持 WebGL 的显卡驱动。详细操作见 [使用说明](app/README.md)，源码运行、构建与发布流程见 [贡献指南](CONTRIBUTING.md)。

## 赞助与支持

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="支付宝与微信收款二维码">
  <br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor.svg" height="32" alt="帮作者喂点Token~"></a>
  <br>
  <sub>感谢你支持 LC-Lib Conversion Tools 的开发与维护！ · 支付宝 / 微信<br>您也可以选择直接赞助和支持原作者，在此再次感谢原作者的付出：<a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## 来源与许可

项目代码采用 [AGPL-3.0-or-later](LICENSE)，上游版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及贡献者所有。符号、封装和模型来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/) 与 [EasyEDA 官方库](https://easyeda.com/)，软件许可证不替代元件数据自身的版权与使用条件。问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)。
