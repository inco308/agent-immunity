# 用 GitHub Action 做升级前的目录核对

在外部项目审查变更时，请从可信版本引用本 Action。安装、检查和报告解析使用 Python 隔离模式，避免从待检目录、`PYTHONPATH` 或用户站点导入同名模块。运行环境应提供可写的 Python 安装目录。隔离模式无法保护已被修改的 Action 本身，请勿直接执行来自不可信拉取请求的本地 `uses: ./`。

`inco308/agent-immunity@main` 把 `agent-immunity-check`（升级前体检）和 `agent-immunity-drill`（两版目录漂移演练）包成 composite action，在 PR 里离线回答一个问题：**本地策略是否仍然匹配上游的 `tools/list` 目录**——工具名、必填字段、参数类型。工作流里三行就能用，报告以表格形式写进 step summary，也就是 PR 页面上能直接看到的那份结果。

边界要先说清楚：这个 action 只做**静态核对**。它不启动上游、不代理调用、不拦截任何工具执行；运行时拒绝发生在 `agent-immunity` 代理里。`pass` 的含义是"策略与这份快照的输入描述一致"，不是"这些工具安全"。核对细节与判定规则见[体检与安全预检](doctor.md)，升级全流程见[上游升级前的验收清单](upgrade-checklist.md)。

## 快速开始

```yaml
name: policy-drift
on:
  pull_request:
    paths:
      - "policy.json"
      - "fixtures/catalog-*.json"
permissions:
  contents: read
jobs:
  drift:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - name: 策略与上游目录核对
        id: check
        uses: inco308/agent-immunity@main
        with:
          policy: policy.json
          previous-catalog: fixtures/catalog-before.json
          catalog: fixtures/catalog-after.json
          fail-on: review
```

这里的 ref 写成 `@main` 只是因为**还没有发行标签**：`v*` 标签要等 `release.yml` 跑通才产生，而本项目尚未发行。首个版本发布后请把 ref 改成发行标签；本项目不移动标签，所以升级时手动改 ref，也没有浮动的 `v1`。在标签产生之前，`@main` 会随主干变化，用它做门禁等于接受"上游核对规则可能在你不知情时变化"。

只给 `policy` 是本地体检；给 `catalog` 是与一份上游快照比对；同时给 `previous-catalog` 与 `catalog` 时改为比较**两个版本**的目录。注意策略里的 `workspace` 目录在检出后必须真实存在，否则体检会以 `POLICY_INVALID` 结束。

## 采集两份快照

目录采集需要官方 MCP SDK（`mcp==1.30.0`），并且会真正启动上游进程，所以它不在 action 里做，而由你按锁定版本各采集一次，把结果提交进仓库。快照必须是完整 `tools/list`（含 `nextCursor` 的快照会被判为 `CATALOG_INVALID`）；采集器会去掉描述、示例、默认值等注解，纯文档改动不会制造噪音。之后每次 PR 改策略或改快照，CI 都会把漂移列出来：

```text
python -m pip install "mcp==1.30.0"
agent-immunity-capture --output fixtures/catalog-before.json -- <当前锁定版本的上游命令>
agent-immunity-capture --output fixtures/catalog-after.json  -- <候选版本的上游命令>
python -m agent_immunity.drill --policy policy.json \
  --old-catalog fixtures/catalog-before.json \
  --new-catalog fixtures/catalog-after.json
```

## 输入

| 输入 | 默认值 | 说明 |
| --- | --- | --- |
| `policy` | 必填 | 策略 JSON 路径，相对 `working-directory`。 |
| `catalog` | 空 | 候选版本（或当前版本）的完整 `tools/list` 快照。留空则只做本地体检。 |
| `previous-catalog` | 空 | 已锁定版本的快照。**必须同时给 `catalog`**，两者一起触发两版漂移比较。不能与 `baseline` 同时给。 |
| `baseline` | 空 | 已验收的旧策略。给出时额外比较两份策略，报告保留工具却撤回读写、执行或联网声明的变化，以及下列可能放宽授权的变更：新增工具与能力、扩大的目录与网络目标、新增的执行白名单条目、失去检查的字段、放宽的参数与状态约束、提高的上限。不能与 `previous-catalog` 同时给。 |
| `fail-on` | `error` | 让 job 失败的最低状态：`error`、`review`、`never`。给了 `baseline` 时不使用，见下一行。 |
| `baseline-fail-on` | `review` | 基线比较模式下的最低失败状态。比较诊断全部是 `review` 严重度，沿用 `fail-on: error` 会让放宽的授权永远不阻断，因此默认取 `review`。 |
| `python-version` | `3.12` | 运行体检的 Python 版本（包要求 ≥ 3.10）。 |
| `install-from` | `action` | `action` 从本 action 的检出目录安装，版本锁在 `uses:` 的 ref 上，包本身不从 PyPI 取；构建后端（setuptools）在检出环境里已存在时用 `--no-build-isolation`，不在时才回落到隔离构建。`pypi` 安装 `agent-immunity==<pypi-version>`——**本项目尚未发布到 PyPI，这个取值现在会失败**，发行后才可用。 |
| `pypi-version` | `0.3.0` | `install-from: pypi` 时安装的版本。 |
| `extra-args` | 空 | 按空白拆分后附加到 CLI 命令末尾，例如 `--output artifacts/upgrade-drill.json`。 |
| `working-directory` | `.` | 体检的工作目录，策略与快照路径相对它解析。 |

