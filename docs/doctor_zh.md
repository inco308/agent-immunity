# 在接入前核对策略和工具声明

[English](doctor.md)

开发者预览包提供 `agent-immunity-check`。本地策略决定代理向客户端展示的参数。若上游升级后增加必填参数，代理可以照常启动，但某些调用会到达上游后才失败。检查器比较两侧公开的输入形状，让这类问题可以在部署 CI 中发现。

只检查本地策略时，在源码仓库根目录运行以下命令。命令行默认显示英文。使用本页示例中的 `--lang zh` 可查看中文说明。安装 wheel 后可用 `agent-immunity-check` 代替 `python -m agent_immunity.doctor`。

```text
python -m agent_immunity.doctor --lang zh --policy examples/policy.json
```

工具输入根节点声明 `"$schema": "https://json-schema.org/draft/2020-12/schema"` 时，体检继续核对已支持的类型和必填条件。其他方言、嵌套方言标识、引用和超出支持范围的约束仍需人工复核。体检不会下载远程 schema。

## 查询指定工具为何不可见

```sh
agent-immunity-check --lang zh --policy examples/readonly.json --catalog examples/catalog.json --tool read_file --json
```

`--tool` 要求提供 `--catalog` 和非空的工具名，按名称精确匹配。仅在使用此选项时，JSON 报告新增 `tool_visibility`。仍会检查整份策略、快照以及可选的基线。

| 值 | 判断依据 | 处理 |
| --- | --- | --- |
| `visible` | 策略和快照都有该名称 | 保留总体检状态。检查其他诊断、客户端连接、分页及工具列表刷新情况 |
| `hidden` | 只有快照列出 | `TOOL_HIDDEN`，退出 1。核对预期授权，策略有意隐藏时无需放宽 |
| `missing` | 快照未列出 | 已登记时为 `TOOL_MISSING`，未登记时为 `TOOL_NOT_LISTED`。退出 1，核对拼写、服务版本和快照来源 |
| `unknown` | 策略或快照无法加载 | 保留原输入错误，先修复对应文件 |

该检查不会连接实时上游。名称匹配无法证明工具能调用或请求会被放行。其他故障见[运行时排障](troubleshooting_zh.md)。

## 升级前核对候选策略放宽了哪些授权

从可信的部署记录取得已验收的策略作为 `--baseline`，把准备上线的策略作为 `--policy`。在能访问两份策略所声明目录的宿主上运行以下命令。检查器只读本地文件，分别以各策略文件的位置解析其工作区，再以工作区解析工具的目录。

```text
agent-immunity-check --lang zh --policy candidate.json --baseline deployed.json --json
```

检查器会报告授权放宽，以及**保留同名工具却撤回读写、执行或联网能力声明**的情况。撤回声明可能让代理跳过对应检查。例如，工具从 `compute` 和 `execute` 改为仅声明 `compute` 后，代理就不再检查执行参数白名单。请核对上游实现是否已移除执行行为，并在实际宿主上复测原先被拒绝的调用。若上游仍可执行命令，应恢复对应声明和白名单。

单独移除工具、撤回 `compute`、收窄目录、删除白名单条目或可选参数、删除状态转移目标都不触发该类审阅。执行白名单条目是完整参数对象，报告只给出新增条数（`count`），条目内容留在本地策略文件里。

