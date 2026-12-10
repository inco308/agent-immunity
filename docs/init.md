# 从工具目录生成第一份策略

`agent-immunity init` 可以省去手抄工具名、字段类型和必填项的步骤。它只读取本地快照，不启动工具，也不访问网络。**每个工具的权限都是空列表。** 代理会拒绝加载未完成的草稿。

## 只开放示例中的文件读取

从仓库根目录执行以下命令。示例使用已保存的 [工具目录](../examples/catalog.json)，无需安装 MCP SDK。已安装本项目时可直接使用命令行入口。

```sh
agent-immunity init --catalog examples/catalog.json --tool read_file --output examples/draft.json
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
agent-immunity-check --policy examples/draft.json --catalog examples/catalog.json --json
```

预期 `status` 为 `pass`，`registered_tools` 为 1，`hidden_tools` 为 2。编辑前运行同一命令会得到 `POLICY_INVALID`，因为草稿尚未授权。体检只核对声明，实际部署前还应[验证调用和副作用](upgrade-checklist.md)。

## 换成自己的上游

已有完整快照时直接使用。没有快照时可按[采集说明](doctor.md)使用 `agent-immunity-capture`。采集会启动上游进程，仅对已经核实的程序执行。生成草稿时请指定受信目录下的全新文件。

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
