$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    & python -X utf8 -m scripts.verify
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
