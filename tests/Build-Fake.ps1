param([string]$OutputPath = (Join-Path $env:TEMP 'fmsg-client-test-fake.exe'))
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'FakeFmsg.cs'
$output = $OutputPath
if (Test-Path -LiteralPath $output) { Remove-Item -LiteralPath $output -Force }
Add-Type -Path $source -OutputAssembly $output -OutputType ConsoleApplication
Write-Output $output
