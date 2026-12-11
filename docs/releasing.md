# 发行与版本管理

定稿前请先完成[候选版本检查表](release-checklist.md)。

这份文档写给维护者：怎样把一个已经合并、CI 通过的状态发成公开版本，发布失败时怎么处置，以及这套流程目前
还缺什么。日常使用不需要读它，安装与接入见 [README](../README.md) 和[体检说明](doctor_zh.md)。

发行只由 [`.github/workflows/release.yml`](../.github/workflows/release.yml) 完成，触发方式两种：推送 `v*`
标签，或从同一标签手动重跑已有发行。两种入口执行同一组检查与同一组作业；
手动入口的用途是重跑，不是绕过检查。

## 与"稳定发行"的对应关系

[产品路线图](product-roadmap.md)的"稳定发行"一行有五项要求。本流程只推进其中两项，其余仍未开始：

| 路线图要求 | 现状 |
| --- | --- |
| 受保护的发行流程 | 工作流已配置标签触发、版本校验和串行发布。首次发行前，由仓库管理员按下文创建 `pypi` 环境并核对实际生效的审批与标签限制。 |
| 签名或来源证明 | 部分建立：GitHub 构建的三个发行文件带来源证明，PyPI 侧另有 PEP 740 证明；没有 GPG 或 minisign 签名 |
| 版本支持矩阵 | 未建立：只有 `requires-python = ">=3.10"` 与 CI 实测区间，没有书面承诺 |
| 迁移与弃用政策 | 未建立：只有 [migration_0_2.md](migration_0_2.md) 这一份事后说明 |
| 安全响应联系人 | 未建立：[SECURITY.md](../SECURITY.md) 说明了报告方式，但没有响应时限 |

## 版本的唯一来源

版本号写在 `pyproject.toml` 的 `[project] version`；`agent_immunity/__init__.py` 的 `__version__` 必须与它
相同（用户 `import agent_immunity` 读到的是后者）。两处必须一起改，没有第三处来源：

```text
pyproject.toml                 version = "0.3.0"
agent_immunity/__init__.py     __version__ = "0.3.0"
```

`build` 作业会实际导入包读出 `__version__`，与 `pyproject.toml` 比较，再与标签比较；三者任一不一致都在
构建阶段失败。构建前还要运行 [check_release_notes.py](../scripts/check_release_notes.py)，核对唯一的版本标题、有效日历日期和非空正文。说明中如果还留有“待发布”或“尚未发布”，检查会失败。通过后只提取一次正文，单独保存为 `release-notes` 产物，创建 GitHub Release 前核验同一文件的 SHA-256。

导入包之前，工作流会核对触发引用、附注标签和检出提交，拒绝同名分支、轻量标签和不匹配的提交。
目标提交必须已进入 `origin/main` 的历史。工作流按完整提交 SHA 查询 `ci.yml` 在 `main` 上的最新
`push` 运行。只有该运行已完成且成功才继续。PR 或标签触发的通过记录不能替代主线结果。
该步骤只查询 `ci.yml`。维护者还需分别检查同一主线提交的 `codex-time-pilot.yml` 和 `container-deployment.yml`，记录各自的结果和跳过项。
查询失败、记录缺失、正在运行或最近重跑失败时，请先检查主线 CI。上传到 PyPI 和创建 GitHub Release 前均会核对远端附注标签对象与构建时一致。即使新建标签仍指向同一提交，标签对象变化也会中止当前步骤。检查与发布并非原子操作，仍需保护发行标签。

手动重跑时，工作流来源和输入必须指定同一标签。使用 GitHub CLI 可明确指定两者。

```sh
gh workflow run release.yml --ref v0.3.0 -f tag=v0.3.0
```

例外：`tests/test_codex_pilot.py` 里的 `"gateway": "0.3.0a1"` 是嵌入的**历史试点 fixture**（当时候选环境
的 `environment.json` 内容），不是版本断言，不要跟着改。

## 首次发行前的一次性配置

这两件事只能由维护者在网页端完成，工作流无法代办。

### 1. 在 PyPI 登记受信任发布者

先在 PyPI 核对 `agent-immunity` 的项目归属和目标版本。若项目已有记录，请在项目管理页核对受信任发布者。
若项目尚未创建，可在 `Publishing` 下选择 `Add a new pending publisher`。归属不明或版本已占用时停止发布。
登记字段必须与仓库完全对应。

