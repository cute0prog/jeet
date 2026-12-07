#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Budget','Freeze','Train','Calibrate','Final','Compare','Collect','PackTransfer','Status','Verify','Unlock','AllDev')]
    [string]$Action,
    [string]$Root = '',
    [string]$PythonExe = '',
    [string]$PlanDirectory = '',
    [string]$RunDirectory = '',
    [string]$PopulationDirectory = '',
    [string]$S300Directory = '',
    [ValidateRange(1,10000)][int]$MaxJobs = 1,
    [ValidateSet('auto','cpu','cuda')][string]$Device = 'auto',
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
    $engine = Join-Path $Root 'vea\code\vea_s600_budget_recovery_v1.py'
    $Config = Join-Path $Root 'vea\configs\vea_s600_expansion_v1.json'
    foreach ($path in @($locator,$engine,$Config)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
    }
    # This repair targets the already completed exact S600 Prepare/Probe plan.
    if (-not $PlanDirectory) {
        $PlanDirectory = Join-Path $Root 'vea\results\s600_expansion_v1\VEA_S600_PLAN_20261206T045301Z_85472e23'
    }
    # Explicit directory inputs must be absolute existing folders, never a wildcard/latest search.
    foreach ($directory in @($PlanDirectory,$RunDirectory,$PopulationDirectory,$S300Directory)) {
        if ($directory -and (-not [IO.Path]::IsPathRooted($directory) -or -not (Test-Path -LiteralPath $directory -PathType Container))) {
            throw "Use an existing absolute folder path: $directory"
        }
    }
    if ($RetryFailed -and $Action -notin @('Train','AllDev')) { throw '-RetryFailed is supported only with -Action Train or AllDev.' }
    . $locator
    $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe
    $logDir = Join-Path $Root '.local\forecast_console'
    [void][IO.Directory]::CreateDirectory($logDir)
    $logName = 'S600_RECOVERY_' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '_' + $Action + '_' + [Guid]::NewGuid().ToString('N').Substring(0,8) + '.txt'
    $logPath = Join-Path $logDir $logName
    $encoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $script:LogWriter = New-Object System.IO.StreamWriter -ArgumentList @($logPath,$false,$encoding)
    [Console]::OutputEncoding = $encoding

    $arguments = New-Object 'System.Collections.Generic.List[string]'
    foreach ($value in @('-B','-u',$engine,'--root',$Root,'--config',$Config,'--action',$Action.ToLowerInvariant())) { $arguments.Add($value) }
    foreach ($pair in @(
        @('--plan-dir',$PlanDirectory), @('--run-dir',$RunDirectory),
        @('--population-dir',$PopulationDirectory), @('--s300-dir',$S300Directory)
    )) { if ($pair[1]) { $arguments.Add([string]$pair[0]); $arguments.Add([string]$pair[1]) } }
    # Frozen run settings must not be overwritten by unused PowerShell defaults.
    if ($PSBoundParameters.ContainsKey('MaxJobs')) { $arguments.Add('--max-jobs'); $arguments.Add($MaxJobs.ToString([Globalization.CultureInfo]::InvariantCulture)) }
    if ($PSBoundParameters.ContainsKey('Device')) { $arguments.Add('--device'); $arguments.Add($Device) }
    if ($RetryFailed) { $arguments.Add('--retry-failed') }

    Write-ConsoleLog "VEA S600 Budget recovery runner v1 $Action | workspace=$Root"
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
    $start.EnvironmentVariables['VEA_S600_CONSOLE_LOG'] = $logPath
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
