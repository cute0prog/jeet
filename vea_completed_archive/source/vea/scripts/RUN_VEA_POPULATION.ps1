#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Preflight','Run','Resume','Verify')][string]$Action,
    [string]$Root = '',
    [string]$PythonExe = '',
    [string]$ResumeFrom = '',
    [string]$RunDirectory = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exitCode = 1
$savedEnvironment = @{}
$variables = @('PYTHONIOENCODING','PYTHONUTF8','PYTHONDONTWRITEBYTECODE','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS','VECLIB_MAXIMUM_THREADS','BLIS_NUM_THREADS')
foreach ($name in $variables) { $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name,'Process') }
$oldConsoleEncoding = [Console]::OutputEncoding
try {
    if (-not $Root) { $Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    if (-not [IO.Path]::IsPathRooted($Root)) { throw 'Use an absolute workspace path.' }
    $Root = (Resolve-Path -LiteralPath $Root).Path
    $locator = Join-Path $Root 'tools\PYTHON_LOCATOR.ps1'
    $engine = Join-Path $Root 'vea\code\vea_population_v1.py'
    $config = Join-Path $Root 'vea\configs\vea_population_v1.json'
    foreach ($path in @($locator,$engine,$config)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
    }
    if ($Action -eq 'Resume' -and -not $ResumeFrom) { throw 'Resume requires -ResumeFrom with a previous population Run folder.' }
    if ($Action -ne 'Resume' -and $ResumeFrom) { throw '-ResumeFrom is only supported with -Action Resume.' }
    if ($Action -ne 'Verify' -and $RunDirectory) { throw '-RunDirectory is only supported with -Action Verify.' }
    . $locator
    $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    foreach ($name in @('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS','VECLIB_MAXIMUM_THREADS','BLIS_NUM_THREADS')) {
        [Environment]::SetEnvironmentVariable($name,'1','Process')
    }
    [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $engineAction = $Action.ToLowerInvariant()
    if ($Action -eq 'Resume') { $engineAction = 'run' }
    $arguments = @('-B','-u',$engine,'--root',$Root,'--config',$config,'--action',$engineAction)
    if ($ResumeFrom) { $arguments += @('--resume',$ResumeFrom) }
    if ($RunDirectory) { $arguments += @('--run-dir',$RunDirectory) }
    Write-Host "VEA population runner v1.0 $Action | workspace=$Root"
    Write-Host "Python: $python"
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = $null
    & $python @arguments
    $exitCode = $global:LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($null -eq $exitCode) { throw 'Python returned no exit code; completion is not confirmed.' }
} catch {
    [Console]::Error.WriteLine($_.ToString())
    $exitCode = 1
} finally {
    foreach ($name in $variables) { [Environment]::SetEnvironmentVariable($name,$savedEnvironment[$name],'Process') }
    [Console]::OutputEncoding = $oldConsoleEncoding
}
exit $exitCode