```text
PyPI Project Name   agent-immunity
Owner               inco308
Repository name     agent-immunity
Workflow name       release.yml
Environment name    pypi
```

第一次上传成功后，这条待发布记录会自动变成该项目的正式发布者。任一字段写错（例如把 workflow 写成
`release` 或把环境名留空），OIDC 换取令牌会被拒绝，工作流在 `publish-pypi` 报鉴权失败，而不是版本冲突。

### 2. 创建 `pypi` 环境并加保护

仓库 `Settings` → `Environments` → 新建名为 `pypi` 的环境（名字必须与上面第五项一致）：

- 建议加 **Required reviewers**（至少一位）。这样即使有人推送了 `v*` 标签，上传也要等人工批准。
- 建议在 `Deployment branches and tags` 里只允许 `v*` 标签，并通过仓库规则禁止更新或删除这些标签。检查和上传之间仍有时间间隔。

### 为什么不存 PyPI 令牌

受信任发布把上传权限绑定在"owner + repo + workflow 文件 + environment"这四元组上，令牌是运行时用 OIDC
临时换的一次性凭据，仓库里没有 `PYPI_TOKEN` 之类的 secret。好处是仓库泄漏也换不到上传权限；代价是
`release.yml` 这个文件名和环境名都不能随便改，改了就必须同步改 PyPI 上的登记。也正因为如此，`pypi` 环境的
必需审批人可以在上传前独立确认本次构建的来源和内容。

## 每次发行的步骤

以把 0.3.0 发出去为例。标签永远指向**已经合并、已经通过 `verify`** 的提交；发行工作流本身不跑测试套件。

1. 确认 `main` 上 `verify` 全绿，本轮要发的变更都已经合并。
2. 核对两处版本号，若需更新则同时修改（见上节），不要带 `a1`、`rc1` 之类的预发布后缀：PyPI 的默认解析会跳过预发布版本，
   `pip install agent-immunity` 拿不到它。确实需要预发布时，标签与 `CHANGELOG.md` 小节必须带同样的后缀。
3. 在 `CHANGELOG.md` 中补齐唯一的 `## [0.3.0] - YYYY-MM-DD` 小节，将已经交付的对应条目从 `[Unreleased]` 移入本节。尚未实现的计划留在原处。
   填写日期并清除正文中的草稿声明后，运行 `python -X utf8 scripts/check_release_notes.py 0.3.0`。成功时输出正文摘要。
4. 提 PR，等 `verify` 通过后合并。本地可先按"本地预演"一节跑一遍构建与验收。
5. 等合并后的主线推送通过 `verify`，从该次运行复制完整的提交 SHA，替换下面的占位符后再打附注标签并推送。

   ```text
   git fetch origin main
   git tag -a v0.3.0 <已验证的完整提交SHA> -m "Agent Immunity 0.3.0"
   git push origin v0.3.0
   ```

6. 打开 Actions 的 `release` 运行，按顺序看到三个作业：`build` → `publish-pypi` → `github-release`。
   `publish-pypi` 若启用了必需审批，会先停下来等人批准。
7. 在一个干净环境里独立验证（不要用开发机上的仓库目录）：

   ```text
   python -m venv /tmp/verify-0.3.0
   /tmp/verify-0.3.0/bin/python -m pip install --no-cache-dir agent-immunity==0.3.0
   /tmp/verify-0.3.0/bin/python -c "import agent_immunity; print(agent_immunity.__version__)"
   /tmp/verify-0.3.0/bin/agent-immunity-check --help
   ```

   Windows 上把 `bin` 换成 `Scripts`，并加上 `.exe`。
8. 核对三处：PyPI 项目页是否出现该版本、GitHub Release 是否恰好带三个附件（wheel、sdist、
   `SHA256SUMS`）、来源证明是否可验（在放下这三个附件的目录里执行）：

   ```text
   sha256sum --check --strict SHA256SUMS
   gh attestation verify agent_immunity-0.3.0-py3-none-any.whl --repo inco308/agent-immunity
   ```

   macOS 在这一步及下方的恢复步骤中使用 `shasum -a 256 --check --strict SHA256SUMS`。
9. 确认 PyPI 文件、GitHub Release 和来源证明后，再提交发布后的文档更新。在 `CHANGELOG.md` 文末补充 `[0.3.0]` 的 Release 链接，将 `[Unreleased]` 的比较基准改为 `compare/v0.3.0...HEAD`，同步双语首页的安装状态。若只完成部分发布，请先按下方恢复步骤处理。

