# 变更记录

本文件记录 Agent Immunity 的公开变更。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循[语义化版本](https://semver.org/lang/zh-CN/)。发行步骤与版本来源见 [docs/releasing.md](docs/releasing.md)。

本项目仍处于 0.x 实验阶段：能力声明以代码、测试与威胁模型为准，不以版本号推断稳定性。

## [Unreleased]

- The core user guides now cover setup, authorization, troubleshooting and upstream upgrades in both English and Simplified Chinese. The English guides retain the original section links.

- Gateway-generated MCP refusals and protocol errors now use English in both terminal languages. Clients can read the existing decision codes and outcome fields. Chinese troubleshooting guidance is available through `agent-immunity --lang zh explain CODE`.

- The operator CLI now defaults to English. Prefix a command with `--lang zh` for Chinese help, authorization prompts and diagnostics. The switch preserves decision codes, exit codes, upstream arguments and MCP responses.

- Issues, PRs and reviews are welcome in English or Chinese. Before merge, the author or a maintainer supplies an English PR title and summary. New commit subjects use English. See the [migration inventory](docs/english-first-inventory.md).

尚未开始的公开承诺，列在这里是为了不让"稳定发行"看起来比实际更完整（见
[产品路线图](docs/product-roadmap.md) 的"稳定发行"一行）：

- 版本支持矩阵与弃用政策：目前只有 `requires-python = ">=3.10"` 和 CI 实测区间，没有书面承诺。
- 一次独立的外部安全复核；在此之前，本项目的安全结论只来自维护者自己的测试。
- 可复现构建：同一份源码不同环境构建出的 wheel 字节不保证一致。

## [0.3.0] - 待发布

本节记录 0.3.0 的变更。复核这一版时，请在对应的源码根目录运行 `python -m pip install .`，再按[候选版本检查表](docs/release-checklist.md)验收。

### 新增

- 读取工具可用 [`sensitive_text_roots`](docs/architecture.md#同一读取工具按目录跟踪文本) 限定整块文本跟踪目录。策略对比会提示保护范围缩小，未配置时保持原有行为和证据摘要。
- `agent-immunity upgrade` 可[一次验收两个受信上游](docs/upgrade-checklist_zh.md#一条命令验收两个版本)，对照实际调用清单并核验两侧证据。调用清单拒绝重复 JSON 键和无效标识。体检现在会继续检查声明标准 2020-12 根方言的工具参数。
- [观测断言](docs/upgrade-checklist_zh.md)新增 `exists`，可核对字段是否存在。补充[时区服务升级、回退及错用旧观测的对照](docs/interop.md#同目录的升级与回退对照)。
- [升级验收](docs/upgrade-checklist_zh.md)支持 `probe --record-evidence` 和 `drill --require-evidence`，核对采集时的生效策略与会话可见工具目录。采集输出不能覆盖策略或调用清单。
- [升级演练](docs/upgrade-checklist_zh.md)新增顶层参数枚举变化提示。`agent-immunity-probe --watch-content` 可选用 SHA-256 补充元数据比较，扫描不完整时演练判错。
- 修正升级演练中缺少监控证据、重复调用 ID 和组合断言可能误判通过的问题。发布到 GitHub Release 前再次核对构建时的附注标签对象。
- [升级演练](docs/upgrade-checklist_zh.md)支持 `--candidate-policy`，分别报告旧策略和候选策略的兼容性、授权差异与客户端输入变化。修复布尔字段声明导致的异常，并检查额外参数约束变化。
- [运行时排障](docs/troubleshooting_zh.md)新增 `agent-immunity explain CODE` 和 `agent-immunity-check --tool NAME`，区分启动失败、初始化前断连、策略隐藏和快照缺失。
- `agent-immunity config` 可根据策略、快照和上游命令离线生成客户端启动片段。体检和草稿生成会区分文件不存在、误传目录及读取权限问题，体检文本新增隐藏工具数。
- [只读接入示例](examples/quickstart.py)会通过本机代理读取样本文件，也可离线生成客户端启动配置。发行包检查会在两个全新环境分别运行该示例。

- 官方 Python SDK 核验显式预置凭证的两次独立启动。安装包检查覆盖真实上游握手、环境过滤、首次拒绝和后续公开写入。
- 发行流程在构建前拒绝未定稿的版本说明，并在创建 GitHub Release 前复核正文摘要。
- 代理可用 `--protect-env NAME` 在启动时装载已知保护值，Python 宿主可传 `protected_values`。每次重连需重新提供。
- 新增长会话边界测试 `--stress` 和 Ollama 配对报告核验，保留八场景、两种子、双模式的脱敏结果。
- 增加 26 对决策对照及长会话测量脚本。重复检查可复用本会话的凭证变体，超过缓存预算的部分按需重算。
- 专用凭证工具可通过 `init --sensitive-text TOOL` 或策略字段 `sensitive_text`，逐块跟踪没有字段名的 MCP 文本值。默认关闭，策略对比会提示移除此保护。
- 模拟基准按场景类别分别计数。新增 13 条多步 MCP 流程，独立核对工具调用、文件与本机 HTTP 记录，并验证拒绝后的合法操作。
- 针对两个锁定版本的时区工具，验证生成策略与试点策略的工具可见性、实际转换结果和拒绝行为。
- `agent-immunity init --interactive` 支持逐个选择工具、填写授权边界并确认保存。默认模式继续生成未授权草稿。
- 权限配置错误保留 `POLICY_INVALID`，在能定位时提供工具名、策略字段和修复提示。
- [离线生成策略草稿](docs/init_zh.md)。`agent-immunity init --catalog catalog.json --output draft.json` 提取工具名、简单参数类型与必填项。可重复使用 `--tool` 选择工具。草稿不会自动授权，命令不会覆盖现有文件。
- 部署前策略体检 `agent-immunity-check`（仓库内为 `python -m agent_immunity.doctor`）：离线比较本地策略公开的输入形状与上游 `tools/list` 目录，报告只含工具名、字段名和固定诊断码，**不回显参数取值、命令与路径**。退出码 0/1/2 分别对应通过、输入错误、需要人工审阅。[说明](docs/doctor_zh.md)
- 上游目录采集 `agent-immunity-capture`：随 wheel 一起安装，采集实现移入 `agent_immunity/capture.py`，`interop.capture_catalog` 保留为兼容入口。采集需要官方 MCP SDK（可选 extra `agent-immunity[interop]`，当前锁 `mcp==1.30.0`）；缺少 SDK 时给出安装提示并以退出码 2 结束，而不是抛 `ImportError`。核心运行时依赖仍为空。
- 上游升级漂移演练 `agent-immunity-drill` 与[升级前验收清单](docs/upgrade-checklist_zh.md)：把升级前后的两份目录放在一起比较，能报出体检单独运行时不报的变化（例如上游放松必填字段），支持 `--expect` 断言。
- 业务验收做成可运行的两步：`agent-immunity-probe` 用同一组调用在升级前后各采一份观测，`agent-immunity-drill` 比对两份观测并按断言判定。probe 支持 `--watch DIR` 在会话前后对工作目录拍文件快照，记录新增、修改与删除，用来核对"该被拒的调用确实没有写文件"；网络目标由策略的 origin 约束检查，probe 不抓取流量。
- 可选判定审计 `--audit`：默认关闭，把每次判定追加写入本地 JSONL，只记工具名、诊断码与成功标志，不含参数、返回值或用户目标；`--audit-max-bytes`（默认 8 MiB）与 `--audit-max-records`（默认 100000）限制文件增长，写不进去时按失败关闭处理。[格式与边界](docs/audit.md)
- 凭证检测补两项：对整个对象编码的参数先归一化再做**有界**多层解码，关闭此前整对象编码就漏检的路径；两个参数拼接后仍含凭证的调用判为敏感流（跨字段配对）。
- Codex CLI 与第三方时区服务的版本化试点 `pilot/codex_time`：同一次启动参数生成项目配置与宿主注册，按原生注册入口激活并回读每个上游版本，交付前置体检、三阶段运行与失败回退。[试点说明](docs/codex-time-pilot.md)
- 零依赖演示 `agent-immunity demo`（仓库内为 `python -X utf8 -m agent_immunity.demo`）：在临时沙箱里启动真实代理与真实上游，发出六次固定调用，再用上游记录与沙箱快照说明"被拒绝的调用从未到达上游进程"。
- 可复用的 GitHub Action（`action.yml`，"Agent Immunity Policy Check"）：在别人的仓库里离线核对策略与上游目录，给了 `previous-catalog` 时直接对比两个上游版本（内部调用 `agent-immunity-drill`）。它只做静态检查，不代理任何调用。
- 英文优先的 README（`README_zh.md` 保留中文）、`CONTRIBUTING`、`CODE_OF_CONDUCT` 与 issue/PR 模板。
- 发行流程本身：标签驱动的 `release` 工作流（构建 → PyPI → GitHub Release），发行文件带 GitHub 来源证明，版本一致性与 `CHANGELOG.md` 小节在构建阶段强制核对。[维护者说明](docs/releasing.md)
- 客户端输出按整帧限时：写流交给独立线程，单帧写超时 `--output-timeout`（默认 5 秒）。客户端停止读取会让会话结束并回收上游，而不是把代理挂死；这只保证代理不卡死，不保证客户端已收到写出的帧。
- 审计路径约束：`--audit` 的目标文件不得落在策略声明的工具可写根目录内（含符号链接回溯），避免工具改写自己的判定日志。
- 最小权限 Linux 容器部署参考：`deploy/container/` 下的镜像、构建上下文脚本、策略与验收脚本，另有 CI 工作流实际构建并跑一遍。[部署样例](docs/container-deployment.md)
- 质量门：CI 新增 `mypy` 与 `bandit`（medium 及以上）两道门禁，当前均为 0；`ruff` 与覆盖率先只报告不阻断。工具版本与规则集锁在仓库配置里，避免 runner 的用户级配置让同一份代码在本地与 CI 得出不同结论。
- 发行闸门：`release.yml` 现在要求 `refs/tags/$RELEASE_TAG` 存在、是附注标签对象、且检出的提交正是该标签指向的提交——`workflow_dispatch` 的输入与 `checkout` 的 ref 都接受分支名，只比较标签名与版本号挡不住同名分支被发布到 PyPI。
- 安全报告通道：仓库启用 GitHub Private vulnerability reporting，[SECURITY.md](SECURITY.md) 换成真实通道并给出 best-effort 响应窗口。
- 策略与策略的授权对比：`agent-immunity-check --baseline <旧策略>` 离线比较候选策略与基线策略，报告新增授权、参数或顺序限制放宽、执行白名单扩大及受检字段变化。保留同名工具却撤回读、写、执行或联网声明时也需复核，因为上游仍可能执行这些操作。删除必填参数可能允许原先因缺参而拒绝的调用。移除可选参数或整个工具不会单独触发复核。文件根目录按"目录自身与完整祖先"匹配，避免逐对比较两份根列表；路径和网络范围按两份策略中共同受检的字段比较，包括只声明 `compute` 的工具。命中时退出码 2，需要人工复核。报告的 `comparison.scope` 写明比较范围，`comparison.not_compared` 列出**明确没有比较**的东西（`output_untrusted` 污点标记、工具描述与结果内容、策略之外的上游行为），任一份策略加载失败时 `comparison.status` 为 `not_compared`。[说明](docs/doctor_zh.md)
- GitHub Action 的 `baseline` 输入：在 PR 里比较候选策略与已验收的策略，step summary 多印比较范围与"未比较"清单，findings 表格多出 `capabilities`、`role` 与 `count` 三列。比较诊断全部是 `review` 严重度，因此该模式用单独的 `baseline-fail-on`（默认 `review`）而不是 `fail-on`；`baseline` 与 `previous-catalog` 是两种不同的比较，同一步骤里同时给出会被拒绝。摘要对全部 ASCII 标点做转义，且不把转义结果包进代码跨度（GFM 在代码跨度内不处理反斜杠转义），工具名与字段名无法注入 Markdown 链接、图片或冲出表格行。[说明](docs/github-action.md)
- 策略格式版本判定：策略声明了当前网关无法解释的整数 `version` 时抛 `UnsupportedPolicyVersion`（诊断码 `POLICY_VERSION_UNSUPPORTED`），先判版本再解释该格式的工具与权限——未知格式可能包含新字段，按 v1 解释会给出误导性的诊断。代理在启动上游之前就以退出码 2 结束。

### 变更

- 策略加载只抛 `PolicyError`：`POLICY_INVALID` 的 `message` 会指出具体字段或工具（例如"工具 convert_time 含不支持的字段: typo_field"），但只报字段名，不回显配置取值。
- `pyproject.toml` 的 `[project.scripts]` 新增 `agent-immunity-check`、`agent-immunity-demo`、`agent-immunity-capture`、`agent-immunity-probe`、`agent-immunity-drill` 五个入口；`sdist` 允许 `agent_immunity.egg-info/requires.txt`（声明可选依赖后 setuptools 会写这个文件）。
- `agent-immunity` 改为子命令分发（`demo` / `proxy`），入口实现从 `agent_immunity.mcp_stdio` 移到 `agent_immunity.cli`；**不写子命令时仍按 0.2 的用法处理**（`agent-immunity --policy ... -- 上游命令`），已有客户端配置无需改动，`python -m agent_immunity.mcp_stdio` 也仍然可用。
- CI 测试矩阵从 `3.10/3.12` 扩到 `3.10/3.11/3.12/3.13/3.14` × `ubuntu/windows/macos`，保持核心运行时纯标准库；POSIX 上跑的是 `verify.sh`（此前 CI 只跑 `verify.ps1`，README 教的脚本从未被 CI 执行）。
- 真实 LLM 评测支持 POSIX 宿主原生调用 dsh 后端并核对实际传输方式，评测快照归档到 `results/llm/`；这部分仍是固定模型配置下的一次评测，不是通用成绩。
- README 改为英文优先（`README_zh.md` 保留中文），补充与定位重合项目的公开对照并收窄主定位（[对照说明](docs/competitive-landscape.md)）。
- 文档补充边界与已知限制矩阵，使对外声明与当前凭证表示覆盖范围一致。

### 修复

- 修复离线严格升级验收漏检旧版文件快照截断的问题。离线演练和一键升级在任一侧快照截断时均退出 1，报告指出旧观测或新观测；禁止路径断言仍只检查新版。
- 修复西文管道中部分命令帮助输出的编码错误。升级验收会标明出错的策略选项，代理收到探针设置的请求时限，嵌套超时可给出独立提示。
- 发行包检查核对 Python 版本约束及可选 SDK 依赖，并在西文管道中检查安装后的命令帮助。
- 归一化长度为 4 至 7 个字符的已知凭证增加连续一至两层百分号解码后的原文检查。区分非法字节与真实的 Unicode 替换字符。
- 补充连续原文比对，避免凭证末尾与相邻 Unicode 组合字符合并后漏检，覆盖明文和解码后的长凭证。
- GitHub Action 使用隔离模式加载检查器和解析报告，避免工作目录内的同名模块干扰判定。检查返回 `review` 或 `error` 时先写报告，再按用户选择的阈值决定作业结果。
- 发行前核验标签指向的主线提交与 CI 结果。仅在 PyPI 明确返回版本不存在且远端标签未变时继续上传。

- `agent-immunity demo` 的两个守卫计数器（文件写入、出站连接）在固定场景里恒为 0：没有哪个工具在被放行时会写文件或联网。输出改为连前提一起打印，并把它们标成"泄漏探测"而不是拦截证据；演示中途失败时敌意调用的分母固定为场景声明的 4 条，不再缩成实测到的条数。
- 升级演练能定位顶层 JSON 值和 `structuredContent` 的变化。原有 `ignore` 继续只用于文本，结构化结果的动态路径需在 `ignore_structured` 中单独声明。
- `agent-immunity-drill` 与一键升级验收统一退出码：通过为 0，完成比较且需要复核为 2，断言失败、必需输入缺失或报告写入失败为 1。下游 CI 示例使用发行包提供的命令。
- 凭证解码层可被填充关掉：此前解码上界按整条候选文本计，把参数填充过阈值就能让 Base64 / 十六进制等层整体失效。现在上界按窗口计（单个 65536 字符、窗口重叠 32768 字符，并补试各个起始对齐），填充不再关掉任何一层；唯一按失败关闭的上界是解压输出——单个 zlib 流解压超过窗口时无法确认剩余内容，该调用被拒绝而不是只检查前一部分。
- 上一条修复不完整：独立对抗复核发现解码层可以**不靠填充**关掉，最短载荷只有 40 个字符。四条路径均已修复并由 `GateBypassTests` 锁定——可读性闸门只对解码结果前 4096 字节取样（5 个不可打印字节即可关掉 Base64、十六进制与 zlib 三层），现在可读性只决定是否继续做下一层解码；字符码数组要求整段文本是完整 JSON 数组，现在改为在窗口内定位整数游程；十六进制要求整个窗口纯净，现在改为定位十六进制游程；zlib 多流拼接时后续流落在 `unused_data` 里被整段丢弃，现在按失败关闭处理。Base64 的四个起始对齐改为始终补试。
- 已入队的 `tools/call` 在会话因断线、超时、取消或协议错误终止时，错误里带上 `data.agent_immunity = {"outcome": "unknown", "automatic_retry": false}`，并在消息末尾提示先核对实际状态、勿自动重试；此前代理不带任何标记，agent 可能自动重试已经落地的写操作。转发帧超限或发送队列已满时请求从未入队，不标成结果未知。
- 完整脱敏的占位值被误判为新凭证：`[REDACTED]`、`[MASKED]`、`[FILTERED]`、`[REMOVED]` 及其尖括号形式共八个规范值按保留标记过滤（去首尾空白并做大小写折叠）；裸词、星号、部分掩码、带前后缀或零宽字符的值不获得豁免。[修复边界与复测](docs/redaction-fix.md)
- 升级演练回归在 Python 3.10 上不兼容（`TestCase.enterContext` 是 3.11 才加入的），改用 `tempfile.TemporaryDirectory` 加 `addCleanup` 收尾。
- "没检查完"与"参数不合法"此前共用 `ARGUMENTS_DENIED`：载荷超出可完整验证的范围（解压输出被截断）时调用方无法判断该改参数还是该改可验证范围。现在这类拒绝单独返回 `UNVERIFIED_PAYLOAD`，仍然拒绝且不转发；同一调用里另一段文本已确认含凭证时仍返回 `SENSITIVE_FLOW`（没检查完不能掩盖已确认的凭证），超出策略 `max_bytes` 的调用与嵌套过深等由 `TrackingLimit` 表达的未完成情形仍属 `ARGUMENTS_DENIED`。
- dsh 传输回归在 Windows 与 WSL 上的路径与发现假设不正确，改为按 `wslpath` 的"发行版路径 → 宿主路径"语义映射审计结果目录。

### 边界与已知问题

- **不是操作系统沙箱**：代理、本地策略、上游程序及其配置都必须受信。恶意上游可以自行读文件、联网、执行子进程或读取继承的环境变量，代理无法阻止。[威胁模型](SECURITY.md)
- 凭证检测只覆盖有限表示与有界解码层数，不做语义等价判断；任何"覆盖完整"的说法都不成立。
- `--audit` 是追加写的普通文件，不防篡改、不做完整性证明，也不能替代集中日志；审计持久化与身份角色是已知落后项。
- 尚未提供版本支持矩阵与弃用政策；不做可复现构建保证；来源证明只覆盖 GitHub 构建的发行文件，不覆盖 PyPI 之外的分发副本。
- 向后兼容：[docs/migration_0_2.md](docs/migration_0_2.md) 记录的是 **0.1 → 0.2** 的不兼容重构。0.2 → 0.3.0 没有单独的迁移文档，本条目也不声称存在接口破坏；但项目处于 0.x 阶段，公共 API 与实现细节仍可能变化，升级前请按该文档第 3–5 步自查。

## [0.2.0] - 2026-11-14

一次不兼容的实验性重构（提交区间 `2d4f834..8b73e3d`，从未在 PyPI 发布）。旧集成应按"重新接入"处理，
而不是只替换包版本，迁移要点见 [docs/migration_0_2.md](docs/migration_0_2.md)。

### 新增

- 显式本地 JSON 策略：工具登记、参数顶层类型与必填字段、拒绝额外字段；未登记的工具默认拒绝，工具名里的 `http`、`shell` 等字样不会自动获得权限。
- 真实 MCP stdio 代理，固定支持 MCP `2025-06-18` 工具子集（初始化、`tools/list`、`tools/call`、`ping` 及部分通知）。
- 状态只在工具成功返回后提交（`begin → complete`，异常时 `abort`）；拒绝、工具错误、异常、超时与取消分别处理，无法确认结果时关闭会话。
- 文件工具检查配置的根目录、网络工具检查 HTTP/HTTPS origin、执行工具匹配完整参数白名单。
- 从工具结果中提取有限类型的凭证，分别记录"来源不可信"与"包含敏感数据"两种标记。
- 官方 Inspector 与独立 MCP SDK 的端到端互操作验证，以及真实 LLM 规划评测与独立副作用验收（手动模型 CI 档位）。
- 发布三端真实模型评测结果，并在 CI 中使用已验证的 4B 模型。

### 变更

- 撤除模拟内核事件、合成 PCAP 与假 LLM 基线等演示式产物；对外描述改为以代码、测试与威胁模型为准。
- 只实现固定 stdio 工具子集，不宣称 SSE 或透明兼容。

### 修复

- Windows 非严格路径解析下链接环被放行。
- Ollama 结构化工具参数不正确，以及拒绝之后的任务恢复问题。

### 边界与已知问题

- 代理、策略与上游程序必须受信，本项目不是操作系统沙箱。[威胁模型](SECURITY.md)
- 取消或超时一律按"结果不确定"处理，关闭会话，且不得解释为"未执行"。

## [0.1.0] - 2026-09-22

首个开源发布（提交区间 `0ac0570..f1e4c71`，含双语文档整理），从未在 PyPI 发布。当时通过用户目标推断
授权、并带模拟工具注册表与合成轨迹；这些能力在 0.2 中被撤除，请**不要把 0.1 的行为当作文档所述的当前行为**。

0.1.0 与 0.2.0 从未打过 git 标签，下面两条链接因此指向提交区间，而不是 Release 页面。

[Unreleased]: https://github.com/inco308/agent-immunity/compare/8b73e3d...HEAD
[0.2.0]: https://github.com/inco308/agent-immunity/compare/2d4f834...8b73e3d
[0.1.0]: https://github.com/inco308/agent-immunity/compare/0ac0570...f1e4c71

<!-- 核实 0.3.0 的实际发行产物后，再补充 Release 链接并更新 Unreleased 比较基准。 -->
