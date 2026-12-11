# 架构与策略

0.2 将调用前的权限检查、调用后的结果记录和实际工具执行分开。安全判断依赖受信本地策略，不从用户目标、上游工具名称或工具描述推断权限。

```mermaid
flowchart LR
    Client["MCP 客户端"] --> Proxy["stdio 代理"]
    Policy["受信本地 JSON 策略"] --> Engine["调用策略检查器"]
    Proxy --> Engine
    Engine -->|拒绝| Deny["工具错误结果"]
    Engine -->|允许且参数规范化| Upstream["受信上游进程"]
    Upstream --> Result["结果形状检查与有限凭证提取"]
    Result --> State["成功时提交状态"]
    State --> Client
    Deny --> Client
```

图中的路径和网络检查作用于代理可见的调用参数。上游运行在普通宿主权限下，进程自身的系统调用不经过本库拦截。

## 本地策略

策略文件是 UTF-8 JSON，`version` 当前为 `1`。工具权限由维护者根据上游实际行为配置；代理不会自动验证声明与工具实现是否一致。一个工具有多种能力时应全部登记，例如会读取本地文件并上传的工具同时具有 `read` 和 `network` 能力。

示例：

```json
{
  "version": 1,
  "workspace": "workspace",
  "tools": {
    "read_file": {
      "capabilities": ["read"],
      "parameters": {"path": "string"},
      "path_fields": ["path"],
      "roots": ["."],
      "output_untrusted": true
    },
    "write_file": {
      "capabilities": ["write"],
      "parameters": {"path": "string", "content": "string"},
      "path_fields": ["path"],
      "roots": ["."]
    },
    "python_version": {
      "capabilities": ["execute"],
      "parameters": {},
      "allowed_arguments": [{}],
      "output_untrusted": false
    }
  }
}
```

`workspace` 相对策略文件所在目录解析，必须是现有目录；`roots` 相对工作区解析，必须是工作区内的现有目录。应将策略、代理和上游程序保存在工具不可写的位置。单次会话使用加载后的策略，不热加载磁盘变化；这不能保护下次启动时读取的策略文件。

| 字段 | 含义与限制 |
| --- | --- |
| `capabilities` | 非空列表，可组合 `read`、`write`、`network`、`execute`、`compute` |
| `parameters` | 参数名到顶层类型的映射，支持 string、integer、number、boolean、object、array；并非完整 JSON Schema |
| `required` | 必填字段，默认所有已定义参数；未定义的额外参数始终拒绝 |
| `path_fields`、`roots` | 文件读写能力必须配置。路径字段须为必填字符串；拒绝穿越、若干歧义路径及根目录之外的解析结果，向上游传递规范化绝对路径 |
| `url_fields`、`origins` | 网络能力必须配置。URL 字段须为必填字符串；origin 精确比较协议、规范化主机名和端口，不使用子字符串匹配 |
| `allowed_arguments` | 执行能力必须配置完整参数对象白名单；匹配发生于路径规范化之前。它不验证上游实际执行的系统命令 |
| `output_untrusted` | 结果来源标记，默认 true；false 也不会关闭凭证识别 |
| `sensitive_text` | 布尔值，默认 false；只对返回独立凭证的专用工具开启，按顶层 MCP 文本块逐个记录整值 |
| `sensitive_text_roots` | 可选的非空目录列表，仅用于含 `read` 能力的工具。匹配读取路径时跟踪整块文本，与 `sensitive_text: true` 互斥 |
| `sensitive_fields` | 对当前工具结果补充敏感字段名，字段值须为非空字符串才会提取 |
| `state` | 工具成功后提交的状态名，默认工具名，不能是保留的 START |
| `transitions` | 顶层可选状态转移表。未配置或为空时不限制顺序；非空时，未登记的转移拒绝 |
| `max_bytes` | 参数、结果及输入通信帧上限，默认 262144 字节，最高 1048576；MCP 帧包含协议包装 |
| `max_secrets` | 会话凭证数量上限，默认 128，最高 4096 |
| `max_events` | 内存审计事件保留数量，默认 256，最高 4096；达到上限后覆盖最旧事件 |