| 诊断码 | 触发条件 |
| --- | --- |
| `POLICY_TOOL_ADDED` | 候选策略登记了基线没有的工具，`capabilities` 列出它声明的全部能力。 |
| `POLICY_CAPABILITIES_ADDED` | 已有工具新增了能力。 |
| `POLICY_CAPABILITIES_REMOVED` | 同名工具撤回了 `read`、`write`、`execute` 或 `network` 声明。`capabilities` 按名称排序列出撤回的这些能力。若同时新增能力，另行报告新增项。 |
| `POLICY_FILE_ROOTS_EXPANDED` | 两份策略有共同受检的路径字段，候选策略允许访问基线目录之外的位置。 |
| `POLICY_NETWORK_ORIGINS_EXPANDED` | 两份策略有共同受检的 URL 字段，且候选的 `origins` 不是基线的子集。 |
| `POLICY_EXEC_ARGUMENTS_ADDED` | 两份策略都保留 `execute`，候选的 `allowed_arguments` 新增条目，`count` 为新增条数。 |
| `POLICY_PATH_FIELDS_REDUCED` / `POLICY_URL_FIELDS_REDUCED` | 参数仍可传入，但候选策略移除了原有的路径或 URL 检查。`field` 标明失去检查的参数。参数一并删除时只针对丢失的必填要求报告 `POLICY_REQUIRED_REDUCED`。 |
| `POLICY_SENSITIVE_FIELDS_REDUCED` | 基线的 `sensitive_fields` 在候选策略里被移除，工具结果中的对应凭证不再被跟踪。运行时把策略里的名字小写后与内置名单（`password`、`api_key`、`access_token` 等九个）取并集，因此删掉内置名单里已有的名字、或只改大小写都不产生诊断。 |
| `POLICY_SENSITIVE_TEXT_DISABLED` | 基线开启了 `sensitive_text`，候选策略关闭了整值跟踪或只跟踪部分目录。 |
| `POLICY_SENSITIVE_TEXT_ROOTS_REDUCED` | 基线按 `sensitive_text_roots` 跟踪，候选策略未覆盖全部原跟踪目录，或移除、替换了原来能触发跟踪的路径字段。诊断不回显目录。 |
| `POLICY_PARAMETER_ADDED` / `POLICY_PARAMETER_TYPE_CHANGED` | 候选策略新增参数或改变参数类型。将 `number` 收窄为 `integer` 不触发审阅。 |
| `POLICY_REQUIRED_REDUCED` | 基线必填参数变成可选参数或被整个删除。两种情况下，原先因缺少该参数而被拒绝的调用都可能通过。 |
| `POLICY_STATE_CHANGED` | 基线有状态表时，工具映射到的状态名发生变化。 |
| `POLICY_TRANSITIONS_EXPANDED` | 基线拒绝、候选允许的状态转移。可定位时，`field` 为来源状态。基线有状态表而候选整表为空时，全部转移均获放行。 |
| `POLICY_LIMITS_RAISED` | `max_bytes` 或 `max_secrets` 高于基线，`field` 为上限名。`max_events` 只决定内存里保留多少条事件，没有任何判定读它，因此不比较。 |

任一必填路径字段落在 `sensitive_text_roots` 内就会触发整值跟踪。候选策略开启 `sensitive_text`，或跟踪目录已覆盖全部允许读取的 `roots` 时，所有获准的调用都会触发跟踪，不报告上述两项变化。其他情况下，检查器按声明的跟踪范围比较。即使同时收紧了读取权限，移除原跟踪目录也可能触发复核。

整值跟踪会去除顶层 MCP 文本块的首尾空白。`sensitive_fields` 中的 `text` 按键提取并保留原文，短值匹配可能改变。整值跟踪也无法代替对嵌套对象中 `text` 字段的检查。

代理按 `path_fields` 和 `url_fields` 检查参数，即使工具只声明 `compute` 也会执行。目录扩大、网络目标增加和字段失去检查的诊断只在两份策略共同声明相关能力时附带 `capabilities`。撤回能力声明和移除字段检查可分别触发审阅。

目录比较依据是检查时宿主解析出的实际目录。迁移工作区后，即使两份策略里的相对路径相同，也可能指向旧范围以外的目录。若符号链接在部署后被改指，仅凭旧策略文件无法还原它当时指向的位置。检查器按协议、经 IDNA 规范化的小写主机名和有效端口比较 `origins`。仅显式写出默认端口、调整顺序或删除目标都不触发。

基线没有状态表时，任何状态名都不影响判定，候选策略加表或改状态名都只能收紧，因此不产生诊断。

JSON 中的 `comparison.scope` 为 `added_tools_capabilities_roots_origins_execute_allowlist_checked_fields_parameters_state_transitions_and_limits`，`comparison.not_compared` 列出明确没有比较的东西：`output_untrusted`（当前只写入污点标记，不参与任何判定）、工具描述与结果内容（策略不解释，代理也不清洗）、策略之外的上游行为。两份策略均加载成功时 `comparison.status` 为 `compared`；任一份加载失败时为 `not_compared`，对应诊断的 `policy_role` 为 `candidate` 或 `baseline`。可同时加上 `--catalog`，使用上游快照检查候选策略。基线文件有误时，已加载的候选策略仍接受常规检查。

