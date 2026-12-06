#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Preflight','SelfTest','Shape','Smoke','Scout','Budget','Freeze','Train','Calibrate','Final','Collect','Status','Verify','Unlock')]
    [string]$Action,
    [string]$Root = '',
    [string]$PythonExe = '',
    [string]$Config = '',
    [string]$PopulationDirectory = '',
    [string]$RunDirectory = '',
    [string]$SmokeDirectory = '',
    [string]$ScoutDirectory = '',
    [string]$Models = '',
    [string]$Seeds = '',
    [ValidateSet('S300','S600','Auto')][string]$Sample = 'Auto',
    [ValidateRange(1,10000)][int]$MaxJobs = 1,
    [ValidateSet('auto','cpu','cuda')][string]$Device = 'auto',
    [ValidateRange(0.01,100000)][double]$BudgetHours = 72,
    [string]$Reason = '',
    [switch]$RetryFailed
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exitCode = 1
$process = $null
$script:LogWriter = $null
$logPath = ''
$oldConsoleEncoding = [Console]::OutputEncoding

function Quote-NativeArgument([string]$Value) {
    if ($null -eq $Value) { $Value = '' }
    if ($Value.Length -gt 0 -and $Value -notmatch '[\s"]') { return $Value }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append([char]34)
    $slashes = 0
    foreach ($character in $Value.ToCharArray()) {
        if ($character -eq [char]92) { $slashes++; continue }
        if ($character -eq [char]34) {
            [void]$builder.Append([char]92, (2 * $slashes + 1))
            [void]$builder.Append([char]34)
        } else {
            [void]$builder.Append([char]92, $slashes)
            [void]$builder.Append($character)
        }
        $slashes = 0
    }
    [void]$builder.Append([char]92, (2 * $slashes))
    [void]$builder.Append([char]34)
    return $builder.ToString()
}

function Write-ConsoleLog([string]$Text, [bool]$IsError = $false) {
    if ($IsError) { [Console]::Error.WriteLine($Text) } else { [Console]::WriteLine($Text) }
    if ($null -ne $script:LogWriter) {
        if ($IsError) { $script:LogWriter.WriteLine('[stderr] ' + $Text) } else { $script:LogWriter.WriteLine($Text) }
        $script:LogWriter.Flush()
    }
}