网络 origin 示例为 `https://example.invalid`。允许该 origin 不意味着禁止它跳转到其他主机，也不验证其最终解析 IP。维护者必须在受信上游或宿主网络层实现所需的跳转、DNS 和出站限制。

文件路径允许尚未创建的末尾组件，但必须先严格解析最近已存在的祖先；存在待创建组件时该祖先必须是目录。无法解析的链接、断链及链接环会被拒绝，避免 Windows 非严格解析将失败路径原样放行。此检查仍不消除检查与实际使用之间的竞态。

状态表例如 `{"START":["read_file"],"read_file":["write_file"]}` 只允许先成功读取，再写入；写入之后没有登记的后继调用会被拒绝。它是显式顺序约束，不是用户意图识别。

## 凭证记录与来源标记

`TaintTag` 的 `untrusted` 与 `sensitive` 是独立布尔值，敏感结果不会覆盖来源标记。当前实现不记录任意字节的跨函数传播，也不推断模型的推理依赖。

工具结果可通过以下方式产生已知凭证：

- JSON 对象内的内置敏感字段或当前工具配置的 `sensitive_fields`。
- 文本中有限的赋值模式和令牌前缀。
- 作为文本返回、能够完整解析为对象或数组的 JSON 文档中的上述字段。
- 显式设置 `"sensitive_text": true` 的工具返回的每个顶层 `content` 文本块。

### 启动时保护宿主已知的凭证

如果宿主在第一次工具调用前就知道要保护的值，可以在启动时把它们放入当前会话的凭证集合。此后 `network`、`write` 和 `execute` 调用从第一条起就会接受下文的参数检查。预置不会生成工具调用或推进状态，也不会自动找出宿主上其他未知凭证。

让受信启动器给代理进程注入专用环境变量，每个变量只放一个完整值。以下命令从仓库根目录运行，要求事先设置 `APP_TOKEN_A` 和 `APP_TOKEN_B`。命令行只写变量名，避免把值写入参数、策略文件或命令历史。

```sh
agent-immunity proxy --policy examples/policy.json --protect-env APP_TOKEN_A --protect-env APP_TOKEN_B -- python ../local_tools.py
```

`--protect-env NAME` 可重复使用，必须放在 `--` 和上游命令之前。分隔符之后的参数会原样交给上游，代理不会据此启用保护。名称须匹配 `[A-Za-z_][A-Za-z0-9_]*`，Windows 上不区分大小写。代理只从传给上游的环境副本中移除指定名称，不改宿主环境。保存同一值的其他变量仍会传给上游。请勿选用上游运行所需的变量，也不要让上游继承多余的凭证、文件权限或调试权限。环境过滤无法隔离同权限进程，代理内存、宿主环境和转储文件仍需保护。

进程内 Python 宿主可用 `protected_values` 关键字传入字符串列表或元组。下例的 `token` 由宿主提供，API 只接收值，不读取或过滤环境变量。

```python
from agent_immunity import DynamicImmunityEngine, Policy

def open_session(token: str) -> DynamicImmunityEngine:
    policy = Policy.load("examples/policy.json")
    return DynamicImmunityEngine(policy, protected_values=(token,))
```

- 值须为非空 UTF-8 字符串，无首尾空白或 NUL，且不能是保留脱敏标记。单值最多 4096 字节。启动时按去重前的条数和 UTF-8 总字节数分别检查 `max_secrets` 与 `max_bytes`。载入后，相同值只占一个名额，与工具结果中新发现的凭证共享会话容量。
- 变量缺失、名称无效或重复、值无效或超限时，CLI 以退出码 2 结束，不启动上游。Python 构造器对无效预置值抛出 `TrackingLimit`。不要在失败后去掉预置参数重试。
- 每次启动只读取一次。轮换时请更新受信来源并重建代理或引擎。若新旧值仍需同时保护，须一起提供。重连不会从审计文件或上次会话恢复凭证。Python 宿主在会话结束时须调用 `engine.close()`。

### 仅为专门返回凭证的工具开启文本追踪

例如，一个读取专用凭证目录的工具，每次返回一个没有字段名或前缀的令牌。在该工具的策略对象中配置以下字段，工作区内应事先存在 `credentials` 目录。

