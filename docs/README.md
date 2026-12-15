# 文档索引

本仓库文档分为 **原作者原有文档** 与 **本分支新增文档** 两类。原作者原有文档以上游开源仓库 [Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 为基准（当前分支基于 2.5.1 / `f8d4c09`），本分支按当前实现维护更新了其中部分内容；本分支新增或重写的维护文档集中在 [docs/fork/](fork/)。

## 原作者原有文档（保持上游路径）

- **项目入口**：[README.md](../README.md)、[README.en.md](../README.en.md)、[CONTRIBUTING.md](../CONTRIBUTING.md)、[AGENTS.md](../AGENTS.md)、[GLOSSARY.md](../GLOSSARY.md)。这些文件位于仓库根目录，本分支已更新名称、链接、功能说明与协作约定。
- **使用说明**：[app/README.md](../app/README.md)（本分支重写为面向当前版本的简明使用说明，并作为交付包中的 `使用说明.md`）。
- **技术与维护文档**：[代码结构](代码结构.md)（本分支按重构后的模块分层与登录流程更新）、[3D模型放置](3D模型放置.md)、[EDA中间层](EDA中间层.md)、[ADR 0001](adr/0001-versioned-eda-ir.md)、[性能优化](性能优化.md)、[日志排查](日志排查.md)、[日志覆盖审查](日志覆盖审查.md)、[本地更新测试](本地更新测试.md)。
- **版本与验证记录**：[版本历史](版本历史.md)、[验证记录](验证记录.md)（原作者原有内容；本分支新增版本与验证分别见 [fork/版本历史.md](fork/版本历史.md) 和 [fork/验证记录.md](fork/验证记录.md)）。上游原有各版本验证文档归档在 [verification/](verification/)（上游位于 `docs/` 根目录，本分支统一移入子目录并同步链接）。
- **归档与资源**：[history/](history/)、[performance/](performance/)、[images/](images/)；`images/release-badge.svg` 的版本文字由本分支随发布更新。
- **上游发布说明**：[releases/](releases/) 中 `v1.6.1` 至 `v2.5.1` 来自上游（个别名称与链接由本分支按仓库归属更新）。
- 上游的赞助说明 `docs/sponsorship.md` 及对应图片不包含在本分支中。

## 本分支新增文档

- **[docs/README.md](README.md)**：本索引，说明上游原有文档与本分支新增文档的划分。
- **[docs/fork/README.md](fork/README.md)**：本分支新增文档目录说明。
- **[docs/fork/版本历史.md](fork/版本历史.md)**：本分支从 2.5.2 起的版本记录。
- **[docs/fork/验证记录.md](fork/验证记录.md)**：本分支的成品验证记录。
- **[docs/fork/日志覆盖审查.md](fork/日志覆盖审查.md)**：本分支新增的登录、客编选择与构建日志审查。
- **本分支发布说明**：按发布与标签自动化约定保留在 [releases/](releases/) 下，`v2.5.2`、`v2.5.3` 为本分支新增版本（[v2.5.2](releases/v2.5.2.md)、[v2.5.3](releases/v2.5.3.md)）。

说明：本分支对上游原有文档的更新（名称、功能、路径与链接）直接体现在当前文件中；需要对照原作者原文时，可查看上游仓库的对应路径。