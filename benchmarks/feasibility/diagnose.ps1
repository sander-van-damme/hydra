# PowerShell entry point for the portable diagnostic. Python 3.12+ is required.
py -3.12 (Join-Path $PSScriptRoot "diagnose.py") @args
exit $LASTEXITCODE