try {
    if ($env:OS -ne 'Windows_NT') { throw 'Use this entry point in Windows PowerShell on the VEA PC.' }
    if (-not $Root) { $Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
    if (-not [IO.Path]::IsPathRooted($Root)) { throw 'Use an absolute workspace path.' }
    $Root = (Resolve-Path -LiteralPath $Root).Path
    $locator = Join-Path $Root 'tools\PYTHON_LOCATOR.ps1'
    $engine = Join-Path $Root 'vea\code\vea_forecast_v2.py'
    if (-not $Config) { $Config = Join-Path $Root 'vea\configs\vea_forecast_v2.json' }
    foreach ($path in @($locator,$engine,$Config)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
    }
    if ($Action -in @('Train','Calibrate','Final','Collect','Verify') -and -not $RunDirectory) { throw "$Action requires -RunDirectory with an existing experiment folder." }
    if ($RetryFailed -and $Action -ne 'Train') { throw '-RetryFailed is supported only with -Action Train.' }
    . $locator
    $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe
    $logDir = Join-Path $Root '.local\forecast_console'
    [void][IO.Directory]::CreateDirectory($logDir)
    $logName = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '_' + $Action + '_' + [Guid]::NewGuid().ToString('N').Substring(0,8) + '.txt'
    $logPath = Join-Path $logDir $logName
    $encoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $script:LogWriter = New-Object System.IO.StreamWriter -ArgumentList @($logPath,$false,$encoding)
    [Console]::OutputEncoding = $encoding

    $arguments = New-Object 'System.Collections.Generic.List[string]'
    foreach ($value in @('-B','-u',$engine,'--root',$Root,'--config',$Config,'--action',$Action.ToLowerInvariant())) { $arguments.Add($value) }
    foreach ($pair in @(
        @('--population-dir',$PopulationDirectory), @('--run-dir',$RunDirectory),
        @('--smoke-dir',$SmokeDirectory), @('--scout-dir',$ScoutDirectory),
        @('--models',$Models), @('--seeds',$Seeds), @('--reason',$Reason)
    )) { if ($pair[1]) { $arguments.Add([string]$pair[0]); $arguments.Add([string]$pair[1]) } }
    # Frozen run settings must not be overwritten by unused PowerShell defaults.
    if ($PSBoundParameters.ContainsKey('Sample')) { $arguments.Add('--sample'); $arguments.Add($Sample) }
    if ($PSBoundParameters.ContainsKey('MaxJobs')) { $arguments.Add('--max-jobs'); $arguments.Add($MaxJobs.ToString([Globalization.CultureInfo]::InvariantCulture)) }
    if ($PSBoundParameters.ContainsKey('Device')) { $arguments.Add('--device'); $arguments.Add($Device) }
    if ($PSBoundParameters.ContainsKey('BudgetHours')) { $arguments.Add('--budget-hours'); $arguments.Add($BudgetHours.ToString([Globalization.CultureInfo]::InvariantCulture)) }
    if ($RetryFailed) { $arguments.Add('--retry-failed') }

    Write-ConsoleLog "VEA K5 forecast runner v2 $Action | workspace=$Root"
    Write-ConsoleLog "Python: $python"
    Write-ConsoleLog ('Started UTC: ' + [DateTime]::UtcNow.ToString('o'))
    Write-ConsoleLog "Console log: $logPath"
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $python
    $start.Arguments = (($arguments.ToArray() | ForEach-Object { Quote-NativeArgument $_ }) -join ' ')
    $start.WorkingDirectory = $Root
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $encoding
    $start.StandardErrorEncoding = $encoding
    $start.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $start.EnvironmentVariables['PYTHONUTF8'] = '1'
    $start.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    $start.EnvironmentVariables['VEA_FORECAST_CONSOLE_LOG'] = $logPath
    foreach ($name in @('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS','VECLIB_MAXIMUM_THREADS','BLIS_NUM_THREADS')) { $start.EnvironmentVariables[$name] = '1' }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    if (-not $process.Start()) { throw 'Python process did not start.' }
    Write-ConsoleLog ('Python PID: ' + $process.Id)
    $stdoutTask = $process.StandardOutput.ReadLineAsync()
    $stderrTask = $process.StandardError.ReadLineAsync()
    while (-not $process.HasExited -or $null -ne $stdoutTask -or $null -ne $stderrTask) {
        $progress = $false
        if ($null -ne $stdoutTask -and $stdoutTask.IsCompleted) {
            $line = $stdoutTask.GetAwaiter().GetResult()
            if ($null -eq $line) { $stdoutTask = $null } else { Write-ConsoleLog ([string]$line); $stdoutTask = $process.StandardOutput.ReadLineAsync() }
            $progress = $true
        }
        if ($null -ne $stderrTask -and $stderrTask.IsCompleted) {
            $line = $stderrTask.GetAwaiter().GetResult()
            if ($null -eq $line) { $stderrTask = $null } else { Write-ConsoleLog ([string]$line) $true; $stderrTask = $process.StandardError.ReadLineAsync() }
            $progress = $true
        }
        if (-not $progress) { Start-Sleep -Milliseconds 100 }
    }
    $process.WaitForExit()
    $exitCode = [int]$process.ExitCode
    Write-ConsoleLog "Python exit code: $exitCode"
    Write-ConsoleLog ('Finished UTC: ' + [DateTime]::UtcNow.ToString('o'))
} catch {
    Write-ConsoleLog $_.ToString() $true
    $exitCode = 1
} finally {
    if ($null -ne $process) {
        try { if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() } } catch { [Console]::Error.WriteLine('The child process state could not be inspected; check Status before restarting.') }
        $process.Dispose()
    }
    if ($null -ne $script:LogWriter) { $script:LogWriter.Dispose(); $script:LogWriter = $null }
    [Console]::OutputEncoding = $oldConsoleEncoding
    if ($logPath) { Write-Host "Console log: $logPath" }
}
exit $exitCode
