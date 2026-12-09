# 立项与分发清单（维护者用）

2026-12-03。本文件只回答一个问题：**接下来按什么顺序动作，才可能让这个仓库积累真实使用与关注。**
它不是产品路线图；能力边界与阶段验收条件仍在[产品路线图](product-roadmap.md)，发行机制在[发行流程](releasing.md)。

## 判断依据

同一赛道里已有按层分化的成熟项目：扫描层（Snyk Agent Scan）、执行体（ToolHive、Docker MCP Gateway）、运行时安全（nono、HOL Guard）、网关平台（ContextForge）。本仓库在"决策与执行合一 + 拒绝可被副作用验收证明"这一点上有位置，但**在审计持久化、身份、并发和跨连接污点上落后**，详见[定位对照](competitive-landscape.md)。

因此下表的目标不是"变得比它们更安全"，而是"让第一次接触的人在两分钟内看见一个别处看不到的结果"。

## 阶段一：能被装上（多数已完成，发行相关的三项要等阶段二做完）

| 动作 | 状态 | 完成判据 |
| --- | --- | --- |
| `pip install agent-immunity` 可用 | **待发行** | 干净虚拟环境安装后 `agent-immunity demo` 通过。现在解析不到任何东西，只能从源码安装 |
| `agent-immunity demo` 零依赖演示 | 已完成 | 六次调用、四次拒绝、上游只收到两次执行，退出码 0 |
| 英文 README + 中文 README_zh | 已完成 | 英文为默认入口，边界描述未削弱 |
| PyPI Trusted Publishing + GitHub Release + 来源证明 | **待发行** | 打 `v0.3.0` 后产物出现在 PyPI 与 Release |
| 贡献入口（CONTRIBUTING、issue 表单、PR 模板） | 已完成 | 新增用例的路径写清楚 |
| GitHub Action（升级前策略漂移检查） | 已完成，ref 待发行 | 三行 YAML 接入后能看到 `pass` / `error`；发行后 `uses:` 用标签 `@v0.3.0`，本项目不移动标签，升级时改 ref。标签产生之前只能用 `@main` |
| 仓库 topics | 已完成 | `mcp`、`llm-security`、`prompt-injection` 等 9 个 |

## 阶段二：一次性人工动作（只能由维护者做）

1. **PyPI Trusted Publisher**：在 PyPI 账户登记 owner `inco308`、repo `agent-immunity`、workflow `release.yml`、environment `pypi`。不设 API token。
2. **GitHub Environment**：新建 `pypi` 环境，建议加 required reviewer，使发布成为一次显式确认。
3. **仓库社交媒体预览图**：上传一张能同时看见"拒绝"与"上游零执行"的图（`agent-immunity demo` 的终端输出截图即可），不要用抽象盾牌图形。
4. **About 描述**：一句说清"是什么 + 为什么拒绝可证明"，不要写 "secure"/"enterprise-grade"。
5. **首个 Release**：用 `CHANGELOG.md` 的 `0.3.0` 段落作为说明；附 wheel、sdist、`SHA256SUMS`。
6. **处理积压的 29 个未合并 PR**：合并成 2–3 个，或关闭并把内容汇总进 `docs/internal/`。公开仓库的 PR 列表是给外人看的入口，停在半年前会直接劝退。

## 阶段三：可被引用的产物（按此顺序，每次一个）

1. **30 秒终端录像**（asciinema 或 gif）：`pip install` → `agent-immunity demo` → `PASS` 行。放在 README 顶部，替换任何文字说明。
2. **升级漂移实证**：拿一个真实第三方 MCP server（`mcp-server-time` 已有两版夹具）做一次"升级前体检发现问题 → 收窄策略 → 再验收"的完整记录，写成一页，而不是散在 `results/`。
3. **可核对的对照表**：用 `agent_immunity/dataset/cases.json` 的固定调用，对 3–5 个公开的同类实现投递同一组用例，只报决策差异，不与本项目成绩合并。这是唯一能同时换来引用和信任的内容，且**夹具与 oracle 已经存在**。
4. **真实模型小样本快照**：已有 `results/llm/`，需要补一页"读法"说明，避免被当成防护效果。

不要把上述任何一项写成"我们更安全"。写成"在这些固定输入上，决策分别是什么，以及我们仍然漏掉什么"。

## 阶段四：分发动作（产物就绪后）

| 渠道 | 形式 | 注意 |
| --- | --- | --- |
| Show HN | 标题说清具体结果，不说"AI security" | 先在评论区自己写清边界，比被追问更好 |
| r/netsec、r/LocalLLaMA、r/mcp | 同一篇实证内容，不重复刷 | 遵守各版自述规则 |
| MCP 社区 Discord | 以"可复现的演示"身份出现 | 不要贴无上下文的仓库链接 |
| awesome 清单 | `punkpeye/awesome-mcp-servers`、`wong2/awesome-mcp-servers`、`ismailkho/awesome-mcp-servers-security` | 逐条核对准入要求后再提 PR |
| GitHub Action | 在相关仓库的 issue 里提议用漂移检查替代手工核对 | 只在确实相关时提 |

Show HN 标题候选（择一，避免形容词堆叠）：

- `Show HN: An MCP proxy that proves a denied tool call left no side effect`
- `Show HN: Offline policy drift check for MCP servers, before you upgrade`
- `Show HN: I wrote a zero-dependency MCP policy proxy and a 5-second demo`

## 阶段五：可观察的判据

不追星标数，追下表中的信号；星标是结果，不是判据。

| 信号 | 时间窗 | 说明 |
| --- | --- | --- |
| PyPI 周下载量 | 发布后 4 周 | 低于 100 说明第一屏仍有问题 |
| 独立提的 issue / PR | 持续 | 说明有人真的跑起来了 |
| `cases.json` 的外部贡献 | 持续 | 最低门槛入口是否有效 |
| 两支外部团队按文档装通 | 8 周 | 产品路线图阶段一的退出条件 |
| 其中一支完成一次升级仍在使用 | 12 周 | 唯一能证伪"下载不等于使用"的指标 |

## 不要做

- 不要再为"再叠一层验证"开新分支：这类改动只会增加维护成本，不会带来使用。
- 不要为了追同类项目的审计链、Ed25519 回执、身份角色而重构；那是另一场仗，且对方同类项目同样没有获得使用。
- 不要在 README 或社交媒体上写"生产级""企业级""全面防护"。
- 不要把评测样本量说大，也不要把零攻击分母藏起来。