离线对比只使用策略声明的目标。DNS 解析结果、HTTP 重定向和上游实际发出的请求需在部署环境中验证，上线前仍要用实际宿主验证允许和拒绝的操作。

## 升级后策略加载失败

在发生问题的网关环境中运行 `agent-immunity-check --lang zh --policy <策略文件> --json`，查看 `findings[].code`。策略的顶层字段 `version` 指定权限配置的格式，目前支持整数 `1`。体检报告的 `schema_version` 指定报告自身的格式。

| 诊断码 | 触发条件 | 处理方式 |
| --- | --- | --- |
| `POLICY_VERSION_UNSUPPORTED` | 文件能按严格 UTF-8 JSON 解析，策略对象声明了当前网关不支持的整数版本。新格式可以包含当前网关不认识的字段。 | 恢复与当前网关配套、最近通过验收的策略，或选择明确支持目标格式的网关。迁移时逐项核对工具权限、参数、目录与状态转换。 |
| `POLICY_INVALID` | 文件无法读取、JSON 截断或有重复键、`version` 缺失或类型错误，以及当前格式下的字段或目录无效等。 | 先确认文件可读并检查完整 UTF-8 JSON，再核对整数版本、策略字段和本地目录。字符串 `"1"`、浮点数 `1.0` 和布尔值 `true` 均不符合版本字段要求。 |

配置权限时，`POLICY_INVALID` 会在可定位的情况下附上 `tool` 和 `field`。检查器报告第一个加载错误，修正后重新运行。工具名会清洗控制字符并截短，字段为固定的策略键。未知能力以及未声明的路径或 URL 参数按列表位置定位，从第 1 项开始，不显示原值。加载失败时不会用未完成的配置进行策略比较。

