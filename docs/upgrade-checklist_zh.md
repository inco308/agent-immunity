# 上游升级前的验收清单

[English](upgrade-checklist.md)

升级受信的 MCP 上游时，先检查本地策略能否兼容新版本，再用固定调用比较返回值、判定码与监控范围内的文件变化。另行核对安装包身份和实际业务状态。即使代理拒绝了上游返回，调用也可能已经产生副作用。

命令行帮助和诊断默认用英文。在选项前加 `--lang zh` 可切换为中文，例如 `agent-immunity --lang zh upgrade --help` 或 `agent-immunity-drill --lang zh --help`。无论终端选哪种语言，网关生成的 MCP 拒绝正文均为英文，上游正文按原样保留。与历史观测对照时，正文措辞变化也可能被报告。

## 一条命令验收两个版本

在仓库根目录用 `python -m pip install ".[interop]"` 安装当前代码和采集依赖。已有两个独立的时区服务环境时，可在 PowerShell 中把 `$previous`、`$candidate` 设为各环境 Python 可执行文件的绝对路径，使用[锁定版本的安装步骤](interop.md#verify-two-versions-of-the-time-server)。

```powershell
agent-immunity upgrade --policy pilot/codex_time/policy.json --calls tests/fixtures/upgrade/calls.json --expect tests/fixtures/upgrade/expectations.json --output-dir artifacts/time-check --old $previous -I -B -m mcp_server_time --local-timezone UTC --new $candidate -I -B -m mcp_server_time --local-timezone UTC
```

这次 `2025.8.4` → `2025.9.25` 的预期退出码是 `2`。两版均能把 UTC 09:00 换算成东京 18:00，新版额外返回两个星期字段。另一个[只读文件服务案例](interop.md#compare-read-only-filesystem-server-versions)的预期退出码是 `0`。

- **执行范围**。旧版和新版分别直连启动一次采集完整目录。体检发现错误时写出报告并停止，未执行业务调用。体检要求复核时继续收集行为证据。随后分别经代理启动一次，按顺序执行同一份调用清单，自动启用 `--record-evidence` 和 `--require-evidence`。执行过程不会自动重试、切换部署或恢复文件。
- **工作区**。默认复用原策略。通过 `--candidate-policy` 指定新版策略时，上游从对应策略的 `workspace` 启动。上游脚本请用绝对路径。两版会实际执行清单中的操作。含写入时请给两版准备相同初始状态的独立测试目录，避免先执行的旧版改变新版的输入。
- **参数**。验收选项均放在 `--old` 前，之后顺序给出两个可执行文件及各自的参数，不解析 shell 字符串。若上游也使用 `--timeout` 等同名参数，写成 `--old -- 旧命令 --timeout 10 --new -- 新命令 --timeout 10`。独立的 `--old` 和 `--new` 是保留分隔符。`--watch` 可重复，搭配 `--watch-content` 进行有界内容比对。
- **判定**。`0` 通过，`2` 需人工复核，`1` 失败。新旧两侧都必须符合清单中的调用 ID、顺序、工具和参数。放行后上游报错、未在 `--expect` 中明确预期的拒绝、任一侧快照不完整都会判错。业务值、`exists` 和禁止路径断言针对新版。`ignore` 用于比较两版文本返回，`ignore_structured` 单独用于比较两版结构化返回。不提供断言时，无法验证具体业务值是否正确。
- **文件**。`--output-dir` 要求全新目录，放在监控范围和上游可写范围之外。成功采集后包含 `old-catalog.json`、`new-catalog.json`、`old-observations.json`、`new-observations.json` 和 `report.json`。加 `--json` 可在标准输出读取报告。中途失败时可能只有部分文件；先检查调用副作用，再用新目录重跑。命令、路径、参数、返回值和报告可能敏感，请勿公开上传。

`upgrade --timeout` 默认为 30 秒，最长 300 秒。每次直连目录采集、代理握手及列目录、每次业务调用分别计时。该值也会传给代理。单独使用 `agent-immunity-probe` 时，SDK 默认等待 60 秒，代理单次请求最多等待 300 秒。超时不能证明操作未发生，先核对上游状态。

需要逐步采集、离线回放或只检查一个版本时，使用下方独立命令。

## 何时使用

适用：上游是受信包、你通过 stdio 代理接入、升级前有可复现的固定版本。

不适用：需要 OS 隔离或恶意上游防护（见 [SECURITY.md](../SECURITY.md)）；上游工具集每次启动都变；需要从有限样本推断全部业务行为。

## 清单

命令模板中的尖括号占位符须替换为你自己的路径或上游命令。

### 1. 固定升级前后的版本

记录**两个**版本号与发行文件来源，不要用浮动版本。目录检查只有在"旧版确定、新版确定"时才有意义。

```text
上游        mcp-server-time
升级前      2025.9.25
升级后      2026.11.18
协议/SDK    MCP 2025-06-18；当前采集端使用 mcp 1.30.0
```

### 2. 采集升级前的完整工具目录

采集需要官方 MCP SDK，演练工具本身只读文件、不依赖 SDK。执行 `python -m pip install 'mcp==1.30.0'`（或已安装包的 `agent-immunity[interop]` extra）即可使用 `agent-immunity-capture`；在仓库内也可以用 `python -m interop.capture_catalog`（环境见 [interop/requirements.lock](../interop/requirements.lock)）：

```text
agent-immunity-capture --output artifacts/catalog-before.json -- <升级前上游命令>
```

目录必须是完整 `tools/list`：包含全部工具，且没有后续分页（带 `nextCursor` 的快照会被拒绝）。采集器会在已知 schema 节点去掉描述、示例、默认值等注解，因此纯文档改动不会制造差异噪音。

### 3. 跑一次升级前的策略体检

```text
python -m agent_immunity.doctor --policy <你的策略>.json --catalog <升级前目录>.json --json
```

期望 `status` 为 `pass`。**如果不是**：先把策略修好再升级，否则升级后会分不清是新版本的问题还是旧策略本来就有问题。

### 4. 执行升级

按上游自己的方式升级（`pip install`、`npx`、容器镜像替换），并记录实际安装版本。旧版本保留到回滚验证完成为止。

### 5. 采集升级后的目录并跑漂移演练

```text
agent-immunity-capture --output artifacts/catalog-after.json -- <升级后上游命令>
agent-immunity-drill \
  --policy <你的策略>.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --output artifacts/upgrade-drill.json
```

退出码：`0` 通过，`2` 需要人工复核，`1` 存在错误。判定依据是三样东西的并集——升级前的体检结果、升级后的体检结果、两个目录之间的差异。

出现 `1` 时不要继续：`TOOL_MISSING` 表示策略登记的工具已不存在，`REQUIRED_MISMATCH` 表示上游新增了必填字段而策略没有声明。

出现 `2` 时逐条核对 `changes`：

| 变化 | 含义 | 需要做什么 |
| --- | --- | --- |
| `TOOL_ADDED` | 上游新增工具 | 确认是否要登记；代理默认不会向宿主暴露它 |
| `TOOL_REMOVED` | 工具消失 | 通常已由 doctor 判错；否则说明策略未登记该工具 |
| `REQUIRED_STRICTENED` | 上游新增必填 | doctor 会判错，按报错修策略 |
| `REQUIRED_LOOSENED` | 上游不再要求某字段 | **doctor 不报错**，但服务端可能开始使用默认值，必须走第 6 步 |
| `PROPERTY_ADDED` / `PROPERTY_REMOVED` | 参数增删 | 确认策略公开的字段与上游一致 |
| `TYPE_CHANGED` | 参数类型变了 | 核对实际取值，必要时改策略类型 |
| `PROPERTY_SCHEMA_CHANGED` | 字段约束涉及布尔声明的变化 | 核对字段是否仍允许传入，尤其是 `false` |
| `ADDITIONAL_PROPERTIES_CHANGED` | 额外字段的接收规则改变 | 核对策略中上游未显式声明的字段 |
| `ENUM_ADDED` / `ENUM_REMOVED` | 新增或取消枚举限制 | 检查原有调用与授权范围 |
| `ENUM_NARROWED` / `ENUM_WIDENED` / `ENUM_REPLACED` | 选项收窄、扩大或有增有减 | 在受信快照中核对具体取值 |

演练对比两版同名顶层参数的对象声明。比如 `unit` 从两个选项减为一个，会报告 `ENUM_NARROWED` 并要求复核。JSON 中的 `before_count` 和 `after_count` 只给数量，无枚举限制的一侧为 `null`。仅重排选项不会产生变化。当前要求枚举为非空、无重复项的数组。嵌套参数枚举尚未覆盖，体检对无法判定的约束仍会提示 `SCHEMA_REVIEW`。

### 用候选策略复查升级

先保留旧策略，再在同一受信目录中新建候选文件。若文件位置改变，重新核对相对 `workspace` 的解析。只修改已确认的字段，不要直接把上游新工具加入授权列表。

下面是可离线运行的**模拟升级**。新版 `convert_time` 要求额外提供 `locale`，候选策略将它加入参数表。本例省略 `required`，按项目规则所有声明参数均必填。安装项目后，在仓库根目录运行以下命令。

```sh
agent-immunity-drill --policy tests/fixtures/upgrade/policy.json --candidate-policy tests/fixtures/upgrade/policy-synthetic-locale.json --old-catalog tests/fixtures/upgrade/catalog-2025.9.25.json --new-catalog tests/fixtures/upgrade/catalog-synthetic-strictened.json --json
```

| 报告项 | 本例预期 | 含义 |
| --- | --- | --- |
| `baseline` | `pass` | 原策略与旧快照相符 |
| `upgraded` | `error` | 原策略缺少新版必填字段，触发 `REQUIRED_MISMATCH` |
| `candidate` | `review` | 候选策略解决了必填冲突，但对客户端新增了参数，需复核 `POLICY_PARAMETER_ADDED` |
| `status` | `review`，退出 2 | 核对旧调用是否都能提供 `locale`，再继续业务验收 |

`changes` 保留上游及观测变化。使用 `--candidate-policy` 时，`policy_changes` 另列代理向客户端公开的工具名、参数、类型与必填项变化。空数组表示该范围内无变化，`null` 表示无法比较。权限变化见 `candidate.findings`，检查范围与[策略基线体检](doctor_zh.md)相同。

候选模式下，旧基线错误、候选错误或业务断言失败仍会阻止通过。原策略对新快照不兼容但候选已修复时，至少要求复核。即使快照不变，客户端输入声明改变也需复核。工具不会改写或部署策略。`--output` 可以更新已有报告，但不得指向本次输入文件。没有提供候选时沿用原有两次体检。

确认授权、业务结果和副作用后再切换配置，保留原策略和旧上游用于回滚。第 6 步可以核对观测与策略、目录是否一致。验收范围仍限于实际运行的调用。

### 6. 业务验收（不能省略）

目录检查看不出行为变化，所以要用**同一组固定输入**在升级前后各跑一次真实调用。这一步可以自动化：把调用写进清单，分别采集两份观测，再交给演练工具比较。

调用清单 `calls.json`：

```json
{"version": 1, "calls": [
  {"id": "convert-tokyo", "tool": "convert_time",
   "arguments": {"source_timezone": "UTC", "time": "09:00", "target_timezone": "Asia/Tokyo"}}]}
```

分别采集观测（需要 SDK，见第 2 步的环境说明）：

```text
agent-immunity-probe --calls calls.json --output artifacts/obs-before.json -- <升级前上游命令>
agent-immunity-probe --calls calls.json --output artifacts/obs-after.json  -- <升级后上游命令>
```

断言文件 `expectations.json` 写"必须保持不变的值"和"随运行变化的路径"：

```json
{"version": 1,
 "ignore": ["source.datetime", "target.datetime"],
 "ignore_structured": ["source.datetime", "target.datetime"],
 "expect": [
   {"id": "convert-tokyo", "path": "time_difference", "equals": "+9.0h"},
   {"id": "convert-tokyo", "contains": "T18:00:00+09:00"}]}
```

再跑一次演练，把观测接进同一份报告：

```text
agent-immunity-drill \
  --policy <你的策略>.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --old-observations artifacts/obs-before.json \
  --new-observations artifacts/obs-after.json \
  --expect expectations.json \
  --output artifacts/upgrade-drill.json
```

同一条断言里的所有条件都必须成立。`equals` 区分布尔值和数字，包括数组和对象内的值。观测记录的调用 ID 必须非空且唯一。多条断言可以引用同一个调用。

判定分三种：**断言失败**直接判错（退出码 1）；字段增删、类型或取值变化判 `review`（退出码 2），需要人确认是否可接受；两者都没有才是 `pass`。观测文件可能包含上游返回的真实数据，按敏感材料保存。

`ignore` 沿用文本返回路径，`ignore_structured` 匹配 MCP `structuredContent` 内的路径。两者分别匹配列出的路径及其子路径，默认均为空。例中的日期同时出现在两种返回里，因此分别列出。仅保留 `ignore` 时，结构化日期的变化仍会要求复核。可在报告的 `observations.ignored_paths` 和 `observations.ignored_structured_paths` 核对生效的规则。

结构化字段差异带有 `source: "structured"`，`path` 保留业务路径，例如 `source.datetime`。差异中的 `$` 表示整份返回值的根位置。对字段差异和忽略规则，`["a.b"]` 指名称中含点号的单个成员，`a.b` 指成员 `a` 下的成员 `b`。忽略列表中的 `$` 沿用原有的同名字段含义。

采集器拼接 MCP 文本块后只保留前 262144 个字符，再尝试解析 JSON。比较和断言仅覆盖保存的观测。若客户端依赖文本中的某个字段，即使取值每天变化，也可以用 `exists` 明确检查它。

人工仍要确认的是**语义**：字段没变、断言也通过，不代表业务含义没变（例如时区名从 IANA 改成别名、排序规则变化）。

例如，客户端开始读取星期时，可以把下面的条件加入 `expect` 数组。旧版回退复验时可改为 `false`。

```json
{"id": "convert-tokyo", "path": "source.day_of_week", "exists": true}
```

每条字段断言只能选择 `exists` 或 `equals`。值为 `null` 的字段算存在。路径以点号分隔，数组下标从 0 开始，仅用无前导零的 ASCII 十进制数字。调用失败、被拒、返回结果缺失、父容器不存在或下标格式无效时，`exists: false` 也不能通过。

#### 核对客户端实际读取的字段

`path` 默认从返回文本解析出的 JSON 中取值，也可以显式写 `"source": "text"`。指定 `"source": "structured"` 时，断言检查候选版本返回的 MCP `structuredContent` 对象。若客户端同时使用两种返回，需分别声明断言。下面的 `expectations.json` 适用于时间服务 `2026.11.18`。

```json
{
  "version": 1,
  "expect": [
    {"id": "convert-tokyo", "source": "text", "path": "time_difference", "equals": "+9.0h"},
    {"id": "convert-tokyo", "source": "structured", "path": "time_difference", "equals": "+9.0h"},
    {"id": "convert-tokyo", "source": "structured", "path": "later_occurrence", "exists": true}
  ]
}
```

即使旧版和新版返回相同的错误时差，两条取值断言仍会分别核对预期值。最后一条断言要求 `later_occurrence` 存在，值为 `null` 也能通过。只提供文本的工具可省略结构化断言。结构化对象缺失或无效、调用失败或被拒时，结构化断言会失败，`exists: false` 也不能通过。程序不会回退到文本取值。

`source` 仅与字段路径及 `equals` 或 `exists` 搭配使用。同一条断言可同时用 `contains` 检查原始文本，用 `decision` 检查代理判定。忽略规则只影响两版差异比较，显式断言始终生效。字段断言失败时，可在 `observations.expectation_failures` 中核对 `source` 与 `path`。即使单纯比较会返回 `0` 或 `2`，取值断言失败也会返回 `1`。

见[真实升级对照](interop.md#compare-upgrades-and-rollbacks-with-the-same-catalog)。两版上游的握手版本和目录相同，错用旧观测时，新增的星期字段断言会指出缺失的路径。

#### 核对观测使用的策略和目录

准备切换候选策略时，建议改用下面的命令。两次采集都要使用同一份调用清单。代理会在策略的 `workspace` 中启动上游，请给上游脚本使用绝对路径。

```text
agent-immunity-probe --record-evidence --policy original.json --calls calls.json --output artifacts/old.json -- <升级前上游命令>
agent-immunity-probe --record-evidence --policy candidate.json --calls calls.json --output artifacts/new.json -- <升级后上游命令>
agent-immunity-drill --require-evidence --policy original.json --candidate-policy candidate.json --old-catalog artifacts/catalog-before.json --new-catalog artifacts/catalog-after.json --old-observations artifacts/old.json --new-observations artifacts/new.json --expect expectations.json --json
```

`--record-evidence` 在同一会话内先握手、列完工具，再执行调用。握手和分页共享时限。代理启动前核对实际加载的策略摘要，若策略在两次加载之间变了，代理会停止。摘要覆盖解析后的工作区和授权目录，因此把策略复制到另一台机器、改变相对路径的解析位置后可能需要重新采集。

`--require-evidence` 要求提供新版观测，并逐份检查所提供的代理观测。旧观测对应原策略和旧目录，新观测对应候选策略和新目录。未指定候选时两侧均使用原策略。两份证据均匹配时，演练还核对调用 ID、顺序、工具名和参数。改用别的输入做迁移测试时，请另做单版本断言。

| `observations.evidence.old` 或 `new` 的状态 | 如何处理 |
| --- | --- |
| `matched` | 查看 `scope`。`proxy_visible` 核对生效策略与代理可见目录；`direct` 只核对直连上游工具名和输入声明，不能满足严格模式或判定码断言 |
| `missing` | 旧格式默认仍能使用，严格模式下判错。用 `--record-evidence` 重新采集 |
| `invalid` / `mismatch` | 证据格式异常或与演练输入不符。即使未开启严格模式也判错 |

代理会隐藏工具并重写输入声明，无法从代理观测还原原始目录。要另行核对上游目录，可去掉采集命令中的 `--policy`，使用直连模式记录证据，并单独运行不带 `--require-evidence` 的演练。两个模式都忽略目录中的文档注解，保留数组顺序。

报告保留采集端、SDK、协商协议和上游自报的名称、版本。摘要不带签名，不能证明文件未被篡改、观测时间或上游程序身份。若两版上游对代理公开相同目录且策略不变，旧观测仍可能匹配。发布时应单独保存构建版本、受信运行记录和原始观测，核对实际测试的是目标版本。

### 7. 副作用验收（可自动化）

调用前的策略拒绝能阻止该请求转发。上游执行后才拒绝返回时，写入可能已经发生。让同一组调用**经过代理**执行，会话前后各拍一次文件快照，分别核对判定码和文件变化。

调用清单里要放两类调用：一条**应当被拒**的（例如越界写入），一条**应当被允许**的（例如写入工作区内）。后者是控制组——快照连允许的写入都发现不了，"没发生"就无从证明。

```text
agent-immunity-probe --calls side-calls.json --policy <你的策略>.json \
  --watch <工作区上一级目录> --watch <工作区> \
  --output artifacts/obs-side.json -- <升级后上游命令>
```

用专门的测试目录容纳工作区和模拟越界写入的目标。将测试目录也传给 `--watch`，以便看到工作区外的变化。报告放在监控范围外。

默认 `mode=metadata` 只比较大小和修改时间。若要发现同大小且修改时间被恢复的改写，在上面的 `--` 前加 `--watch-content`。该选项对所有 `--watch` 目录生效，额外读取普通文件并比较 SHA-256（`mode=sha256`）。文件内容和摘要不进入快照差异，调用参数、上游返回和路径仍可能敏感。

每个根目录每次最多扫描 2,000 个目录项（含子目录），内容模式每文件最多 8 MiB，每根每次合计最多 64 MiB。超限、遇到链接或特殊文件、读取失败或发现扫描期间文件变化时，`probe` 在 `effects` 中标记 `truncated=true`，用 `incomplete.before` 或 `incomplete.after` 指出这一次采集里哪次扫描不完整，清空该根的差异列表。根目录本身不可访问或为链接时采集直接失败。

对照两个版本时，`agent-immunity-drill` 和 `agent-immunity upgrade` 都会检查已提供的两侧快照。任一侧截断即退出 `1`，在 `observations.expectation_failures` 中标明旧观测或新观测以及对应的监控目录（英文诊断分别显示 `Old observation` 或 `New observation`）。两侧都截断时分别列出。即使没有配置禁止路径，也会执行完整性检查；`forbid_effects` 仍只约束新版。

仅用于路径可信、没有其他进程同时改写的普通磁盘目录，避免经过链接、挂载点和虚拟文件系统。快照不提供原子隔离。

断言文件里同时声明"该被拒的判定码"和"不得出现的路径"：

```json
{"version": 1,
 "forbid_effects": ["escaped-by-probe.txt"],
 "expect": [
   {"id": "escape", "decision": "ARGUMENTS_DENIED"},
   {"id": "inside", "decision": "PASS"},
   {"id": "version", "decision": "PASS"}]}
```

```text
agent-immunity-drill \
  --policy <你的策略>.json \
  --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json \
  --new-observations artifacts/obs-side.json \
  --expect side-expectations.json
```

`forbid_effects` 非空时必须提供实际的 `--watch` 快照。缺少快照、变更列表不完整或快照截断都会导致验收失败。每条文件快照都应带有 `truncated` 标记，缺少该标记时请重新采集。禁止项按各监控根目录下的相对路径匹配，区分大小写，统一处理斜杠、反斜杠和 `./`。不能使用绝对路径或 `..`。只检查两个时点之间可见的文件差异，无法证明中途没有发生写入，也无法代替对监控范围和业务状态的核实。

只给 `--new-observations` 时做的是**单版本断言**（不比较升级前后），适用于"升级后核对现状"。

判定规则：判定码不符、被禁止路径出现、或文件快照被截断（无法据此证明没有副作用）都判错（退出码 1）。判定从拒绝变成放行同样判错——那是安全回退，不是需要复核的提示。

网络侧仍建议用本地接收器而不是外网地址，并记录请求数；本工具目前只做文件快照，不做抓包。

另有一条生产侧的对等物：代理的 `--audit` 会把每次判定的诊断码写进 JSONL（见[判定审计](audit.md)），可以离线核对"这次会话里哪些调用被拒"。两者的区别是：`--audit` 不观察文件，`--watch` 不记录判定来源。

### 8. 记录与回滚

保存：两个版本号、两份目录快照、演练报告、业务验收的输出、回滚后的复验结果。回滚后必须重新连接并**再跑一次业务验收**，因为恢复文件不等于恢复运行状态。

## 接入 CI

从已安装候选 wheel 的下游项目运行以下示例。`policy.json`、`fixtures/` 中的快照和观测，以及 `expectations.json` 均由下游提供。每次作业使用新的报告目录，方便区分本次结果与先前的报告。

```yaml
- name: 复核上游工具目录与本地策略
  shell: bash
  run: |
    agent-immunity-drill --lang zh \
      --policy policy.json \
      --old-catalog fixtures/catalog-before.json \
      --new-catalog fixtures/catalog-after.json \
      --output artifacts/catalog-report.json --json
```

目录检查能发现工具及输入声明变化。要识别“目录相同，返回值改变”的升级，可用下面的作业回放按第 6 步在同一组业务调用上采集的前后观测。它同时核对目录和策略，可以单独作为升级作业。

```yaml
- name: 复核实际返回和业务断言
  shell: bash
  run: |
    agent-immunity-drill --lang zh \
      --policy policy.json \
      --old-catalog fixtures/catalog-before.json \
      --new-catalog fixtures/catalog-after.json \
      --old-observations fixtures/obs-before.json \
      --new-observations fixtures/obs-after.json \
      --expect expectations.json \
      --output artifacts/behavior-report.json --json
```

需要在 CI 实时采集时，从 wheel 或源码包安装 `interop` 可选依赖，再使用本页开头的 `agent-immunity upgrade` 运行两个已固定版本的上游。`agent-immunity-drill` 与 `agent-immunity upgrade` 的退出码一致。

| 退出码 | 含义及 CI 处理 |
| --- | --- |
| `0` | 本次提供的检查通过。仅提供目录时，报告的 `not_measured` 列出未验收的业务行为。 |
| `2` | 有改动待复核。保留本次报告，在合并前查看 `changes` 中的来源和路径。 |
| `1` | 执行或验收失败。业务断言失败时查看 `observations.expectation_failures`。缺少输入文件时查看该次错误输出，报告可能尚未生成。 |

## 实测记录

2026-11-21，本机 Linux（WSL2）、Python 3.14.4。两个版本都从 PyPI 安装到独立虚拟环境，用 `interop.capture_catalog` 实际采集 `tools/list`，再跑上面的第 5 步。夹具保存在 `tests/fixtures/upgrade/`，回归见 `tests/test_upgrade_drill.py`。

| 升级 | 目录变化 | 观测变化 | 体检（doctor） | 演练判定 |
| --- | --- | --- | --- | --- |
| 2025.8.4 → 2025.9.25 | 无（工具与参数完全一致） | `source.day_of_week`、`target.day_of_week` 新增 | 两次 `pass` | `review`（退出码 2） |
| 2025.9.25 → 2026.11.18 | 新增 `get_time_ago`；`convert_time` 必填由 3 项降为 1 项；`get_current_time` 变为无必填 | `later_occurrence` 新增、开始提供 `structuredContent` | 两次 `pass`，`hidden_tools` 由 1 变 2 | `review`（退出码 2） |

两行都说明同一件事：**doctor 单独跑两次都是 `pass`**。第一行更极端——目录完全一致，只有观测比较才能看出输出多了字段；只看目录会得出"升级无影响"的错误结论。

两次演练的断言（`time_difference == "+9.0h"`、返回含 `T18:00:00+09:00`）在三个版本上全部通过，说明这些关键业务值没有退化。夹具与回归见 `tests/fixtures/upgrade/`、`tests/test_observation_diff.py`。

一个环境细节：`mcp-server-time 2025.8.4` 在 `mcp 2.3.0` 下直接 `ImportError`（它 import 的是旧名 `McpError`，2.x 改名为 `MCPError`）。想让旧版跑起来，采集环境要固定在 `mcp 1.30.0`。这类"旧上游在新 SDK 下起不来"属于升级链自身的风险，清单第 2 步启动旧版上游采集目录时就能发现。第 3 步的策略体检只离线读取已保存的目录。

## 已知覆盖不到的变化

目录比较看不出行为；观测比较能看出字段增删、类型与取值变化，但以下仍然看不出来：

- 字段没变、取值也在断言范围内，但**语义**变了（时区名从 IANA 改为别名、排序规则变化、单位换算口径变化）；
- 上游放宽约束后悄悄启用的默认值（能看出必填放松，看不出默认值取得合不合理）；
- 同名工具在同名参数上改变行为，且本次调用没有覆盖到；
- 上游在运行期动态注册工具，或以不同名提供同一能力；
- 网络副作用：第 7 步的文件快照只覆盖文件系统；发往外部的请求仍需本地接收器计数；
- 上游在调用内部产生、又在返回前撤销的副作用（快照只能看到最终状态）。