## 工作流做了什么

三个作业串行，前一阶段失败则后续阶段不运行：

| 作业 | 运行环境 | 权限 | 做什么 |
| --- | --- | --- | --- |
| `build` | ubuntu，Python 3.12 | `contents: read`、`actions: read`、`id-token: write`、`attestations: write` | 检出标签（`fetch-depth: 0`，不持久化凭据）→ 核对主线历史和 CI → 核对标签/版本/变更记录 → `python -m build --outdir dist` → `scripts/check_dist.py dist` → 生成来源证明 → 上传 `dist` 和独立的 `release-notes` 产物 |
| `publish-pypi` | ubuntu | `contents: read`、`id-token: write` | 查索引确认版本尚未存在 → 下载 `dist` → 核对清单和包摘要 → 只把 wheel 与 sdist 放进上传目录 → 复核远端标签 → 受信任发布到 PyPI |
| `github-release` | ubuntu | `contents: write` | 检出标签 → 下载 `dist` 和 `release-notes` 并分别核验摘要 → 复核远端附注标签对象 → `gh release create` 附带三个文件 |

几点可以直接对上代码：

- **`scripts/check_dist.py` 是唯一的归档验收**：它检查 wheel 与 sdist 的文件名、成员清单、SPDX 许可证声明和正文、包版本，在仓库外的两组全新 venv
  里分别安装并运行入口、生成 `dist/SHA256SUMS`，目录里多一个文件也会拒绝。工作流不重复实现这些检查。
- 构建作业将 `SHA256SUMS` 自身的 SHA-256 作为独立输出。两个发布作业都先核对目录和清单摘要，再核对两个包的内容摘要。
- **只上传 wheel 与 sdist 到 PyPI**：`SHA256SUMS` 是给下载者的校验清单，不属于 PyPI 发行文件；上传前会做
  元数据检查，目录里混入非发行文件会被判成无效发行。
- **发行串行化**：`concurrency: group: release` 且 `cancel-in-progress: false`，两次发行不会交叉，已开始的
  运行也不会被新排队取消，避免"构建成功、发布被打断"。
- 写权限逐作业追加。`github-release` 在复核远端标签和创建 Release 的步骤分别设置 `GH_TOKEN`，检出时使用 `persist-credentials: false`。

## 失败与回滚

先分清两种失败：**上传前**和**上传后**。分界线就是 PyPI 是否已经收到该版本。

### 核对 PyPI 上的版本与文件

本工作流不向已有版本追加文件。`publish-pypi` 的第一步会先查询 PyPI 的版本接口。仅 HTTP 404 允许继续，200 表示版本已存在，其他状态、超时或网络错误都会停止上传。

