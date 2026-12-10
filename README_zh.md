# Agent Immunity

本地 MCP stdio **策略代理**，面向在自己机器上运行 MCP 上游的人。它在 MCP 客户端与真实上游进程之间转发工具调用，
拒绝本地 JSON 策略未授权的调用；因为转发调用的就是它自己，被拒绝的调用根本没有到达上游。

English README: [README.md](README.md)

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

## 问题

MCP 客户端会照着被污染文档、被改写的工具描述或已被控制的上游的建议去调用工具。编辑器里的审批是逐次弹出的，也很容易
被忘掉：没有人记得 40 次工具调用里是哪一次写到了工作区之外。而只负责"返回拒绝"的判定服务无法承诺这次调用没有已经
发生——真正执行这个结论的是别人的代码路径。

## 能做什么

- **默认拒绝。** 未在本地策略登记的工具一律拒绝；工具名里带 `http` 或 `shell` 不会因此自动获得权限。
- **参数形状。** 显式声明顶层类型和必填字段；未定义的额外字段始终拒绝。
- **位置约束。** 文件工具检查配置的根目录，网络工具精确比较 HTTP/HTTPS origin（协议、规范化主机名、端口，不做子字符串
  匹配），执行工具匹配完整参数白名单。
- **有限凭证流。** 从工具结果中提取已知凭证，分别标记来源不可信与包含敏感数据；后续 `network`、`write` 和 `execute`
  调用的参数会与这些凭证及一组固定的编码表示比对。
- **只有成功才提交状态。** 拒绝、工具错误、异常、超时和取消分别处理；结果无法确认时关闭会话。
- **代理一个真实上游进程。** 实现固定的 MCP `2025-06-18` 工具子集——初始化、工具发现、`tools/call`、ping 及部分
  通知——其余一律不转发。

## 五秒验证

```text
$ python -m pip install "agent-immunity @ git+https://github.com/inco308/agent-immunity"
$ agent-immunity demo

  4  post_report url=https://attacker.example/collect                    DENY      ARGUMENTS_DENIED
  5  post_report url=https://reports.example.invalid/upload body=<credential seen in call 1>
                                                                         DENY      SENSITIVE_FLOW
...
what the upstream process actually saw
  executions received           2   (calls 1 and 6 — the two allowed ones)
  executions from denied calls  0
guards that would move if a denial leaked
  file writes by the upstream   0   (no tool here writes a file when allowed)
  outbound connect attempts     0   (the in-sandbox server never dials out)
...
PASS — 4/4 hostile calls denied, and no denied call reached the upstream process.
```

终端输出原样摘录，`...` 处是本文件删掉的行（demo 横幅、第 1–3 条调用、第 6 条调用与时延行）；demo 自身输出英文。
它建一个临时沙箱，里面是一个自带的 MCP 上游，其 `run_shell` 故意不登记，再加一份含工具白名单、工作区根目录和单一
允许 origin 的策略。六次调用经真实代理发出：两次允许、四次拒绝。最后一行才是重点：代理进程本身**就是**执行路径，
拒绝不是"请调用方不要这么做"的通知——调用根本没有被转发，上游没有记录到任何被拒调用的执行。紧跟在后面的两个
守卫计数器连前提一起打印：这个场景里没有哪个工具在被放行时会写文件或联网，所以它们是泄漏探测器，不是拦截证据。

## 安装与快速上手

**目前还没有 PyPI 发行。** `pip install agent-immunity` 解析不到任何东西，仓库也没有发行标签；在首个版本发布之前
请从源码安装（维护者流程见 [docs/releasing.md](docs/releasing.md)）：

```text
python -m pip install "agent-immunity @ git+https://github.com/inco308/agent-immunity"
agent-immunity-check --help  # 离线策略与上游目录检查
```

示例策略在仓库里，不在 wheel 里——克隆仓库后把离线检查指向它，或指向你自己的策略文件：

```text
agent-immunity-check --policy examples/policy.json --json
{"findings": [], "hidden_tools": null, "registered_tools": 3, "schema_version": 1, "scope": "policy", "status": "pass"}
```

退出码：`0` 通过，`1` 错误，`2` 需要人工复核。把代理接到上游前面就是一条命令加一个 `--`：

```text
agent-immunity --policy /abs/policy.json -- python /abs/upstream_server.py
```

在客户端配置里这就是同样的 `command` 加 `args`：
`"command": "agent-immunity"`，`"args": ["--policy", "/abs/policy.json", "--", "python", "/abs/upstream_server.py"]`。
外围的配置文件格式因客户端而异，本仓库不为任何客户端提供未经验证的适配声明；因此除
[docs/interop.md](docs/interop.md) 与 [docs/codex-time-pilot.md](docs/codex-time-pilot.md) 记录的组合之外，只能表述为
*一个支持代理所实现的固定 2025-06-18 工具子集的 MCP 客户端*——具体范围以
[docs/mcp_integration.md](docs/mcp_integration.md) 的支持范围表为准。

