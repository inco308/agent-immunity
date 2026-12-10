# MCP 工具代理与升级验收的源码对照

2026-12-10 复核。本项目基线为 `18c36fa`。结论适用于下列固定提交中读到的路径。外部项目只做静态阅读，未安装或执行，未做同一工作负载的性能和拦截率比较。后面的论文和行业链接保留自早期调研。

**运行时拦截、会话标记、契约比较、候选策略回放、文件副作用观察都有公开实现。** 本项目值得验证的是一组维护工作能否更容易完成。具体而言，上游升级后，团队能否用一份报告定位旧策略失配、复核候选授权、发现老客户端受影响的地方，并把观测证据与上线决定对应起来。样本内未确认完全相同的一体化流程，不能据此宣称首创。

## 源码与测试

下表链接固定到本次阅读的提交。点开即可复核分支条件或测试断言。

| 项目 | 实现与测试 | 对本项目的含义 |
| --- | --- | --- |
| Bawbel Gate | [代理](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/src/bawbel_gate/mux/proxy.py#L316-L383)仅在决定执行时转发，返回后写入来源标签。[集成测试](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/tests/test_mux_proxy.py#L50-L109)覆盖隐藏、拒绝与转发。[漂移处理](https://github.com/bawbel/gate/blob/2798102a7ca3ae679449b9e1655010db5f7bc018/src/bawbel_gate/mux/proxy.py#L216-L236)发现工具摘要变化后暂停服务 | 最直接的反例。代理内决策与转发、会话标记和工具变更检查能同时存在。来源标签与本项目的有限凭证值比对粒度不同 |
| mcpwall | [单条消息处理](https://github.com/behrensd/mcpwall/blob/0a17287ead9cb53d4b6fd8331be001a23835aba0/src/proxy.ts#L247-L269)拒绝后直接返回，放行才写入子进程。[测试](https://github.com/behrensd/mcpwall/blob/0a17287ead9cb53d4b6fd8331be001a23835aba0/src/__tests__/integration.test.ts#L287-L383)覆盖同一会话内允许和拒绝 | 调用前拦截已很常见。与本项目一样，这个分支只证明该请求未被转发 |
| SecAI-Hub mcp-firewall | [策略判定](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/policy.go#L451-L543)、[标签恢复](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/recovery.go#L55-L106)、[流程测试](https://github.com/SecAI-Hub/mcp-firewall/blob/e2c8af362b59268ee0e147f43cfe66db06b02c50/main_test.go#L891-L935) | 该测试核对决定，落地执行依赖集成方。可借鉴其跨重连恢复。本项目只在当前会话记忆已观察值，重启时可重新提供已知值 |
| Pipelock | [候选配置重放](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/cli/policy/replay.go#L94-L134)、[工具参数重判](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/capture/replay.go#L396-L425)、[回归测试](https://github.com/pipelab-org/pipelock/blob/d67e26b1f31fdd04c1426aac0d012dfcf1c79be3/internal/cli/policy/replay_integration_test.go#L122-L190) | 能对历史输入重新计算决定，部分条件只保留证据。重判没有实际执行工具。本项目的候选演练比较声明和提供的观测，不自动重判历史输入 |
| mcpdiff | [枚举约束比较](https://github.com/samlader/mcpdiff/blob/564a17af45d6a8739b9e002ae11f819a2cefda40/src/diff/schema.ts#L109-L186)和[回归测试](https://github.com/samlader/mcpdiff/blob/564a17af45d6a8739b9e002ae11f819a2cefda40/test/diff.test.ts#L10-L24) | 对输入枚举收窄给出具体变化，超出本项目当前漂移报告的粒度 |
| MCP Contracts | [子模式差异](https://github.com/mcp-contracts/mcp-contracts/blob/956855293f460b1bc7d4484fe9ede5854ee9d449/packages/core/src/diff-schema.ts#L569-L670)、[必填变化测试](https://github.com/mcp-contracts/mcp-contracts/blob/956855293f460b1bc7d4484fe9ede5854ee9d449/packages/core/src/diff-schema.test.ts#L33-L75) | 数组元素、嵌套声明和必填差异已有实现，扩展前先评估能否直接利用现有报告 |
| mcp-eval-gate | [A/B 对照](https://github.com/Umer-2612/mcp-eval-gate/blob/6597c127eda0fd4d045c99475df20bad90318faf/src/mcp_eval_gate/compare.py#L19-L45)在 A 上录制，再用可执行用例核对 B，跳过项也影响一致性。[测试](https://github.com/Umer-2612/mcp-eval-gate/blob/6597c127eda0fd4d045c99475df20bad90318faf/tests/test_cli.py#L253-L283)区分输出与契约变更 | 真实服务的跨版本比较有先例。本项目的离线演练需要调用方先采集文件 |
| mcp-assert | [断言注册与执行](https://github.com/blackwell-systems/mcp-assert/blob/22318cac1230b6b9e5152d81d980cfb87223af58/internal/assertion/checker.go#L57-L87)按顺序检查多个条件。[watch](https://github.com/blackwell-systems/mcp-assert/blob/22318cac1230b6b9e5152d81d980cfb87223af58/internal/runner/watch.go#L1-L15)监视用例文件 | 断言执行可借鉴。此处 watch 用于重跑测试，不能作为工具写入监控的证据 |
| mcp-behaviour-guard | [执行与观测覆盖](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/src/mcp_behaviour_guard/engine.py#L489-L561)、[文件观察器](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/src/mcp_behaviour_guard/observers/filesystem.py#L29-L83)、[文件测试](https://github.com/hacker-vs-cracker/mcp-behaviour-guard/blob/954f92bfcecdbf364159b6faf1d66829302123b9/tests/test_filesystem_observer.py#L9-L21) | 逐工具组织观察，检查观察器可用性，比较大小与内容摘要。与本项目的副作用验收直接重叠 |

## 本地复核与优先级

1. **优先修复证据盲区。** [probe.py](../agent_immunity/probe.py) 对整组调用前后各拍一次快照，普通文件只记大小和修改时间。临时文件由三个字节改成不同的三个字节，恢复原修改时间后，SHA-256 已改变，`modified` 和禁止路径失败列表仍为空。即使加入摘要，先改后还原仍可能漏检。建议先给明确指定的小目录提供有界内容比对，记录覆盖不完整的情况，保留不读取文件内容的选项。
2. **明确指出契约变化。** 将输入枚举从两个选项收窄到一个时，[drill.py](../agent_immunity/drill.py) 的 `catalog_drift` 变化列表为空。[doctor.py](../agent_immunity/doctor.py) 对两版都返回 `SCHEMA_REVIEW`，没有静默判为兼容，但用户不知道删掉了哪个选项。优先报告约束收窄及受影响字段，默认避免输出可能敏感的取值。
3. **先验证整合价值。** 用[升级清单](upgrade-checklist.md)的 `locale` 案例及一个真实外部上游，请独立维护者分别使用现有工具组合与本项目完成同一任务。记录定位耗时、误判、缺失证据、回滚是否成功。重点检查观测能否追溯到被测的策略、快照和程序版本。目前演练不能证明观测确实来自候选配置。

## 学术来源

这三个方向的原始想法都不属于本项目：

| 工作 | 核心主张 | 与本项目的关系 |
| --- | --- | --- |
| [Progent](http://export.arxiv.org/abs/2504.11703) | 对工具调用施加可编程最小权限策略，动态收窄 | 本项目的 `Policy` 基本是它的工程简化版 |
| [CaMeL](https://arxiv.org/html/2503.18813v2) | 用 capability 与数据流隔离阻断注入对控制流的影响 | 本项目的凭证跟踪是它的极简影子；正解是把标签绑到值上，本项目做的是文本匹配 |
| [IsolateGPT](https://www.ndss-symposium.org/wp-content/uploads/6A-f1131-Wu.pdf) | Hub-and-Spoke 执行隔离，按最小权限分域 | 本项目 `SECURITY.md` 明确声明"不是 OS 沙箱"，它做的正是这个 |
| [AgentDojo](https://scholar.google.fr/citations?view_op=view_citation&hl=zh-CN&user=L-XVbBAAAAAJ&citation_for_view=L-XVbBAAAAAJ:IWHjjKOFINEC) | 动态注入评测环境 | 本项目为 8 个固定场景，量级差两个数量级 |

因此"意图图谱约束工具调用""凭证污点追踪"不应作为创新点写进项目说明，它们是这条研究线的成熟做法。本项目可主张的是工程取舍与证据纪律，不是新机制。

## 已被验证的行业教训

[IBM 关于 ContextForge MCP Gateway 的安全公告](https://www.ibm.com/support/pages/node/7285720)记录了一次**通过嵌套载荷结构绕过安全过滤器**的缺陷。这与本项目在 `A14` 之后仍保留的"未识别秘密/嵌套绕过节"属同一类失败点，说明：

- 参数结构处理是这类产品的真实打穿位置，本项目拒绝额外字段、限制嵌套深度的选择是必要的而非过度设计；
- 大厂网关也会栽在这里，所以"我们做了类型与结构校验"不能当作安全保证来宣传。

## 定位建议

面向维护本地 MCP 工具的开发者，提供升级前的策略和业务验收。一次查看原策略与旧快照、原策略与新快照、候选策略与新快照，并区分客户端输入变化和实际观测。仅调用前的策略拒绝能保证代理没有转发该请求。文件快照无法证明没有其他副作用，网络活动需要独立接收端证据。

## 未核实与复核方法

本文件下列内容**未经**独立核实，正式对外引用前需要补做：

- Docker MCP Gateway 与 IBM ContextForge 的能力描述仅取自官方文档与项目自述，未安装运行；
- Progent、CaMeL、IsolateGPT 只读摘要级信息，未核对实验设置与适用边界；
- Snyk Agent Scan 只读 README，未评估其检出率；
- mcp-firewall 的运行时行为未做黑盒测试，上表结论来自静态阅读。

建议的复核动作：用同一组夹具（本仓库 `agent_immunity/dataset/cases.json` 的 24 条攻击调用）分别向 mcp-firewall 的 `/v1/evaluate` 与本项目 `DynamicImmunityEngine.check_call` 投递，比较决策差异。这需要为每个项目写一层薄适配器，结果应记录在单独文件，不与本项目成绩合并。