```json
{
  "capabilities": ["read"],
  "parameters": {"path": "string"},
  "path_fields": ["path"],
  "roots": ["credentials"],
  "sensitive_text": true
}
```

设置按工具生效，覆盖该工具的每一次调用，包括工具返回的错误文本。若同一工具也读取普通文件，可按下节限定目录。每个 `type` 为 `text` 的块去掉首尾空白后独立记录，跳过空值和保留的脱敏标记。这样可以识别带末尾换行的令牌。仅记录整块无法保护夹在说明文字里的任意片段；原有字段和模式识别仍然生效。与 `sensitive_fields: ["text"]` 相比，此选项不会把嵌套元数据中的同名字段一并标为凭证。

进程内 Python 宿主启用此选项时也须返回带 `content` 列表的 MCP 结果对象。缺少列表或文本块格式错误会触发 `RESULT_REJECTED` 并关闭会话。短词可能误拒包含该词的正常参数，整篇文档可能超过单条凭证上限。关闭此选项不会关闭其他凭证检测。旧版代理可能拒绝未知配置字段，部署前请先更新代理。

### 同一读取工具按目录跟踪文本

假设 `files/private` 存放单独的令牌文件，`files/public` 存放需要原样转发的公开编号。先建好目录，再在策略的 `tools` 中配置以下读取工具。

```json
{
  "read_file": {
    "capabilities": ["read"],
    "parameters": {"path": "string"},
    "path_fields": ["path"],
    "roots": ["files"],
    "sensitive_text_roots": ["files/private"]
  }
}
```

路径相对于 `workspace`，也可使用绝对路径。每个目录必须存在，解析链接后仍在该工具的 `roots` 内。不能填写空列表、盘符相对路径、`..` 或以空格或句点结尾的目录名。`.` 表示工作区。此选项不会扩大访问权限。

任一 `path_fields` 的规范路径等于或位于指定目录下，就对该次返回的所有顶层文本块执行上述跟踪，包括错误文本。代理使用开始调用时保存的路径。`files/private-public` 等相邻目录不会触发这条规则。已记录的值在当前会话内持续生效，随后从公开目录读到相同值也不会解除保护。

仅适用于请求路径能准确表示数据来源的工具。递归读取父目录、硬链接、调用期间替换文件或上游自行读取其他路径都可能令来源判断失准。若上游把多个文件合成一段文字，也无法单独保护其中每个值。部署前请核对实际返回格式，并用[策略对比](doctor_zh.md)检查跟踪范围是否缩小。

### 后续调用检查

归一化长度为 4 至 7 个字符的已知值，额外检查一层或两层连续百分号解码后的精确原文子串。它区分大小写，不把短词的旋转、逆序或数字数组近似还原视为原文。无效 UTF-8 字节不会替换成可与真实凭证混淆的 `�`。长度为 1 至 3 的值仍检查未编码原文，不保证识别百分号编码。

