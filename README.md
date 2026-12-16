<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/assets/branding/lcsc3d-logo-dark.svg">
    <img src="app/assets/branding/lcsc3d-logo.svg" width="360" alt="LCSC3D">
  </picture>
</p>

**简体中文** | [English](README.en.md)

# LCSC3D NaT Yu

**Design By Insight, Not Hindsight**

[![Release](docs/images/release-badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![Windows build](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml/badge.svg)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/actions/workflows/windows.yml)
[![Windows](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6)](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](LICENSE)

**面向硬件开发与 PCB 设计的 Windows 便携元件库工具。** 通过立创商城或 C 编号获取元件，直接预览 3D 模型、符号、封装、商品图片和 PDF 数据手册，并批量导出带 3D 模型的 Altium Designer / KiCad 元件库及 STEP / OBJ / PDF 文件。

下载 `LCSC3D.exe` 即可运行，无需安装 Python 或目标 EDA 软件；默认将 STEP 模型关联到封装（AD PcbLib 与 KiCad 9/10 内嵌，KiCad 8 使用外置模型）。

**[下载 Windows 程序](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.exe)** · [完整源码包](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/releases/latest/download/LCSC3D.zip) · [使用说明](app/README.md) · [问题反馈](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)

> 本项目基于原作者 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 维护，是非官方分支而非原作者的官方发布。原项目版权归原作者及贡献者所有；本分支遵循 [AGPL-3.0-or-later](LICENSE)，保留上游版权与 [第三方声明](app/licenses/THIRD-PARTY.md)，修改部分同样按该许可证提供。

## 品牌标识更新

为让图标在任务栏、桌面快捷方式和程序界面中更直观地传达产品定位，软件将原先仅由首字母 L 构成的立体标识，更新为「芯片立方体」新标识。

- **设计目的**：旧标识主要表达 LCSC 首字母与立体感，难以直接体现元件库、3D 预览和 EDA 导出等核心能力；新标识让用户看到图标的瞬间就能联想到电子元器件与三维模型。
- **视觉构成**：蓝色圆角底座代表立创元件库，白色等距立方体对应 3D 模型预览，两侧六枚引脚象征电子元器件与 EDA 导出。
- **视觉风格**：延续品牌蓝与深色标题字重，采用矢量渐变和分面明暗，在浅色、深色主题及 16–256 px 尺寸下保持清晰，并与重构后的界面风格一致。
- **使用范围**：同步应用于程序与 Windows EXE 图标、窗口标题栏、登录页、设置页「关于与支持」及中英文 README；旧版立体 L 标识不再使用。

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

- **界面与交互**：统一重做的浅色 / 深色卡片 UI；设置整合为「外观与网络、日志与诊断、帮助、关于与支持」四页，修改即生效，首次启动打开「关于与支持」；下载列表与预览分栏可拖动；托盘支持双击或右键菜单恢复；订单关键列居中，详情预览图随窗口自适应。
- **下载列表**：输入 C 编号或从商城导入器件，自动补全型号、品牌、库存与参考单价；支持去重追加、勾选/反选、取消与批量下载。
- **立创商城**：覆盖 **搜索商品、分类筛选、我的收藏、购物车、我的订单** 及 **导入下载列表**；支持分页、跨页勾选、商品编号点击复制与图文预览；中文使用立创商城，English 切换 LCSC International。
- **五类预览**：3D 模型（WebGL）、符号、封装、商品图片与应用内 **PDF 数据手册在线预览**；支持翻页、缩放、适应宽度与保存；商品参数双栏自动对齐。
- **导出与 3D**：支持 Altium Designer `.SchLib` / `.PcbLib` 与 KiCad 8 / 9 / 10 符号库、封装库，支持合并、追加及工程库导入；缺少模型时仍导出可用的二维封装。
- **稳定与诊断**：网络重试、任务取消与旧响应过滤；日志等级调整、诊断打包与清除后继续记录；配置、日志与缓存统一位于 `%LOCALAPPDATA%\LCSC3D\`。

## 赞助与支持

<p align="center">
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu"><img src="docs/images/readme/button-star.svg" height="32" alt="⭐点个Star⭐"></a>
  <a href="https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues"><img src="docs/images/readme/button-feedback.svg" height="32" alt="问题反馈"></a>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor.svg" height="32" alt="帮作者喂点Token~"></a>
</p>

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="支付宝与微信收款二维码">
  <br>
  <sub>感谢你支持 LCSC3D 的开发与维护！ · 支付宝 / 微信<br>您也可以选择直接赞助和支持原作者，在此再次感谢原作者的付出：<a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## 快速开始

下载并运行 `LCSC3D.exe`（Windows 10 / 11 x64）。下载、商城与在线预览需要联网，3D 预览需要支持 WebGL 的显卡驱动。详细操作见 [使用说明](app/README.md)，源码运行、构建与发布流程见 [贡献指南](CONTRIBUTING.md)。

## 来源与许可

项目代码采用 [AGPL-3.0-or-later](LICENSE)，上游版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及贡献者所有。符号、封装和模型来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/) 与 [EasyEDA 官方库](https://easyeda.com/)，软件许可证不替代元件数据自身的版权与使用条件。问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)。