# Run from the script's repository and propagate the first failing exit code.
$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    & python -X utf8 -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & python -X utf8 -m agent_immunity.benchmark.run_evaluation --output artifacts/benchmark.json
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & python -X utf8 -m scripts.evaluate_pairs --output artifacts/pairs.json
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & python -X utf8 -m scripts.evaluate_workflows --output artifacts/workflows.json
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & python -X utf8 -m agent_immunity.mcp_stdio --help
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "Verification passed: tests, simulated benchmark, paired decisions, workflows, CLI."
} finally {
    Pop-Location
}
