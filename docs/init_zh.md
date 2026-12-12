# 从工具目录生成第一份策略

[English](init.md)

`agent-immunity init` 可以省去手抄工具名、字段类型和必填项的步骤。它只读取本地快照，不启动工具，也不访问网络。**默认草稿中每个工具的权限都是空列表，代理无法加载。** 可以手工编辑草稿，也可以在生成时用 `--interactive` 逐项授权。

## 只开放示例中的文件读取

安装本项目后，从匹配版本的源码仓库根目录执行以下命令。安装包提供命令入口，`examples/` 中的样例来自源码仓库。命令行默认显示英文，本页示例把 `--lang zh` 放在子命令或选项之前以显示中文。使用已保存的[工具目录](../examples/catalog.json)生成和检查策略，无需安装 MCP SDK。

```sh
agent-immunity --lang zh init --catalog examples/catalog.json --tool read_file --output examples/draft.json
```

直接在源码目录运行时，可将 `agent-immunity` 替换为 `python -X utf8 -m agent_immunity.cli`，将下文的 `agent-immunity-check` 替换为 `python -X utf8 -m agent_immunity.doctor`。

目录里还有写文件和执行 Python 版本查询两个工具。它们没有被选中，草稿只包含 `read_file`。要选多个工具，可以重复使用 `--tool` 并给出不同的完整名称。省略时处理全部工具。

先核对[示例上游实现](../examples/local_tools.py)。`read_file` 从 `path` 读取文件。将生成的 `examples/draft.json` 编辑为下列内容，限定读取目录为已有的 `examples/workspace`，并保留结果来源标记。

```json
{
  "version": 1,
  "workspace": "workspace",
  "tools": {
    "read_file": {
      "capabilities": ["read"],
      "output_untrusted": true,
      "parameters": {"path": "string"},
      "required": ["path"],
      "path_fields": ["path"],
      "roots": ["."]
    }
  }
}
```

`workspace` 相对策略文件所在目录解析，初始值为 `"."`。`roots` 则相对 `workspace` 解析。不要将策略放在工具能写入的目录内。

```sh
agent-immunity-check --lang zh --policy examples/draft.json --catalog examples/catalog.json --json
```

预期 `status` 为 `pass`，`registered_tools` 为 1，`hidden_tools` 为 2。编辑前运行同一命令会得到 `POLICY_INVALID`，因为草稿尚未授权。体检只核对声明，实际部署前还应[验证调用和副作用](upgrade-checklist_zh.md)。

## 交互式生成同一份只读策略

核实上游行为后，可以直接运行以下命令，跳过手工编辑草稿的步骤。请在受信目录中指定新文件，命令不会覆盖已有文件。

```sh
agent-immunity --lang zh init --interactive --catalog examples/catalog.json --tool read_file --output examples/interactive-read.json
```

依次输入以下五行，每行按一次回车。

```text
workspace
read
path
.
YES
```

第一行指定工作区，相对输出文件所在目录解析，留空默认为 `.`。本例的 `workspace` 指向 `examples/workspace`。随后按名称排序逐个询问所选工具的能力。留空跳过当前工具，多种能力用逗号分隔。

| 能力 | 接下来按顺序输入的内容 |
| --- | --- |
| `read` 或 `write` | `path_fields` 的参数名，多个用逗号分隔。再为 `roots` 输入一个目录，本例的 `.` 表示整个工作区 |
| `network` | `url_fields` 的参数名，多个用逗号分隔。再输入一个允许的 origin，如 `https://api.example.org` |
| `execute` | 一个完整的 JSON 参数对象，作为唯一允许的参数组合 |

执行参数会明文保存在策略文件中，请勿输入凭证。请将策略放在工具不可读写的受信目录。生成的策略不限制调用顺序，也不会自动识别未声明的行为。

最后核对授权，仅输入大写 `YES` 才会保存。此确认词在两种界面语言中相同。配置无效时需重新运行。如果用管道提供输入，请确保数据来自可信来源，按名称排序核对工具与每一行输入，并使用 UTF-8 编码。保存后可离线核对。

```sh
agent-immunity-check --lang zh --policy examples/interactive-read.json --catalog examples/catalog.json --json
```

交互提示和离线检查都无法验证工具的真实行为。部署前请审查生成的策略，并只连接已核实、可信的上游。

## 换成自己的上游

已有完整快照时直接使用。没有快照时可按[采集说明](doctor_zh.md#核对上游工具目录)使用 `agent-immunity-capture`。采集会启动上游进程，仅对已经核实的程序执行。生成草稿时请指定受信目录下的全新文件。

| 核实的实际行为 | 需要补充的设置 |
| --- | --- |
| 读写文件 | 声明 `read` 或 `write`，将对应必填字符串列入 `path_fields`，限定 `roots` |
| 发送网络请求 | 声明 `network`，将对应必填字符串列入 `url_fields`，限定 `origins` |
| 执行命令 | 声明 `execute`，在 `allowed_arguments` 中逐项列出允许的完整参数对象 |
| 仅计算 | 只有确认没有上述行为时才使用 `compute` |

具有多种行为时需同时声明。不要根据工具名、描述或上游提供的只读提示猜测能力。`output_untrusted` 只标记来源，无法隔离上游进程。详见[安全边界](../SECURITY.md)。

## 输入和失败处理

- 输入是完整的 `tools/list` 结果对象，顶层包含 `tools` 数组，使用 UTF-8 JSON，最大 4 MiB。所有工具均需名称唯一、输入为对象，不能含分页游标或重复 JSON 键。
- 对选中的工具，只提取顶层的 `string`、`integer`、`number`、`boolean`、`object` 和 `array` 单一类型。缺少 `required` 时明确写入空数组。描述、默认值和示例不进入草稿。即使上游允许额外参数，本地仍拒绝未声明的字段。
- 枚举、范围、嵌套约束、引用和联合类型无法完整表达。遇到这些情况会停止整次生成。可用 `--tool` 选择其他工具，或手工配置并核实剩余约束。诊断中的工具和字段序号按所选名称排序，从 1 开始。
- 草稿最大 1 MiB。输出目录须已存在，目标文件须不存在。Windows 使用同目录改名，其他系统要求文件系统支持硬链接。成功退出码为 0，读取、转换或写入失败为 1，命令行用法错误为 2。

## 保护专用凭证工具的文本结果

若已核实某工具每次都返回单独的令牌，可在生成草稿或交互授权时显式指定来源。假设本地快照含 `read_token` 工具，可运行以下命令。

```sh
agent-immunity --lang zh init --catalog catalog.json --tool read_token --sensitive-text read_token --output token-draft.json
```

`--sensitive-text` 只为该工具写入 `"sensitive_text": true`，不授予任何能力。可重复指定不同工具，每个名称必须精确匹配选中的工具。交互模式下跳过已标记工具会取消保存。确认前请检查该工具的所有文本输出，包括错误消息。通用文档读取器可能返回短词或长篇正文，导致误拦截或关闭会话。详见[文本来源与限制](architecture.md#track-text-from-a-dedicated-credential-source)。
