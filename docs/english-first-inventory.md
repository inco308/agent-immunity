# English-first migration inventory

## File ownership

The [contribution guide](../CONTRIBUTING.md) covers language and review. Change both versions of a user guide together. Keep protocol fields, CLI options and test data identical. See the [original file inventory](https://github.com/inco308/agent-immunity/blob/329fa977285616b6b05c55d8ebf5b5d9d7918d9f/docs/english-first-inventory.md) for the completed translation project.

## Terms used in reviews

| English | Chinese | What to check |
| --- | --- | --- |
| pre-dispatch denial | 调用前拒绝 | The gateway stopped the call before it reached the upstream tool. |
| unknown outcome | 结果未知 | An operation may already have taken effect. Check its state before retrying. |
| baseline / candidate | 基线 / 候选 | Name the policy, upstream version or observation being compared. |
| review | 需人工复核 | A completed upgrade check requires human review, for example after a change or an inconclusive schema check. The exit code is `2`. |
| structured content | 结构化返回 | Keep the MCP field name `structuredContent`. Text and structured ignore rules have separate scopes. |

## Migration checks

Run the [installation checks](release-checklist.md) in English and Simplified Chinese. Keep `YES`, `--`, exit codes and decision codes stable. The operator may select Chinese help while gateway-generated MCP errors remain in English.

## Source translation and preserved inputs

Keep captured tool descriptions, transcripts and model prompts in their original language. Changing any of them can change a measured outcome. Use a new input version for a new experiment. The [original review](https://github.com/inco308/agent-immunity/blob/329fa977285616b6b05c55d8ebf5b5d9d7918d9f/docs/english-first-inventory.md#source-translation-and-preserved-inputs) lists preserved inputs.
