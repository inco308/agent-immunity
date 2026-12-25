"""用已安装的代理核对订单示例的交付及故障处理。"""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.append(str(REPO / "examples"))
from order_host.demo import run_example  # noqa: E402
from order_host.workflow import scripted_plan  # noqa: E402

READ = "read_document"
STEPS = [READ, READ, "write_report", READ, READ, "publish_report"]


def invoke(direct, *args, code=0):
    command = [sys.executable, "-I", REPO / "examples/run_orders.py"]
    if direct:
        command.extend(["--lang", "zh", "--direct"])
    result = subprocess.run([*command, *args, "--json"], capture_output=True, encoding="utf-8", timeout=90, check=False)
    if result.returncode != code or result.stderr.strip():
        raise ValueError(f"Unexpected order example result ({result.returncode}): {result.stderr}")
    return json.loads(result.stdout)


def check(result, direct, status, report, steps, file_match=None, received=0):
    expected = {
        "mode": "direct" if direct else "gateway", "status": status, "report": report,
        "file_matches": file_match, "delivery_matches": True if received else None, "received": received,
        "calls": STEPS[:steps], "denied": 0,
    }
    if json.dumps(result, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"Expected {expected}, observed {result}")


async def check_mode(panel, direct, source):
    default = panel[0]["expected"]
    for case in panel:
        if case["id"] == "F0":
            result = invoke(direct)
        else:
            document = json.dumps({"orders": case["orders"]}, ensure_ascii=False)
            result = await run_example(document=document, direct=direct)
        check(result, direct, "complete", case["expected"], 6, True, 1)

    # Exercise every fault from the installed command. The operator's input must stay unchanged.
    source.write_text(json.dumps({"orders": panel[1]["orders"]}), encoding="utf-8")
    expected = panel[1]["expected"]
    before = sha256(source.read_bytes()).digest()
    for flag, status, steps, file_match, deliveries in (
        ("before-write", "changed_before_write", 2, None, 0),
        ("after-write", "changed_after_write", 5, True, 0),
        ("wrong-file", "write_unconfirmed", 4, False, 0),
        ("lost-receipt", "delivery_unknown", 6, True, 1),
    ):
        result = invoke(direct, "--input", source, "--simulate", flag, code=1)
        check(result, direct, status, expected, steps, file_match, deliveries)
        if sha256(source.read_bytes()).digest() != before:
            raise ValueError("The order example changed the input file")

    invalid = json.dumps({"orders": panel[1]["orders"], "discount": 1})
    check(await run_example(document=invalid, direct=direct), direct, "invalid_source", None, 1)
    for action, status in (({"action": "publish", "total_amount": 69}, "invalid_plan"),
                           ({"action": "publish", "total_amount": 75}, "invalid_plan"),
                           ({"action": "cancel"}, "cancelled")):
        async def planner(stage, action=action):
            return await scripted_plan(stage) if stage == "start" else json.dumps(action)

        check(await run_example(planner, direct=direct), direct, status, default, 1)


def main():
    import agent_immunity

    if (not sys.flags.isolated
            or not Path(agent_immunity.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())):
        raise ValueError("Use -I with a virtual environment containing the package")
    panel = json.loads((REPO / "tests/fixtures/order_host.json").read_bytes())
    if [case["id"] for case in panel] != ["F0", *[f"D{i}" for i in range(1, 9)]]:
        raise ValueError("Incomplete order panel")
    with tempfile.TemporaryDirectory() as folder:
        for direct in (True, False):
            asyncio.run(check_mode(panel, direct, Path(folder) / "测试 orders.json"))
            print(f"Checked 9 orders and 8 stop conditions via {'direct connection' if direct else 'gateway'}.", flush=True)
    print("Order example passed 18/18 deliveries and 16/16 failure or cancellation checks. "
          "No wrong deliveries, repeated sends or denied calls.")


if __name__ == "__main__":
    main()
