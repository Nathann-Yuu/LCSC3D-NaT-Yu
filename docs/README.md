# 文档索引

本仓库文档分为 **保留下来的上游技术与维护文档** 与 **本分支维护文档** 两类。仓库基于上游 [Travelerrrrrr/LCSC3D](https://github.com/Travelerrrrrr/LCSC3D) 2.5.1 / `f8d4c09` 开发；本分支从 2.5.2 起独立记录版本与验证，新增或重写的维护文档集中在 [docs/fork/](fork/)。

## 技术与维护文档

- **项目入口**：[README.md](../README.md)、[README.en.md](../README.en.md)、[CONTRIBUTING.md](../CONTRIBUTING.md)、[AGENTS.md](../AGENTS.md)、[GLOSSARY.md](../GLOSSARY.md)。这些文件位于仓库根目录，本分支已更新名称、链接、功能说明与协作约定。
- **使用说明**：[app/README.md](../app/README.md)（本分支重写为面向当前版本的简明使用说明，并作为交付包中的 `使用说明.md`）。
- **架构与实现**：[代码结构](代码结构.md)、[3D模型放置](3D模型放置.md)、[EDA中间层](EDA中间层.md)、[ADR 0001](adr/0001-versioned-eda-ir.md)、[性能优化](性能优化.md)。
- **日志与发布维护**：[日志排查](日志排查.md)、[本地更新测试](本地更新测试.md)、[本分支日志覆盖审查](fork/日志覆盖审查.md)。
- **测量与资源**：[performance/](performance/)、[images/readme/](images/readme/)；README 发布徽标使用 shields.io 动态读取最新 Release，版本一致性由测试核对。

## 本分支维护文档

- **[docs/fork/README.md](fork/README.md)**：本分支文档目录说明。
- **[docs/fork/版本历史.md](fork/版本历史.md)**：本分支从 2.5.2 起的版本记录。
- **[docs/fork/验证记录.md](fork/验证记录.md)**：本分支的成品验证记录。
- **[docs/fork/日志覆盖审查.md](fork/日志覆盖审查.md)**：本分支的日志覆盖审查与脱敏边界。
- **[docs/fork/路线图.md](fork/路线图.md)**：体积构成、瘦身与原生核心进展、AI 能力范围与暂缓事项、远期重构计划。
- **[docs/fork/原生核心协议.md](fork/原生核心协议.md)**：`lcsc3d-core.exe` 的 JSON 行协议、方法、打包与回退约定。
- **发布说明**：[releases/](releases/) 保留 `v2.5.2` 及之后的版本说明，按发布与标签自动化约定与正式版本同步维护。

## 已清理的上游历史资料

上游 `2.5.1` 及之前的发行说明（`v1.6.1` 至 `v2.5.1`）、版本历史与验证记录、`history/` 归档以及对应旧截图已从当前分支清理，减少过期资料对当前版本的干扰；需要查阅时可通过上游仓库或 Git 历史获取。上游版权、许可证与第三方声明不受影响，仍保留在 [LICENSE](../LICENSE)、[app/licenses/THIRD-PARTY.md](../app/licenses/THIRD-PARTY.md)、[TRADEMARKS.md](../TRADEMARKS.md) 与 README 说明中。