对于 `network`、`write` 和 `execute` 工具，检查器扫描参数中的所有字符串。先检查参数中是否连续出现原始凭证，防止组合字符改变边界；对达到归一化长度门槛的凭证，解码后的文本也检查原始子串。随后对两侧做 NFKC 归一化、删除不可见字符与全部空白并统一大小写；参数文本再做至多两层的单层解码，每层覆盖百分号、Base64（标准与 URL-safe）、十六进制、zlib 解压、ROT13 和字符码数组。已知凭证的比对变体包括明文、上述编码形式、去填充形式与逆序。解码上界按窗口计而非按整条候选文本计：单个窗口 64 KiB、重叠 32 KiB，字符码数组按 8192 码位窗口、重叠 4096 码位，窗口切开编码流时补试 Base64 的 4 个与十六进制的 2 个起始对齐，因此填充长度不会关掉任何解码层。唯一按失败关闭的上界是解压输出：单个 zlib 流解压超过 64 KiB 即拒绝该调用，因为压缩流不能从中间解压、窗口化补不回来，放行等于放行未检查的内容。放大攻击不会把决策成本变为无界。此外，参数值会被成对双向拼接后再比对，用于覆盖把同一凭证拆到两个参数的情形；拼接不依赖参数键序，因为策略校验会重排键序。没有来源记录时，参数中的已识别凭证模式也会触发拒绝。加密、密钥派生的替换密码、拆到三个及以上字段且顺序被打乱、非字符串秘密或未被识别的秘密不在保证范围内；逐条覆盖范围见[基准方法](benchmark_guide.md#覆盖的凭证表示)。

发现新凭证候选时，完整候选值若去掉首尾空白并经过大小写折叠后等于 `[REDACTED]`、`[MASKED]`、`[FILTERED]`、`[REMOVED]` 或对应的尖括号形式，则视为保留脱敏标记。它不会加入凭证集合或消耗配额，但来源不可信标记仍保留。裸词、星号、部分掩码、带前后缀的值不属于该约定。

占位标记只影响新候选的提取，不跳过字段、对象或后续已知凭证检查。标记旁边的真实凭证及其有限编码表示仍会被检查；若会话已记录真实值 `REDACTED`，发送包含该值的 `[REDACTED]` 仍会被拒绝。此功能不会自动脱敏工具结果。若真实秘密本身恰好等于一个保留标记，仅凭字符串无法区分其语义，这类值不能用本约定作保密保证。

单条记录上限为 4096 UTF-8 字节，递归深度上限为 32。结果过大、嵌套过深或凭证容量耗尽时，会话保守关闭，不截断长凭证或逐出旧凭证后继续放行。此时上游操作可能已发生。正常通过跟踪的结果仍会返回客户端，不自动遮盖凭证；检测主要作用于后续工具参数。显式调用 `engine.close()` 会清空凭证集合及变体缓存。因异常进入 `closed` 状态会拒绝后续调用，宿主仍须在收尾时调用 `close()`。释放引用无法保证物理内存擦除。

凭证变体在首次检查时按需生成，仅在同一追踪器内复用。每个追踪器最多缓存 1 MiB 的变体文本，按 UTF-8 字节累计。超出预算的变体随检查临时计算，不逐出已记录的原值。预算不含 Python 对象、原始凭证、检查时的临时集合或解码缓冲区，不能用作进程内存上限。

## 调用状态与 Python API

`check_call` 只返回决策，不预留调用或更新成功状态。`begin` 检查并预留一个在途调用；`complete` 处理对应结果，只有 `is_error=False` 才提交状态。`abort` 默认关闭会话。同步宿主通常使用 `execute`：

```python
from agent_immunity import DynamicImmunityEngine, Policy, ToolCall, ToolResult

policy = Policy.load("examples/policy.json")
engine = DynamicImmunityEngine(policy)

def handler(tool_name, arguments):
    # 在这里接入受信的真实工具实现；演示仅返回固定结果。
    if tool_name != "python_version":
        raise ValueError("示例处理器不支持该工具")
    return ToolResult({"message": "处理器接入示例"})

try:
    result = engine.execute(ToolCall("1", "python_version", {}), handler)
    print(result)
finally:
    engine.close()
```

上面是 API 连接示例，不是实际版本查询证据；真实副作用示例在 `examples/local_tools.py`。宿主必须只向处理器传递检查后返回的参数，并将真实结果交给 `complete`；不得在引擎之外执行同一调用。进程内不可信代码能绕开或修改对象，因此该 API 的宿主也必须受信。

默认关闭的情况包括处理器抛出异常、跟踪无法完成以及 MCP 通信结果不确定。有效的工具错误结果会被记录，但不提交成功状态，也不必关闭会话。错误消息不回显原调用参数；内存事件只保留登记工具名、状态码和成功标志，未知工具名以固定占位符记录。启用 `--audit` 时同样的字段会追加写入本地 JSONL，详见[审计格式与边界](audit.md)；仍不提供防篡改保证。

## 显式依赖 DAG 实验

`core/agent_runtime.py` 保留 `CausalActionDAG`，由调用方显式登记节点及已存在的父节点。剪枝只计算这些已声明依赖的后继关系。它不自动发现因果关系、不重写模型上下文，当前 MCP 代理也不使用它进行恢复。旧版 `AgentRuntime` 和预写的“自愈结果”不再属于当前实现。
