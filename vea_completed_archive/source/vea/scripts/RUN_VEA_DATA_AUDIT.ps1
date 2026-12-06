#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Preflight','Run')][string]$Action,
    [string]$Root = '',
    [string]$PythonExe = '',
    [switch]$IncludeHlt
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exitCode = 1
$oldPythonIO = $env:PYTHONIOENCODING
$oldPythonUTF8 = $env:PYTHONUTF8
$oldConsoleEncoding = [Console]::OutputEncoding
try {
    if (-not $Root) { $Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    if (-not [IO.Path]::IsPathRooted($Root)) { throw 'Use an absolute workspace path.' }
    $Root = (Resolve-Path -LiteralPath $Root).Path
    $locator = Join-Path $Root 'tools\PYTHON_LOCATOR.ps1'
    $engine = Join-Path $Root 'vea\code\vea_data_audit_v1.py'
    $config = Join-Path $Root 'vea\configs\vea_data_audit_v1.json'
    foreach ($path in @($locator,$engine,$config)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
    }
    . $locator
    $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $auditArguments = @('-B','-u',$engine,'--root',$Root,'--action',$Action.ToLowerInvariant(),'--config',$config)
    if ($IncludeHlt) { $auditArguments += '--include-hlt' }
    Write-Host "VEA data audit runner v1.2 $Action | workspace=$Root"
    Write-Host "Python: $python"
    # Native exit code is global; never shadow it with a script-local variable.
    # Python stderr can contain diagnostics; use its native exit code as the result.
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $python @auditArguments
    $exitCode = $global:LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($null -eq $exitCode) { throw 'Python did not return an exit code; the audit was not completed.' }
} catch {
    [Console]::Error.WriteLine($_.ToString())
    $exitCode = 1
} finally {
    $env:PYTHONIOENCODING = $oldPythonIO
    $env:PYTHONUTF8 = $oldPythonUTF8
    [Console]::OutputEncoding = $oldConsoleEncoding
}
exit $exitCode
