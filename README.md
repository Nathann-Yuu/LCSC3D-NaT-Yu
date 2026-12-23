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

**面向硬件开发与 PCB 设计的 Windows 便携元件库工具。** 通过立创商城或 C 编号获取元件，预览符号、封装、3D 模型、商品图片与 PDF 数据手册，并批量导出 Altium Designer / KiCad / Cadence 元件库、STEP / OBJ / PDF 及 Excel BOM。

内置封装几何与 IPC-7351 检查、3D 模型校对和内嵌 PDF 手册核对；设置中的 AI 服务页为预留占位，尚未开发。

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

<p align="center">
  <img src="docs/images/readme/symbol-split.png" width="49%" alt="符号拆分弹窗：所有IO、单元筛选与引脚别名">
  <img src="docs/images/readme/complete-symbol-unit.png" width="49%" alt="未勾选符号拆分时的完整符号单元弹窗">
</p>

<p align="center"><sub>符号拆分与完整符号单元：按单元筛选、重命名引脚并追加别名，保留原名称。</sub></p>

<p align="center">
  <img src="docs/images/readme/dark-workspace.png" width="49%" alt="深色主题工作台与保持原色白底的 AD 风格符号预览">
  <img src="docs/images/readme/cadence-export.png" width="49%" alt="Cadence 导出选项与未检测到 Cadence 安装提示">
</p>

<p align="center"><sub>深色主题下符号预览保留原始风格配色；Cadence 版本自动识别，未安装时提示降级方案。</sub></p>

## 主要功能

- **元件获取与下载**：输入 C 编号或从商城导入器件，自动补全型号、品牌、库存与参考单价，支持勾选、反选、预览、取消与批量下载；下载列表、勾选状态与结果自动保存，重启后恢复；默认导出到便携 EXE 同级的 `LC-Lib CT Downloads`，其中元件库、PDF 与 BOM 分别整理在 `Library`、`PDF`、`BOM` 子目录。
- **立创商城**：覆盖 **搜索商品、分类筛选、我的收藏、购物车、我的订单** 及 **器件导入下载列表**；支持原生登录、分页与跨页勾选、商品图文预览，以及中文人民币 / English 国际站切换。
- **预览与符号拆分**：预览符号、封装、3D 模型、商品图片与内嵌 PDF 数据手册；符号与封装画布提供自适应网格及显隐开关，默认打开符号预览；支持合并视图引脚 / 焊盘联动追踪；符号可按引脚前缀或功能拆分为多单元并追加引脚别名，「所有IO」置顶且不可删除或合并。
- **校对与手册核对**：提供封装几何与 IPC-7351 检查、3D 模型尺寸 / 位置校对，以及内嵌 PDF 手册核对；候选尺寸须人工对照原文确认后保存基准。
- **元件库导出**：支持 Altium Designer、KiCad 8 / 9 / 10、Cadence OrCAD `.olb` 与 Allegro 封装库，支持合并、追加、工程库导入和去除 STEP Logo，并可生成 Excel BOM；BOM 自动补齐简介，采用黑字白底表头与垂直居中内容。
- **界面与设置**：提供浅色 / 深色主题、独立设置中心、下载列表与预览分栏，以及系统托盘与日志诊断；下载进度完成后淡出至空闲状态，新任务开始时重新显示。

## 快速开始

下载并运行 `LC-Lib.Conversion.Tools.exe`，或解压 `LC-Lib.Conversion.Tools-directory.zip` 后运行目录中的程序（Windows 10 / 11 x64）。

单文件 EXE 支持自更新；下载、商城与在线预览需要联网，3D 与符号 / 封装预览需要系统 Microsoft Edge WebView2 运行时。详细操作见 [使用说明](app/README.md)，源码运行、构建与发布流程见 [贡献指南](CONTRIBUTING.md)。

## 赞助与支持

<p align="center">
  <img src="app/assets/branding/sponsor-qr.png" width="360" alt="支付宝与微信收款二维码">
  <br><br>
  <a href="app/assets/branding/sponsor-qr.png"><img src="docs/images/readme/button-sponsor.svg" height="32" alt="帮作者喂点Token~"></a>
  <br><br>
  <sub>感谢你支持 LC-Lib Conversion Tools 的开发与维护！ · 支付宝 / 微信<br>您也可以选择直接赞助和支持原作者，在此再次感谢原作者的付出：<a href="https://github.com/Travelerrrrrr/LCSC3D">github.com/Travelerrrrrr/LCSC3D</a></sub>
</p>

## 来源与许可

项目代码采用 [AGPL-3.0-or-later](LICENSE)，上游版权归 [@Travelerrrrrr](https://github.com/Travelerrrrrr) 及贡献者所有。符号、封装、模型和商城资料来自 [嘉立创EDA / JLCEDA 官方库](https://lceda.cn/)、[EasyEDA 官方库](https://easyeda.com/) 与立创商城 / LCSC International，软件许可证不替代元件数据自身的版权与使用条件。本项目与上述平台及 EDA 厂商无官方关联，详见 [商标与非官方声明](TRADEMARKS.md) 与 [第三方声明](app/licenses/THIRD-PARTY.md)。问题反馈请前往 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues)。