## 输出

| 输出 | 内容 |
| --- | --- |
| `status` | `pass`、`review` 或 `error`——取自报告本身，不是退出码。 |
| `report` | JSON 报告的绝对路径，位于 `${{ runner.temp }}/agent-immunity/report.json`。 |
| `findings-count` | 体检模式为 `findings` 条数；漂移演练模式为 `changes` 条数。 |

action 实际执行的命令（核心包零运行时依赖，安装只用 `--no-deps`；输出在 `steps.check.outputs.*` 读取）：

```text
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --json
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --catalog <catalog> --json
python -I -X utf8 -m agent_immunity.doctor --policy <policy> --baseline <baseline> [--catalog <catalog>] --json
python -I -X utf8 -m agent_immunity.drill  --policy <policy> --old-catalog <previous-catalog> --new-catalog <catalog> --json
```

给了 `baseline` 时，step summary 会多印一段比较范围与"未比较"清单，findings 表格多出 `capabilities`、`role`（`candidate` / `baseline`）与 `count` 三列。摘要对全部 ASCII 标点做转义，并且不把转义结果包进代码跨度（GFM 在代码跨度内不处理反斜杠转义），避免注入 Markdown 链接、图片或冲出表格行。漂移演练模式下的工具名与字段名来自上游目录，攻击者可控；体检模式下来自本地策略文件。

## 选 `fail-on` 与读报告

三个命令的退出码都是 `0` 通过、`1` 错误、`2` 需要人工复核。action 只记录这个退出码，由 `fail-on` 决定 job 是否失败——这样报告和 summary 不会因为提前失败而看不到。

`error` 是合理的默认值：`POLICY_INVALID`、`TOOL_MISSING`、`REQUIRED_MISMATCH`、`FIELD_NOT_ACCEPTED`、`TYPE_MISMATCH` 都表示这份策略在目标版本上确实站不住，必须修。`review` 更严格：`SCHEMA_REVIEW` 表示上游用了枚举、组合条件、`$ref` 等自动比较范围之外的约束，工具**能判**它"看不懂"，不能判它"不兼容"——是否把"看不懂"当阻塞项，取决于团队是愿意人工核对原始 `inputSchema`，还是愿意先合并再验。`never` 只适合把 action 当报告生成器用。

报告字段固定为 `schema_version`、`scope`、`status`、`findings`、`hidden_tools`、`registered_tools`（`policy` 与 `policy_and_catalog` 两种范围）；`hidden_tools` 只统计上游另有、本地未登记的工具，不判错。诊断码与[体检与安全预检](doctor.md)一致：

| 诊断码 | 含义 |
| --- | --- |
| `POLICY_INVALID` | 策略无法加载（JSON、字段、工作区、目录）。`message` 只报字段名，不回显配置取值。 |
| `POLICY_WRITABLE` | 策略文件落在它自己声明的可写根目录内。 |
| `EXEC_ARGUMENTS_INVALID` | 某条执行白名单无法通过这份策略自身的参数检查。 |
| `CATALOG_INVALID` | 快照不是完整、无重复工具名、无后续分页的 `tools/list`。 |
| `TOOL_MISSING` | 策略登记的工具不在上游目录里。 |
| `REQUIRED_MISMATCH` | 上游新增必填字段，策略没有声明。 |
| `FIELD_NOT_ACCEPTED` | 策略公开了上游明确禁止的参数。 |
| `TYPE_MISMATCH` | 策略公开的类型超出上游声明范围。 |
| `SCHEMA_REVIEW` | 上游含无法自动比较的约束，severity 为 `review`。 |

漂移演练模式报告的 `changes` 用另一组 kind：`TOOL_ADDED`、`TOOL_REMOVED`、`REQUIRED_STRICTENED`、`REQUIRED_LOOSENED`、`PROPERTY_ADDED`、`PROPERTY_REMOVED`、`TYPE_CHANGED`，并附带 `not_measured`（本次没有测量的东西）。其中 `REQUIRED_LOOSENED` 是 doctor 单独跑时**不会报错**的变化。

## 诚实的边界

- **不做运行时防护。** action 不代理调用、不拦参数、不检查路径；拒绝只在代理进程里发生。
- **只比输入描述。** 语义变化（单位、排序、等价参数）、默认值启用、输出结构变化都看不出来。
- **快照会过期，action 也不启动上游。** 快照是某个时刻的 `tools/list`；采集由你在本地或有 SDK 的环境里做，上游动态注册工具或换了发行源都要重新采集。
- **`pass` 不等于安全。** 它只说明本地策略与这份快照的输入形状一致，工具实际读写哪些文件、地址、子进程仍需另行验收。

延伸阅读：[体检与安全预检](doctor.md)、[上游升级前的验收清单](upgrade-checklist.md)、[架构与策略](architecture.md)。