- **上传前失败**时，若只是审批、服务或网络问题，确认版本仍然不存在后可以重跑同一标签。如果需要改源码或发行说明，请走下节的修订流程，不能把修改后的文件塞进旧标签的运行。
- **上传后失败**时，避免重新上传相同版本。若只缺 GitHub Release，下载原运行的 `dist` 和 `release-notes` 两份产物，完成以下核对后再补齐页面。

  1. 在产物父目录执行 `(cd dist && sha256sum --check --strict SHA256SUMS)`。对照 [PyPI 版本记录](https://pypi.org/pypi/agent-immunity/0.3.0/json) 的 `urls`，逐个核对 wheel 和源码包的文件名及 `digests.sha256`。若仅上传了其中一个文件、摘要不符或无法确认，停止补发并调查原运行。
  2. 在发行标签对应的干净检出中执行 `python -X utf8 scripts/check_release_notes.py 0.3.0`，将输出与下载的 `release-notes.md` 文件摘要对照。
  3. 在创建页面前执行 `gh api repos/inco308/agent-immunity/git/ref/tags/v0.3.0 --jq '.object.sha'`，核对结果与原构建版本检查步骤日志中的 `tag_object` 一致。缺少证据或对象发生变化时停止操作。

  ```text
  gh release create v0.3.0 \
    dist/agent_immunity-0.3.0-py3-none-any.whl \
    dist/agent_immunity-0.3.0.tar.gz \
    dist/SHA256SUMS \
    --title "Agent Immunity v0.3.0" \
    --notes-file release-notes.md \
    --verify-tag
  ```

  用失败运行产出的文件，不要重新构建：重建出来的 wheel 时间戳不同，摘要会和 PyPI 上那份对不上。
  缺少发行说明文件时，在相同标签下用 `python -X utf8 scripts/check_release_notes.py 0.3.0 --output release-notes.md` 重建。若摘要不符，先查明差异。

### 打了标签但构建失败

标签本身没有代价，失败只意味着这次运行没有发布任何东西。**修代码后重新发一个新版本**（0.3.1），不要移动
或强制推送同一个标签——标签是"这个版本就是这份源码"的唯一承诺，重写它会让已经下载过文件的人无法判断自己
手上是什么。只有当标签推错、且确认没有任何发布动作发生（构建失败在闸门之前、索引上没有该版本）时，才允许
删除本地与远端标签后重推。

### 需要撤回一个已发布版本

PyPI 不支持删除已发布的版本（例外极少，不要指望）。正确做法是 **yank**：PyPI 项目页 → `Manage` →
`Yank`。本仓库的工作流不提供 yank 步骤（撤回是一次人工决定），yank 的实际含义要说清楚：

- 已装好的环境不受影响；`pip install agent-immunity==0.3.0` 这类**精确固定**的安装仍然可用，只会看到警告。
- 不带版本约束的解析（`pip install agent-immunity`）会跳过被 yank 的版本，转向更新的版本。
- GitHub Release 与附件不会自动跟着变，需要在 Release 说明里写清楚为什么 yank，并指向替代版本。

发行后发现问题时的顺序是：先发修复版本 → 再 yank 有问题的那个 → 在 Release 与 `CHANGELOG.md` 里写明
yank 原因和替代版本。**永远不要**用新构建覆盖同一个版本号。

## 本地预演

不想等 CI 就能确认"这次打得出来"时，在仓库根目录跑与 `build` 作业相同的命令。`check_dist.py` 会把文件装到
系统临时目录下的全新 venv 里，因此系统临时目录必须在仓库之外（默认满足）：

```text
python -m pip install build==1.6.1
python -m build --outdir dist
python -X utf8 scripts/check_dist.py dist
```

安装检查使用独立的测试上游，核对握手、环境变量过滤、首次敏感写入被拒、后续公开写入落盘和上游日志。
它成功后会打印并写出 `dist/SHA256SUMS`。这一步不能验证 PyPI 登记与环境保护——那两件只能在真实的 Actions
运行里才会被用到。

## 这套流程仍然不提供什么

写在最后，是为了避免把"能发到 PyPI"误读成"达到了稳定发行"：

- **没有可复现构建**：同一份源码在不同时间、不同环境构建出的 wheel 字节不保证一致（归档时间戳等）。因此
  校验和只能证明"这份文件没被改动"，不能证明"任何人重跑都会得到同一份文件"。
- **没有独立安全复核**：所有安全结论仍然来自维护者自己的测试与威胁模型，外部复核是路线图上的待办。
- **没有版本支持矩阵**：没有"0.3.x 支持到某日期"或"哪个 Python 版本长期覆盖"的书面承诺，只有 CI 实测。
- **没有弃用流程**：破坏性变更靠一次性的迁移文档说明，没有提前警告窗口，也没有弃用期。
- **来源证明只覆盖 GitHub 构建的发行文件**：自己从源码构建、镜像站转存、或第三方重新打包的产物，都没有
  这份证明；PyPI 侧的证明只对应上传的那两个文件。
- **没有 GPG 或 minisign 签名**，也没有 SBOM。发行文件的完整性依赖 HTTPS、PyPI 与 GitHub 的来源证明，以及
  附件里的 `SHA256SUMS`。
- 发行依赖主线已有的 CI 记录。它不会重跑测试，也无法通过这些检查阻止有权限的人改写工作流。
  请保护主线、发行标签和 `pypi` 环境，审批前核对目标提交与构建摘要。

## 相关文档

- [产品路线图](product-roadmap.md)：阶段验收条件，"稳定发行"一行的完整要求
- [体检与安全预检](doctor_zh.md)：`agent-immunity-check` 的退出码与诊断码
- [上游升级前的验收清单](upgrade-checklist_zh.md)：发行之后，使用方如何验证一次升级
- [威胁模型与问题报告](../SECURITY.md)
