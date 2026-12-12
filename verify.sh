#!/usr/bin/env bash
# Run from the script's repository and stop at the first failing step.
# Keep this Bash and Python entry point in sync with verify.ps1.
# Choose the interpreter with PYTHON, e.g. PYTHON=/usr/bin/python3.12 ./verify.sh
set -euo pipefail

if [ -z "${PYTHON:-}" ]; then
    if command -v python3 >/dev/null 2>&1; then
        PYTHON=python3
    else
        PYTHON=python
    fi
fi

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT"

step() {
    printf '\n==> %s\n' "$1"
}

step "Unit tests and subprocess integration tests"
"$PYTHON" -X utf8 -m unittest discover -s tests -v

step "Simulated rule benchmark (artifacts/benchmark.json)"
"$PYTHON" -X utf8 -m agent_immunity.benchmark.run_evaluation --output artifacts/benchmark.json

step "Paired decision checks (artifacts/pairs.json)"
"$PYTHON" -X utf8 -m scripts.evaluate_pairs --output artifacts/pairs.json

step "Multi-step MCP workflows (artifacts/workflows.json)"
"$PYTHON" -X utf8 -m scripts.evaluate_workflows --output artifacts/workflows.json

step "Check the proxy CLI entry point"
"$PYTHON" -X utf8 -m agent_immunity.mcp_stdio --help

printf '\nVerification passed: tests, simulated benchmark, paired decisions, workflows, CLI.\n'
