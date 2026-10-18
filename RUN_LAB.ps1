param([string]$PythonCommand = "python")
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONIOENCODING = "utf-8"
if (-not (Test-Path -LiteralPath ".venv/Scripts/python.exe")) {
    & $PythonCommand -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Не удалось создать окружение Python 3.12+" }
}
& ".venv/Scripts/python.exe" -m pip install --no-index --no-deps --force-reinstall "dist/school_lab_core-1.0.0-py3-none-any.whl" "dist/school_lab_declaration-1.0.0-py3-none-any.whl"
if ($LASTEXITCODE -ne 0) { throw "Не удалось установить wheel-пакеты" }
& ".venv/Scripts/python.exe" tools/verify.py
if ($LASTEXITCODE -ne 0) { throw "Проверка не пройдена" }
& ".venv/Scripts/python.exe" tools/defense_demo.py | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Демонстрации для отчёта не пройдены" }
Write-Output "Готово. Отчёт: REPORT.md; результаты: results/verification.json и results/defense-demo.json"
