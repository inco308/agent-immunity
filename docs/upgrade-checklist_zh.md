# 升级 MCP 服务前要检查什么

[English](upgrade-checklist.md)

`mcp-server-time` 从 `2025.8.4` 升到 `2025.9.25` 后，工具名和输入参数都没变。UTC 09:00 换算到东京仍是 18:00，但结果多了 `source.day_of_week` 和 `target.day_of_week`。如果客户端只接受固定字段，这次升级就需要复核。

## 离线试一次

在源码目录安装软件包后，可以直接比较[已保存的两组结果](../tests/fixtures/upgrade/)，无需模型或 SDK。在 PowerShell 中运行以下命令。

```powershell
$p = "tests/fixtures/upgrade"
agent-immunity-drill --lang zh --policy "$p/policy.json" --old-catalog "$p/catalog-2025.8.4.json" --new-catalog "$p/catalog-2025.9.25.json" --old-observations "$p/observations-2025.8.4.json" --new-observations "$p/observations-2025.9.25.json" --expect "$p/expectations.json"
```

预期显示 `REVIEW`，退出码为 2，并列出两个新增字段。去掉两份观测和断言，只比工具目录则会通过。示例使用的旧记录没有来源证据。上线前请重新采集。

只想知道策略放宽了哪些授权时，用 `agent-immunity-check --lang zh --baseline deployed.json --policy candidate.json --json`。这个命令无需工具目录。[策略比较的范围](doctor_zh.md)

## 一条命令验收两个版本

在虚拟环境中运行 `python -m pip install ".[interop]"`。按[时区服务安装说明](interop.md#verify-two-versions-of-the-time-server)分别准备两个环境，把它们的 Python 绝对路径赋给 `$previous` 和 `$candidate`。

```powershell
agent-immunity --lang zh upgrade --policy pilot/codex_time/policy.json --calls tests/fixtures/upgrade/calls.json --expect tests/fixtures/upgrade/expectations.json --output-dir artifacts/time-check --old $previous -I -B -m mcp_server_time --local-timezone UTC --new $candidate -I -B -m mcp_server_time --local-timezone UTC
```

只运行可信的上游。程序先分别直连两版服务采集目录，再各启动一次代理，执行同一份[调用清单](../tests/fixtures/upgrade/calls.json)。目录体检报错就会停止，提示复核则继续采集。两版都会实际执行调用。请使用初始状态相同、相互独立的测试数据。命令不会自动重试、切换部署或回滚。

- 把检查选项放在 `--old` 前。上游有同名选项时，使用 `--old -- 旧命令 参数 --new -- 新命令 参数`。上游从策略的工作区启动，脚本请用绝对路径。
- 默认复用旧策略。用 `--candidate-policy` 指定新策略时，在 `candidate.findings` 查看授权变化，在 `policy_changes` 查看客户端可见的输入变化。上游及调用结果的变化列在 `changes`。
- `--timeout` 默认 30 秒，最长 300 秒。目录采集、代理启动及每次调用分别计时。超时后写入或交付可能已经完成。
- `--output-dir` 必须是全新目录，放在监控范围和上游可写范围之外。目录包含新旧工具快照、观测文件和 `report.json`。报告可能含敏感数据。中途失败时文件可能不全，重跑前先核对实际副作用。

## 核对客户端实际读取的字段

`--expect` 逐项检查新版结果。即使两版返回了同一个错误值，断言也能发现。下面的示例适用于同时提供文本和 `structuredContent` 的 [2026.11.18 版时区服务记录](../tests/fixtures/upgrade/observations-2026.11.18.json)。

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

`source` 默认读取文本中的 JSON。`structured` 要求调用成功且 `structuredContent` 为对象，缺失时不会改读文本。`contains` 检查原始文本，`decision` 核对代理判定码。

每个字段选择 `equals` 或 `exists`。值为 `null` 的字段算存在。路径用点号分隔，数组下标从 0 开始，数字前不加零。父路径缺失、下标无效、调用失败或结果不可用时，`exists: false` 也无法通过。布尔值和数字分开比较。若 `"1"` 和 `1` 的预览看起来相同，可从 `expected_type` 和 `actual_type` 看出类型差异。

`ignore` 和 `ignore_structured` 分别忽略文本和结构化结果中随时间变化的字段。它们只影响版本对比，显式断言始终生效。[时区示例](../tests/fixtures/upgrade/expectations.json)

## 复查已采集的调用

用 `agent-immunity-capture` 保存完整的 `tools/list`，用 `agent-immunity-probe --record-evidence --policy ...` 保存经过代理的调用。以本地 Python 服务为例，旧版可用下面两条命令。

```sh
agent-immunity-capture --lang zh --output before.json -- python /absolute/old/server.py
agent-immunity-probe --lang zh --policy deployed.json --calls calls.json --record-evidence --output obs-before.json -- python /absolute/old/server.py
```

换用新版服务和新文件名再采集一次。给 `agent-immunity-drill` 传入两份目录、两份观测和 `--require-evidence`。调用 ID、顺序、工具及参数必须一致。若新版使用另一份策略，请传 `--candidate-policy`。单独检查新版时，可只提供新版观测和两份目录。

`observations.evidence` 的状态包括 `matched`、`missing`、`invalid`、`mismatch`。严格检查要求代理观测，直连采集只能核对原始目录。摘要匹配表明观测与代理可见目录和生效策略一致，解析后的路径也参与比较。摘要无法证明服务构建版本、采集时间或文件真实性，请另行核对安装来源。

## 核对副作用

准备一条应放行的写入和一条应拒绝的写入，在[断言文件](../tests/fixtures/upgrade/side-expectations.json)中写明判定码和不得改动的路径。转发前拒绝能阻止调用。返回值被拒、断线或审计失败都可能发生在上游执行之后。

用 `--watch 目录` 监控一次性工作区。测试越界写入时，再监控它的上级测试目录。默认比较大小和修改时间。加 `--watch-content` 后读取普通文件并比较 SHA-256。把报告放在监控范围外。

每个根目录每次最多扫描 2,000 项。内容模式每个文件最多 8 MiB，每个根合计最多 64 MiB。遇到链接、特殊文件、超限或读取错误时可能无法完成扫描。任一侧快照不完整都判错。`forbid_effects` 只约束新版。快照无法证明中间没有短暂写入，也无法排除并发改动或确认网络交付。

## 接入 CI

在下游项目安装软件包，准备自己的策略、工具快照和观测记录。下面两个步骤按需选用。第一个只比较工具目录。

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

第二个同时检查调用结果和断言。两份观测均从代理采集并附带证据时，可加 `--require-evidence`。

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

| 退出码 | 处理方式 |
| --- | --- |
| 0 | 所提供的检查通过。查看 `not_measured`，确认哪些行为还没测。 |
| 2 | 升级前核对 `changes`、授权范围和客户端依赖的字段。 |
| 1 | 检查错误输出和 `observations.expectation_failures`。本次可能没有生成报告。 |

保留原服务和策略，确认[回滚后同一组调用](interop.md#compare-upgrades-and-rollbacks-with-the-same-catalog)也能执行。返回值语义、隐藏工具及监控之外的副作用需要单独检查。[GitHub Action](github-action.md)