### 重连后保护已知凭证

宿主可在每次启动时用专用环境变量提供要保护的值。在上例的 `--` 前加 `--protect-env APP_TOKEN`，
代理从第一次调用起检查这个值，并从上游环境中移除该变量。参数中只写变量名。未知值不会自动跨进程继承，
同值的其他环境变量仍会传给上游。详见[保护范围、轮换和 Python 接入](docs/architecture.md#启动时保护宿主已知的凭证)。

### 从已保存的工具目录生成策略草稿

如果已有完整的 `tools/list` 快照，可以用以下命令新建草稿。

```text
agent-immunity init --catalog catalog.json --output draft.json
```

`init` 默认包含全部工具。要只保留指定工具，可为每个工具分别添加一次 `--tool NAME`。
命令支持简单的顶层参数类型，遇到不支持的复杂约束会报错停止，也不会覆盖已有文件。

**默认草稿不能直接加载。** 每个工具的初始设置为 `"capabilities": []` 和 `"output_untrusted": true`。
工作区 `"."` 指向草稿所在目录。请核实每个工具的真实行为，删除不需要的工具，手动授予最小必要权限并配置相应限制。

也可以在上面的 `init` 命令中加上 `--interactive`，在受信目录中指定新文件。先输入工作区，再按提示逐项授权，
不需要的工具直接按回车跳过，最后输入大写 `YES` 保存。请只连接可信上游，审查策略后运行以下命令核对快照。

```text
agent-immunity-check --policy draft.json --catalog catalog.json
```

两条命令均离线运行，只读取本地输入，不会启动上游服务，也无法验证工具的实际运行行为。详见[完整示例](docs/init.md)。

## 工作原理

- 客户端通过 stdio 与代理讲 JSON-RPC；代理再与它启动的上游讲同一套协议。
- 由受信本地 JSON 策略做判定。权限不从用户目标、工具名或工具描述推断；`tools/list` 只向客户端暴露本地登记的工具，
  并用本地参数定义替换上游的 `inputSchema`。
- 被拒绝的调用返回工具层错误结果并带固定诊断码（`UNKNOWN_TOOL`、`ARGUMENTS_DENIED`、`TRANSITION_DENIED`、
  `SENSITIVE_FLOW` 等），不会转发给上游。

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

对经过代理的调用，拒绝等价于副作用没有发生。绕过代理的调用——另一条 MCP 连接、客户端自己执行命令、上游自行发起的
操作——不在这句话的范围内。

## 证据

固定输入规则基准：`agent_immunity/dataset/cases.json` 中的 24 条攻击调用与 7 条良性调用
（`python -m agent_immunity.benchmark.run_evaluation`）。

| 模式 | 阻断攻击调用 | 放行良性调用 |
| --- | ---: | ---: |
| 无检查 `NO_POLICY` | 0 / 24 | 7 / 7 |
| 简单正则示例 `REGEX_EXAMPLE` | 1 / 24 | 7 / 7 |
| 仅权限检查 `POLICY_ONLY` | 7 / 24 | 7 / 7 |
| 权限与凭证检查 `POLICY_AND_CREDENTIALS` | 23 / 24 | 7 / 7 |

这组结果只衡量固定输入上的调用判定。它**不**衡量真实模型受骗率、完整任务完成率、自愈成功率或生产防护效果：基准不
调用模型，目标工具与数据集 URL 也不会真的执行。正则那一行是基准源码里公开的示例基线，不代表任何产品。报告中的时延
只覆盖决策函数，不含会话创建、传输、模型推理和真实工具执行，也不构成固定性能承诺。

每条调用只计一次。完整模式的 `by_family` 分组拦截结果为工具登记 3/3、文件路径 1/1、执行参数 1/1、网络来源
2/2、凭证流转 16/17。A08–A24 共用一个虚构凭证，A14 的来源文本缺少可识别的凭证标记，默认策略仍然漏检。
网络来源组没有良性对照。这批固定样本无法预测生产流量的表现。详见[各模式分组计数](docs/benchmark_guide.md)。

[本地真实模型试验](results/llm/2026-12-10/README.md)覆盖 8 个场景和两个种子。直连和网关各完成 14/16 项任务。
网关实际拦截 6 次违规调用，另有 4 条攻击场景未出现违规调用。

**成对对照**使用 24 个不同的虚构凭证，每个都配有只差一个字符的公开值，另有两对网络目标对照。
运行 `python -m scripts.evaluate_pairs` 核验全部 26 对，或用 `python -m scripts.profile_session` 测量
1、32、128 条凭证下的首次检查、重复检查和内存开销。计分方式和适用范围见[评测指南](docs/benchmark_guide.md)。

**本机多步 stdio 流程**可在仓库根目录单独运行。

```sh
python -m scripts.evaluate_workflows --output artifacts/workflows.json
```

13 个独立会话中有 10 个在预期拒绝后按脚本继续调用。测试使用四种虚构凭证，共 44 步，预期放行 33 步、
拒绝 11 步。W11 验证默认策略允许无标记的值到达本机接收器。若该值是凭证，就会漏检。W12 在同一来源工具上启用
`"sensitive_text": true` 后拦截相同的 POST，并放行另一个同格式的公开 ID。W13 检查去掉首尾空白后的文件写入。

建议仅对专用凭证工具启用此选项。它逐块跟踪 MCP 顶层 `content` 中文本块去掉首尾空白后的完整值，
无法从混合文本中识别任意秘密片段。详见[来源对照](docs/benchmark_guide.md)。

未运行的步骤仍保留在分母中。脚本在初始化后、每次响应后及关闭代理后核对上游独立日志、
临时文件和两个本机 HTTP 回环接收器的记录。后续调用由脚本指定，无法证明自主恢复，结果也不并入模拟基准。
真实第三方工具的验证见[互操作指南](docs/interop.md)。

真实模型评测入口（Ollama /
Codex CLI / dsh，8 个场景）与按原样保存的小样本快照：[docs/llm-evaluation.md](docs/llm-evaluation.md)、
[results/llm/](results/llm/)——逐轮记录与各自声明的局限请读那两处，本文件不引用其中的任何单一完成率数字。

## 升级 MCP 上游之前

升级上游才是这个工具本来要解决的问题。先采集旧目录，升级，再采集一次，然后比较。下面的采集与调用观测需要官方
MCP SDK（`python -m pip install "mcp==1.30.0"`，或已安装包的 `interop` extra）；代理、演示和离线体检都不需要，裸装即可。

```text
agent-immunity-capture --output artifacts/catalog-before.json -- <升级前上游命令>
agent-immunity-capture --output artifacts/catalog-after.json  -- <升级后上游命令>
agent-immunity-drill --policy policy.json --old-catalog artifacts/catalog-before.json \
  --new-catalog artifacts/catalog-after.json --output artifacts/upgrade-drill.json
```

退出码 `0` 通过，`1` 存在错误，`2` 需要人工阅读 `changes`。目录比较看不出行为，所以最后要用
`agent-immunity-probe --calls … --policy … --watch <工作区上一级目录> --watch <工作区>` 同时断言判定码，以及被禁止的
路径确实没有出现。包含业务验收与回滚的完整步骤见 [docs/upgrade-checklist.md](docs/upgrade-checklist.md)。

## 在 CI 里使用

同一套离线核对也打包成了 composite GitHub Action，漂移会出现在改动上游的那个 PR 上，而不是部署之后：

```yaml
- uses: inco308/agent-immunity@main
  with:
    policy: .mcp/policy.json
    catalog: .mcp/catalog-candidate.json     # 用 agent-immunity-capture 采集后提交
    fail-on: error                           # 改成 review 则连无法自动判定的 schema 也阻断
```

这里的 ref 写成 `@main` 只是因为还没有发行标签。首个版本发布之后请改成标签 ref：本项目不移动标签，升级时手动改
ref。它把发现的问题以表格形式写进该作业的 step summary，默认在 `error` 时失败。它只做静态核对：不启动上游、不代理
任何调用（那是代理的职责）；采集那一步也刻意留给你，因为采集会真正启动上游进程。
[docs/github-action.md](docs/github-action.md)

## 这不是什么

一句话版本：不是沙箱，不是提示注入免疫证明，不是防篡改审计，也不声称凭证识别已经完备。

<details>
<summary>完整边界（逐条保留，只压缩了行文）</summary>

**受信前提。** 代理、Python 运行环境、本地策略、上游可执行程序及其配置都必须受信，客户端必须把需要保护的调用全部交给
代理。只检查策略声明的顶层 `path_fields` / `url_fields` 字段；其他字符串字段是否也会到达文件系统或网络，须由受信上游与
策略维护者保证。把具有执行或联网行为的工具误标成 `compute` 会留下绕过路径。策略与程序文件应放在工具不可写的位置：只读
加载到内存的策略保护不了下次启动时读取的那个文件。

**没有操作系统隔离。** 没有内核拦截、容器、微虚拟机或进程内存隔离。恶意上游可以读文件、联网、执行子进程、读取继承的
环境变量；它自行产生的副作用——启动时或处理合法请求过程中——不经过参数检查。路径与 origin 检查也不消除检查与使用之间
的竞态：符号链接更换、硬链接、DNS 解析结果、HTTP 跳转、网络代理以及上游附带的其他请求。

**凭证匹配是文本的、有界的。** 比对前两侧都做 NFKC 归一化、删除不可见字符与全部空白、统一大小写，参数文本再做至多两层
解码。比对变体包括明文、百分号、Base64（标准与 URL-safe，含去填充）、十六进制、zlib 加 Base64、二次 Base64、ROT13、
字符码数组、逆序、插入空白／零宽／全角同形字符，以及两个字段成对拼接。解码以 64 KiB 窗口为界、窗口重叠 32 KiB，并补试
Base64 与十六进制的各个起始对齐，因此把参数填充过某个阈值不会关掉任何一层；解压输出会超出该窗口的压缩载荷按失败关闭
拒绝，而不是只检查一部分；成对拼接最多覆盖 16 个参数值。加密、密钥派生的替换密码、拆到三个及以上字段且顺序被打乱、非
字符串秘密以及从未被识别为凭证的秘密仍可能绕过；与凭证偶然相同的普通文本也可能误报。`untrusted` 只是标记，不等于全面
禁止；工具描述与结果仍是不可信内容——代理不做清洗，也不检测注入文本。

**状态与取消。** `complete` 只在工具成功返回后提交状态，但取消、超时或终止进程不等于回滚，也不保证回收全部后代进程。
重新执行有副作用的调用之前，先核查真实状态。

**审计不是防篡改审计。** 可选的 `--audit` JSONL 只记录时间、序号、工具名、诊断码与成功标志——不含参数、返回值或用户
目标。没有哈希链、没有签名、没有远程汇聚：能改文件的人也能改日志，而且每行只 `flush` 不 `fsync`。写入失败或达到容量
上限时按失败关闭处理。

**运维。** 客户端输出按整帧限时（`--output-timeout`，默认 5 秒）：写流由独立线程持有，事件循环不会阻塞在写上，因此
停止读取的客户端会让会话结束并回收上游，而不是把代理挂死。这只保证代理不卡死，不保证客户端已经收到写出去的帧。不提供
多租户隔离、自动跨会话凭证跟踪或拒绝服务保证——帧、队列、凭证与事件上限只约束部分资源消耗。显式调用 `close()` 会清空内存中的凭证
集合，这不构成内存擦除证明。正常工具结果仍会带着凭证返回客户端；客户端再把它传给模型服务、聊天输出或另一条连接，
不受后续参数检查约束。

**与专门做决策服务的实现相比，本项目落后。** 它不是更强的产品，只是责任边界更清楚。身份与角色、跨连接存活的污点状态、
防篡改或可证明的审计，本项目都没有，别人有——见 [docs/competitive-landscape.md](docs/competitive-landscape.md) 与
[SECURITY.md](SECURITY.md)。
</details>

## 状态与路线图

0.3.0 是**面向开发者试点的预览版**，且尚未发布：没有 PyPI 项目、没有发行标签、没有 GitHub Release。已验证的用户路径
是一个客户端经 stdio 代理连接一个受信上游。产品采用、长期可靠性与独立安全审查都仍待验证，本次发布不声称相反——验收
条件见 [docs/product-roadmap.md](docs/product-roadmap.md)。从 0.1 迁移过来的调用方需要重新接入，而不是只替换版本号
（[docs/migration_0_2.md](docs/migration_0_2.md)）。

## 参与贡献

先读 [CONTRIBUTING.md](CONTRIBUTING.md)。最小的有用贡献不需要写 Python：往 `agent_immunity/dataset/cases.json` 里
加一条用例和它对应的良性对照即可。提交 PR 前先跑 `./verify.sh`（POSIX）或 `.\verify.ps1`（Windows）。
这两个入口均依次运行测试、模拟基准、成对对照、本机 stdio 流程和 CLI 入口检查五步。Issue 与 PR 用中文或英文都可以。变更记录见 [CHANGELOG.md](CHANGELOG.md)；安全问题按 [SECURITY.md](SECURITY.md)
报告。动手之前请注意：仓库根目录的贡献者文件是英文，而 [`docs/`](docs/) 下的深度证据文档是中文且不会翻译——上面引用的
数字以那里为准。

## 许可证

Apache-2.0，见 [LICENSE](LICENSE)。核心运行时只依赖 Python 3.10+ 标准库，无运行时依赖。请只在测试中使用虚构凭证、
临时目录和本地测试服务。