| 提示的字段 | 应核对的配置 |
| --- | --- |
| `capabilities` | 默认草稿未授权。请验证上游实际行为后填写能力，或使用 [交互式初始化](init_zh.md#交互式生成同一份只读策略) 从目录重新生成。 |
| `path_fields`、`roots` | 只选必填字符串路径参数，并指定工作区内已有的目录。 |
| `url_fields`、`origins` | 只选必填字符串 URL 参数。来源只写协议、主机和可选端口，不含凭证、业务路径或查询字符串。 |
| `allowed_arguments` | 指定允许执行的完整参数对象列表。无参数调用需要显式配置 `[{}]`，且必须符合工具的输入要求。 |

两类错误的体检退出码都是 `1`。代理直接启动时会在创建上游进程前退出，退出码为 `2`，诊断写到 stderr。恢复策略后，用实际部署所用的工具目录再次运行 `--catalog` 检查，并在新会话中验证一次允许调用和一次预期拒绝。

## 核对上游工具目录

要核对上游，将所有分页中的工具名和 `inputSchema` 存为 UTF-8 JSON，传给 `--catalog`。采集器直接连接上游，因为代理返回的列表已经用本地策略替换了输入描述。快照会在已识别的 schema 节点去掉文档注解，包括描述、示例和默认值。

采集需要官方 MCP SDK，核心运行时不需要。在源码根目录执行 `python -m pip install ".[interop]"`，或在已安装本项目的环境中执行 `python -m pip install "mcp==1.30.0"`，即可使用 `agent-immunity-capture`；仓库内也可用 `python -m agent_immunity.capture`，或按 [互操作指南](interop.md) 用哈希锁定依赖。缺少 SDK 时采集器会给出安装提示并以退出码 2 结束。下面的示例从源码仓库运行，示例上游只依赖标准库。

```text
agent-immunity-capture --lang zh --output artifacts/upstream-tools.json -- python examples/local_tools.py
python -m agent_immunity.doctor --lang zh --policy examples/policy.json --catalog artifacts/upstream-tools.json --json
```

离线检查本身只读文件。采集命令会启动指定的上游进程，使用固定版本的 stdio 握手和工具发现。上线前请核对命令、工作目录和宿主权限。上游进程启动时就能自行执行代码。快照中的参数名或 schema 常量可能包含内部信息，应在本地保存并审查后分享。

| 退出码 | 状态 | 行动 |
| --- | --- | --- |
| 0 | `pass` | 所选范围的检查通过。仅给策略时范围为 `policy`；提供目录后为 `policy_and_catalog`。 |
| 1 | `error` | 修正无效输入、策略落在声明的可写根内、无法匹配的执行白名单条目、缺少登记工具或输入描述冲突。`POLICY_INVALID` 的 `message` 会指出具体字段或工具（例如"工具 convert_time 含不支持的字段: typo_field"），但**不回显配置取值**——版本号、参数类型、路径、限额和命令行都只报字段名，请对照策略文件自行核对。 |
| 2 | `review` | 审阅候选策略相对基线放宽的授权、保留工具却撤回读写、执行或联网能力声明的变更，以及上游超出自动检查范围的 schema 约束。有任何检查错误时优先返回 1。CLI 参数错误也遵循 argparse 的退出码 2。 |

例如，上游接受 number 时，本地只公开 integer 属于合理收窄。上游明确禁止额外属性时，本地多公开一个字段会给出 `FIELD_NOT_ACCEPTED`。上游增加必填字段会给出 `REQUIRED_MISMATCH`。枚举、嵌套对象限制、引用或组合条件会给出 `SCHEMA_REVIEW`。默认情况下，上游另行公开但本地未登记的工具只计入 `hidden_tools`。显式用 `--tool` 查询其中某个工具时，还会报告 `TOOL_HIDDEN` 并退出 1。有限规则检查的是**本地公开输入描述**与上游声明的关系，执行白名单的取值限制另行校验。

报告含本地登记的工具名、字段名和固定诊断码。它不包含参数实值、完整命令或整份目录。通过检查后仍需要验证工具实际使用哪些文件、地址或子进程，以及运行账户能做什么。采集完到实际调用之间的上游变化，需要在升级时重新检查。[上游升级前的验收清单](upgrade-checklist_zh.md)把这项检查连同业务验收与副作用验收固定成步骤，并给出 `agent-immunity-drill`（仓库内为 `python -m agent_immunity.drill`）：它把升级前后的两份目录放在一起比较，因此能报出 doctor 单独运行时不报的变化（例如上游放松必填字段）。

## 安装与获取发行包

开发预览版使用审阅过的源码或对应提交的 CI 产物。在源码根目录执行以下命令。

```text
python -m pip install .
agent-immunity --lang zh demo
agent-immunity-check --lang zh --help
```

也可使用 `python -m pip install "agent-immunity @ git+https://github.com/inco308/agent-immunity@COMMIT"` 从仓库安装，将 `COMMIT` 换成已核对的完整提交 SHA。使用 CI 产物时，在对应提交的 GitHub Actions `verify` 页面下载 `agent-immunity-dist` 并解压，在该目录按清单比对两份文件。Linux 可用 `sha256sum -c SHA256SUMS`，macOS 可用 `shasum -a 256 -c SHA256SUMS`，Windows PowerShell 可用 `Get-FileHash -Algorithm SHA256` 核对 wheel 与源码包摘要，然后离线安装。请替换为下载的实际文件名。以下以 0.3.0 为例。

```text
python -m pip install --no-index --no-deps ./agent_immunity-0.3.0-py3-none-any.whl
```

候选版请从已核对的源码或对应 CI 产物安装。维护者配置 PyPI 受信任发布者及 `pypi` 环境后，还要核对项目归属、版本和实际发行文件。仓库的配置状态无法说明同名包是否存在。发布条件及失败恢复见[发行流程](releasing.md)。

CI 产物有保留期限。安装本地 wheel 可使用上面的离线命令，安装源码包还需要构建后端。安装包提供检查与采集命令。示例策略、上游脚本及指南需要从对应提交的源码仓库获取。SHA-256 用来核对文件内容，GitHub 构建来源证明只覆盖对应的构建产物。可复现构建与独立安全复核仍在[产品路线图](product-roadmap.md)中。
