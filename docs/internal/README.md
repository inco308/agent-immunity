<a name="内部历史记录"></a>

# Historical project records

These files document earlier development and acceptance decisions. Use the recorded revision and environment when reproducing a historical result.

| Record | What it contains |
| --- | --- |
| [0.2 acceptance walkthrough](walkthrough.md) | Local snapshot from 2026-11-11, when the suite contained 38 test methods. It maps findings to fixes and records skipped checks and the validation environment. The original is in Chinese. |
| [0.2 implementation plan](implementation_plan.md) | The original Chinese plan, including the interop, LLM evaluation and 0.3 pilot milestones as proposed at the time. Consult the code and Git history for what shipped. |
| [0.3.0 candidate merge notes](merge-0.3.0.md) | Review priorities, compatibility checks and rollback criteria for the earlier readiness branch. |

The two 0.2 records retain their original test counts, command output, local Windows paths and references to the surrounding patent and review directories. For current behavior, consult the repository, `git log` and the CI run for the revision in use. Start with the [user guides](../../README.md) for architecture, setup, upgrades and verification. See the [security policy](../../SECURITY.md) for the threat boundary and reporting channel, and the [contribution guide](../../CONTRIBUTING.md) for development instructions.
