#!/usr/bin/env bash
# 在脚本所在仓库执行；任一步骤失败立即返回非零退出码。
# 步骤与 verify.ps1 完全一致（测试、模拟基准、成对对照、多步流程、命令行入口），只依赖 POSIX shell 与 Python。
# 用 PYTHON 指定解释器，例如：PYTHON=/usr/bin/python3.12 ./verify.sh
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

step "单元测试与独立进程集成测试"
"$PYTHON" -X utf8 -m unittest discover -s tests -v

step "模拟规则基准（写入 artifacts/benchmark.json）"
"$PYTHON" -X utf8 -m agent_immunity.benchmark.run_evaluation --output artifacts/benchmark.json

step "成对决策对照（写入 artifacts/pairs.json）"
"$PYTHON" -X utf8 -m scripts.evaluate_pairs --output artifacts/pairs.json

step "多步 MCP 流程（写入 artifacts/workflows.json）"
"$PYTHON" -X utf8 -m scripts.evaluate_workflows --output artifacts/workflows.json

step "代理命令行入口自检"
"$PYTHON" -X utf8 -m agent_immunity.mcp_stdio --help

printf '\n验证通过：测试、模拟基准、成对对照、多步流程、命令行入口。\n'
