# Запускает приёмник; все аргументы передаются main.py.
$ErrorActionPreference = 'Stop'
$localPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $localPython) {
    & $localPython -X utf8 (Join-Path $PSScriptRoot 'main.py') @args
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -X utf8 (Join-Path $PSScriptRoot 'main.py') @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python -X utf8 (Join-Path $PSScriptRoot 'main.py') @args
} else {
    throw 'Python не найден. Установите Python 3.13 или выберите интерпретатор в PyCharm.'
}
exit $LASTEXITCODE
