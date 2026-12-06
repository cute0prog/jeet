#Requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Prepare','Push','Status')]
    [string]$Action,
    [string]$Root = 'D:\jeet_vea',
    [string]$OutputRoot = 'D:\JEET_TRANSFER\VEA_GITHUB_ARCHIVE',
    [string]$ArchiveDirectory = '',
    [string]$PythonExe = '',
    [string]$UserName = '',
    [string]$UserEmail = ''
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

function Assert-OrdinaryPath([string]$Path) {
    $current = [IO.Path]::GetFullPath($Path)
    while ($current) {
        if (Test-Path -LiteralPath $current) {
            $item = Get-Item -LiteralPath $current -Force
            if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Linked/junction paths are not supported for this archive operation: $current"
            }
            if ($current -ine $Path -and -not $item.PSIsContainer) {
                throw "A parent path is a file: $current"
            }
        }
        $parent = Split-Path -Parent $current
        if ($parent -eq $current) { break }
        $current = $parent
    }
}

function Write-ConsoleLog([string]$Text, [bool]$IsError = $false) {
    if ($IsError) { [Console]::Error.WriteLine($Text) } else { [Console]::WriteLine($Text) }
    if ($null -ne $script:LogWriter) {
        if ($IsError) { $script:LogWriter.WriteLine('[stderr] ' + $Text) } else { $script:LogWriter.WriteLine($Text) }
        $script:LogWriter.Flush()
    }
}

try {
    if ($env:OS -ne 'Windows_NT') { throw 'Run this entry point in Windows PowerShell on the VEA PC.' }
    foreach ($value in @($Root,$OutputRoot)) {
        if (-not [IO.Path]::IsPathRooted($value)) { throw 'Use absolute workspace and archive-output paths.' }
    }
    $Root = [IO.Path]::GetFullPath($Root).TrimEnd([char[]]'\/')
    $OutputRoot = [IO.Path]::GetFullPath($OutputRoot).TrimEnd([char[]]'\/')
    if (-not (Test-Path -LiteralPath $Root -PathType Container)) { throw "Existing VEA workspace not found: $Root" }
    Assert-OrdinaryPath $Root
    Assert-OrdinaryPath $OutputRoot
    $sourcePrefix = $Root + [IO.Path]::DirectorySeparatorChar
    $outputPrefix = $OutputRoot + [IO.Path]::DirectorySeparatorChar
    if ($OutputRoot -ieq $Root -or $OutputRoot.StartsWith($sourcePrefix,[StringComparison]::OrdinalIgnoreCase) -or $Root.StartsWith($outputPrefix,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Archive OutputRoot must be separate from the running VEA workspace, without overlapping parent/child paths.'
    }
    if ($OutputRoot -ieq ([IO.Path]::GetPathRoot($OutputRoot).TrimEnd([char[]]'\/'))) {
        throw 'Choose a dedicated archive-output folder, not a drive root.'
    }
    if ($ArchiveDirectory) {
        if (-not [IO.Path]::IsPathRooted($ArchiveDirectory)) { throw 'Use an absolute existing ArchiveDirectory.' }
        $ArchiveDirectory = [IO.Path]::GetFullPath($ArchiveDirectory).TrimEnd([char[]]'\/')
        if (-not $ArchiveDirectory.StartsWith($outputPrefix,[StringComparison]::OrdinalIgnoreCase) -or -not (Test-Path -LiteralPath $ArchiveDirectory -PathType Container)) {
            throw 'ArchiveDirectory must be an existing folder inside OutputRoot.'
        }
        Assert-OrdinaryPath $ArchiveDirectory
    }
    $locator = Join-Path $Root 'tools\PYTHON_LOCATOR.ps1'
    $engine = Join-Path $PSScriptRoot 'vea_completed_github_archive_v1.py'
    foreach ($path in @($locator,$engine)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
        Assert-OrdinaryPath $path
    }
    # Existing locator only reads machine preferences; this package installs nothing.
    . $locator
    $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe

    # Every output belongs to the external archive folder. Never use the source .local.
    $logDir = Join-Path $OutputRoot 'console'
    Assert-OrdinaryPath $logDir
    [void][IO.Directory]::CreateDirectory($logDir)
    $logName = 'VEA_ARCHIVE_' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '_' + $Action + '_' + [Guid]::NewGuid().ToString('N').Substring(0,8) + '.txt'
    $logPath = Join-Path $logDir $logName
    $encoding = New-Object System.Text.UTF8Encoding -ArgumentList $false
    $script:LogWriter = New-Object System.IO.StreamWriter -ArgumentList @($logPath,$false,$encoding)
    [Console]::OutputEncoding = $encoding

    $arguments = New-Object 'System.Collections.Generic.List[string]'
    foreach ($value in @('-B','-u',$engine,'--action',$Action.ToLowerInvariant(),'--root',$Root,'--output-root',$OutputRoot)) { $arguments.Add($value) }
    foreach ($pair in @(
        @('--archive-dir',$ArchiveDirectory), @('--user-name',$UserName), @('--user-email',$UserEmail)
    )) { if ($pair[1]) { $arguments.Add([string]$pair[0]); $arguments.Add([string]$pair[1]) } }

    Write-ConsoleLog "VEA completed experiment GitHub archive v1 $Action | source=$Root"
    Write-ConsoleLog "External output: $OutputRoot"
    Write-ConsoleLog "Python: $python"
    Write-ConsoleLog ('Started UTC: ' + [DateTime]::UtcNow.ToString('o'))
    Write-ConsoleLog "Console log: $logPath"
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $python
    $start.Arguments = (($arguments.ToArray() | ForEach-Object { Quote-NativeArgument $_ }) -join ' ')
    $start.WorkingDirectory = $PSScriptRoot
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = $encoding
    $start.StandardErrorEncoding = $encoding
    $start.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $start.EnvironmentVariables['PYTHONUTF8'] = '1'
    $start.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
    $start.EnvironmentVariables['VEA_ARCHIVE_CONSOLE_LOG'] = $logPath
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $start
    if (-not $process.Start()) { throw 'Archive Python process did not start.' }
    Write-ConsoleLog ('Archive Python PID: ' + $process.Id)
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
        try { if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() } } catch { [Console]::Error.WriteLine('The archive child process could not be closed. Inspect the external archive status before restarting.') }
        $process.Dispose()
    }
    if ($null -ne $script:LogWriter) { $script:LogWriter.Dispose(); $script:LogWriter = $null }
    [Console]::OutputEncoding = $oldConsoleEncoding
    if ($logPath) { Write-Host "Console log: $logPath" }
}
exit $exitCode
