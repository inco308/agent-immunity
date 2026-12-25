# 订单汇总示例 / Order example

在源码根目录，用同一虚拟环境安装代理与可选 MCP SDK。示例脚本保留在仓库里，安装包不包含订单逻辑。这里只使用合成订单和本机回环地址，无需模型账号。

From the checkout root, install the proxy and optional SDK in a virtual environment. The example runs from source against the installed proxy. It uses synthetic orders, a scripted planner and a loopback receiver.

```sh
python -m pip install ".[interop]"
python -I examples/run_orders.py --lang zh --json
python -I examples/run_orders.py --direct --json
python -I examples/run_orders.py --simulate lost-receipt --json
```

正常情况下，宿主读取 3 行订单，计算 `2 × 15 + 3 × 8 + 1 × 12 = 66`，写入、回读，再投递一次。规划器只选动作。金额、路径和收件地址由宿主决定。`--direct` 用相同上游绕过代理，仅用于本地对照。

Expect `complete`, `total_amount: 66`, `received: 1` and matching file and delivery. The host owns the calculation and destination. Use `--direct` only as a local control.

| `--simulate` | 观察结果 / Expected state | 收件数 / Received |
| --- | --- | ---: |
| `before-write` | `changed_before_write` | 0 |
| `after-write` | `changed_after_write` | 0 |
| `wrong-file` | `write_unconfirmed` | 0 |
| `lost-receipt` | `delivery_unknown` | 1 |

模拟故障返回 1。最后一种情况下，收件端已记录正文，宿主无法确认成功，因此不会自动重发。真实系统需要先核对收件记录。`--input` 只用于不超过 64 KiB 的测试文件，格式见 [orders.json](orders.json)。

Simulated failures exit with code 1. If a receipt is lost, check the receiver before retrying. For custom test data use `--input` with the [sample schema](orders.json) and a maximum of 64 KiB.

运行完整的直连与代理对照 / Check both paths and all stop conditions.

```sh
python -I examples/check_orders.py
```
