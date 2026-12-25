"""Run the same local regression suite on Windows and POSIX."""
import subprocess
import sys


STEPS = (
    ("unittest", "discover", "-s", "tests", "-v"),
    ("agent_immunity.benchmark.run_evaluation", "--output", "artifacts/benchmark.json"),
    ("scripts.evaluate_pairs", "--output", "artifacts/pairs.json"),
    ("scripts.evaluate_workflows", "--output", "artifacts/workflows.json"),
    ("agent_immunity.mcp_stdio", "--help"),
)


def main():
    for step in STEPS:
        print(f"Running {step[0]}", flush=True)
        result = subprocess.run([sys.executable, "-X", "utf8", "-m", *step], check=False)
        if result.returncode:
            return result.returncode
    print("Local regression checks passed. Live model evaluation and release approval are separate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
