# 商标、非官方声明与第三方数据说明

## 非官方声明

LC-Lib Conversion Tools（本分支亦称 LCSC3D NaT Yu）是 LCSC3D 的非官方第三方修改分支，并非立创商城、嘉立创、嘉立创EDA / JLCEDA、EasyEDA、Altium、KiCad、Cadence、Microsoft、微信、支付宝或任何元器件原厂及其关联公司的官方产品，也未获得上述主体的赞助、授权或背书。

本分支与原作者 [Travelerrrrrr](https://github.com/Travelerrrrrr) 的 [LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 之间的代码许可与版权关系见根目录 [LICENSE](LICENSE)。

## 名称与标识

项目中出现的公司名称、产品名称、软件名称、商标、服务标记与标识均为其各自权利人的财产。仅在说明兼容目标、导出格式、数据来源、运行环境或界面功能时以指示性方式使用，不表示任何关联、合作或认可关系。项目 Logo 为本分支自行制作的标识，不包含上述第三方的官方商标图形；如需使用第三方名称或标识进行宣传，应遵守对应权利人的品牌规范。

## 元件数据、模型与商城资料

- 元件结构、符号、封装、3D 模型、商品图片、商品参数、价格与库存快照以及数据手册来自立创商城、嘉立创EDA / JLCEDA、EasyEDA 与 LCSC International 的公开接口或公开页面，其版权、数据库权利与使用条件归官方平台及原权利人所有，不因本项目代码采用 AGPL-3.0-or-later 而被重新许可。
- 程序在运行时按官方公开接口获取并缓存上述资料；使用者应遵守官方平台的服务条款、接口规范与数据使用条件，不得将导出文件或缓存数据用于超出授权范围的用途。
- 由本工具生成的 Altium Designer / KiCad / Cadence 库、STEP / OBJ、BOM（Excel）与 PDF 文件仅包含结构转换结果；使用目标 EDA 软件、模型、数据手册与生产制造资料时，仍需分别遵守对应软件许可与原厂资料条款。
- 登录凭据、Cookie 与会话文件仅保存在使用者本机的加密存储中，不随仓库或发行包分发；使用者应妥善保管自己的账号。

## 测试样本与文档截图

- `app/tests/fixtures/` 中来自官方公开接口的最小化元件元数据 / SVG 快照仅用于离线回归测试，不是独立的数据分发，也不构成对官方数据的再许可；相关权利仍归原权利人所有。官方转换器参考导出 `official_ad_cases.json.gz` 不随仓库分发，仅在本地按 [测试样本说明](app/tests/fixtures/README.md) 可选读取。
- README 与文档中的界面截图用于演示本软件功能；截图中出现的第三方元件名称、参数、商品图片或数值仅作为测试数据示例，权利归各自权利人所有。
- 若相关权利人认为仓库中的某项示例或引用超出合理范围，请通过 [Issues](https://github.com/Nathann-Yuu/LCSC3D-NaT-Yu/issues) 联系维护者，我们会及时核对并调整或移除。

## 赞助

赞助二维码由本分支维护者提供，用于自愿支持项目维护，与支付宝、微信或任何第三方平台无关，也不代表上述平台或官方元器件库的认可或合作。

## English summary

LC-Lib Conversion Tools / LCSC3D NaT Yu is an unofficial third-party fork of LCSC3D and is not affiliated with, sponsored by, or endorsed by LCSC, JLC, JLCEDA, EasyEDA, Altium, KiCad, Cadence, Microsoft, WeChat, Alipay, or any component manufacturer. All third-party names and marks are used only to identify compatibility targets, data sources, or runtime requirements and remain the property of their respective owners. Component data, symbols, footprints, 3D models, product photos, storefront snapshots and datasheets belong to their respective rights holders and are not relicensed under AGPL-3.0-or-later. Minimal public fixture snapshots are included only for offline regression testing; the official converter reference export is not distributed. Third-party software notices are in [app/licenses/THIRD-PARTY.md](app/licenses/THIRD-PARTY.md).