<a name="从工具目录生成第一份策略"></a>

# Create a policy from a tool catalog

[简体中文](init_zh.md)

`agent-immunity init` reads a local snapshot and copies tool names, parameter types and required fields into a policy draft. It runs offline. **Each tool starts with an empty capability list.** The proxy requires an authorized policy. Review the upstream implementation and either edit the draft or use `--interactive` to grant access.

<a name="只开放示例中的文件读取"></a>

## Authorize the sample file reader

Run the commands below from the repository root with the project installed. The [sample catalog](../examples/catalog.json), upstream script and workspace come from the matching source checkout. Generating and checking a policy from this saved catalog uses only the standard library. To use the source directly, replace `agent-immunity` with `python -X utf8 -m agent_immunity.cli` and `agent-immunity-check` with `python -X utf8 -m agent_immunity.doctor`.

```sh
agent-immunity init --catalog examples/catalog.json --tool read_file --output examples/draft.json
```

The catalog has three tools. Selecting `read_file` leaves the file writer and Python version tool out of the draft. Repeat `--tool` with distinct, exact names to select more tools. Omitting it selects every tool.

Review [the upstream implementation](../examples/local_tools.py). Its `read_file` reads the file named by `path`. Edit `examples/draft.json` to grant read access only within the existing `examples/workspace` directory. Keep the source marked untrusted.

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

The initial `workspace` value is `"."`. Relative workspaces resolve from the policy file's directory. Relative `roots` resolve from that workspace. Store the policy outside directories writable by the tool.

```sh
agent-immunity-check --policy examples/draft.json --catalog examples/catalog.json --json
```

The edited policy should return `status: "pass"`, `registered_tools: 1` and `hidden_tools: 2`. Running the same check before editing returns `POLICY_INVALID` because the draft lacks a capability grant. The checker compares declarations. Before deploying, [verify actual calls and side effects](upgrade-checklist.md).

<a name="交互式生成同一份只读策略"></a>

## Create the same policy interactively

After reviewing the upstream, run the following command as an alternative to hand-editing the draft. Choose a new output file in a trusted directory. An existing file will cause the command to stop.

```sh
agent-immunity init --interactive --catalog examples/catalog.json --tool read_file --output examples/interactive-read.json
```

Answer the prompts with the following five lines, pressing Enter after each line.

```text
workspace
read
path
.
YES
```

The first line selects the workspace relative to the output directory. Here it selects `examples/workspace`. A blank line uses `.`. For each selected tool, in name order, enter its verified capabilities separated by commas. A blank capability response skips the tool.

| Capability | Subsequent inputs in order |
| --- | --- |
| `read` or `write` | Enter the `path_fields` parameter names, separated by commas. Then enter one directory for `roots`. Here `.` means the entire workspace. |
| `network` | Enter the `url_fields` parameter names, separated by commas. Then enter one permitted origin, such as `https://api.example.org`. |
| `execute` | Enter one complete JSON argument object. This becomes the only permitted argument combination. |

Execution arguments are saved in plaintext. Keep credentials out of them and place the policy in a trusted directory outside the tools' read and write access. The generated policy does not constrain call order. The prompts cannot discover undeclared upstream behavior.

Review the grants and enter uppercase `YES` to save. If validation fails, run the command again. When piping answers, use trusted UTF-8 input and verify the order of tools and responses. English is the default prompt language. To request Chinese, put `--lang zh` before `init`. The confirmation remains `YES` in both languages.

```sh
agent-immunity-check --policy examples/interactive-read.json --catalog examples/catalog.json --json
```

Review the saved policy before connecting it to a trusted upstream.

<a name="换成自己的上游"></a>

## Use your own upstream

Start with a complete snapshot. If you need one, [capture the upstream catalog](doctor.md#capture-and-check-an-upstream-catalog). Capture starts the upstream process. Review the executable first and save the new draft under a trusted directory.

| Verified upstream behavior | Settings to supply |
| --- | --- |
| Reads or writes files | Declare `read` or `write`, add the relevant required string parameters to `path_fields`, and limit `roots`. |
| Sends network requests | Declare `network`, add the relevant required string parameters to `url_fields`, and limit `origins`. |
| Executes commands | Declare `execute` and list each complete permitted argument object in `allowed_arguments`. |
| Performs only computation | Use `compute` only after confirming the tool has none of the preceding behaviors. |

Declare every applicable capability. Verify behavior independently of tool names, descriptions and read-only hints supplied by the upstream. `output_untrusted` marks the source of a result. The upstream retains its operating-system permissions. [Security boundary](../SECURITY.md)

<a name="输入和失败处理"></a>

## Input requirements and failures

- Supply a complete UTF-8 JSON `tools/list` result up to 4 MiB, with a top-level `tools` array. Each tool needs a unique name and an object input schema. A pagination cursor or duplicate JSON keys make the input invalid.
- For selected tools, the generator supports one top-level parameter type from `string`, `integer`, `number`, `boolean`, `object` or `array`. Missing `required` becomes an explicit empty array. Descriptions, defaults and examples are omitted. The local policy rejects undeclared parameters even if the upstream permits additional properties.
- Enums, ranges, nested constraints, references and unions cannot be fully represented. The command stops without emitting a partial draft. Select other tools with `--tool` or review the remaining constraints manually when writing a policy. Tool and field positions in diagnostics start at 1 and follow the sorted names.
- A draft is limited to 1 MiB. The output directory must exist, and the destination file must be new. Windows publishes the file with a same-directory rename. Other systems require hard-link support on that filesystem. Exit codes are `0` for success, `1` for read, conversion or write failure, and `2` for incorrect command usage.

<a name="保护专用凭证工具的文本结果"></a>

## Track text from a dedicated credential tool

If a verified tool returns a standalone token on every call, explicitly mark it as a source during draft generation or interactive authorization. For example, a local catalog with a `read_token` tool can be used as follows.

```sh
agent-immunity init --catalog catalog.json --tool read_token --sensitive-text read_token --output token-draft.json
```

`--sensitive-text` writes `"sensitive_text": true` for the selected tool. Capability grants are a separate decision. Repeat the option for distinct selected tool names. Skipping a marked tool in interactive mode cancels the save. Check all of the tool's text outputs, including error messages, before confirming. With a general document reader, short words can cause false denials and long documents can close the session when tracking limits are exceeded. [Text sources and limits (Chinese)](architecture.md#track-text-from-a-dedicated-credential-source)
