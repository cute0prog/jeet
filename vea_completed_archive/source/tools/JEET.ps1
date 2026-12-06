[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('GitSetup','Status','Save','Pull','Push','EnvCheck','EnvFreeze','EnvCreate','Export','Verify','Import')]
    [string]$Action,
    [string]$Root = '',
    [string]$PythonExe = '',
    [string]$Message = '',
    [string]$UserName = '',
    [string]$UserEmail = '',
    [string]$Remote = 'https://github.com/cute0prog/jeet.git',
    [string]$Destination = '',
    [string]$Bundle = '',
    [string]$BasePython = '',
    [switch]$IncludeInputs
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$exitCode = 1
$transcriptStarted = $false
$transcriptPath = ''
$archiveLogPath = ''
try {
    if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
    $Root = (Resolve-Path -LiteralPath $Root).Path
    $logName = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ') + '_' + $Action + '_' + [Guid]::NewGuid().ToString('N').Substring(0,8) + '.txt'
    $activeLogDir = Join-Path $Root '.local\active_console'
    $archiveLogDir = Join-Path $Root '.local\git'
    New-Item -ItemType Directory -Path $activeLogDir -Force | Out-Null
    New-Item -ItemType Directory -Path $archiveLogDir -Force | Out-Null
    $transcriptPath = Join-Path $activeLogDir $logName
    $archiveLogPath = Join-Path $archiveLogDir $logName
    Start-Transcript -Path $transcriptPath | Out-Null
    $transcriptStarted = $true
    . (Join-Path $PSScriptRoot 'PYTHON_LOCATOR.ps1')
    if ($Action -eq 'EnvCreate') {
        # Bootstrap recreation with base Python, never an incomplete target venv.
        if ($BasePython) {
            $python = Resolve-JeetPython -Root $Root -Preferred $BasePython
        } elseif ($PythonExe) {
            $bootstrap = Resolve-JeetPython -Root $Root -Preferred $PythonExe
            $baseResult = & $bootstrap -c 'import sys; print(sys._base_executable)'
            if ($LASTEXITCODE -ne 0 -or -not $baseResult) { throw 'Cannot locate base Python from -PythonExe. Specify -BasePython explicitly.' }
            $BasePython = ([string]($baseResult | Select-Object -Last 1)).Trim()
            $python = Resolve-JeetPython -Root $Root -Preferred $BasePython
        } else {
            $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
            if (-not $launcher) { throw 'EnvCreate requires the Python launcher or -BasePython with the base Python 3.10 executable.' }
            $baseResult = & $launcher.Source -3.10 -c 'import sys; print(sys._base_executable)'
            if ($LASTEXITCODE -ne 0 -or -not $baseResult) { throw 'Base Python 3.10 was not found. Install the version in environment_contract.json or specify -BasePython.' }
            $BasePython = ([string]($baseResult | Select-Object -Last 1)).Trim()
            $python = Resolve-JeetPython -Root $Root -Preferred $BasePython
        }
    } else {
        $python = Resolve-JeetPython -Root $Root -Preferred $PythonExe
    }
    $cli = New-Object 'System.Collections.Generic.List[string]'
    $cli.Add('--root'); $cli.Add($Root)
    switch ($Action) {
        'GitSetup' { $helper='jeet_git.py'; $cli.Add('setup'); $cli.Add('--remote'); $cli.Add($Remote) }
        'Status' { $helper='jeet_git.py'; $cli.Add('status') }
        'Save' {
            $helper='jeet_git.py'; $cli.Add('save')
            if (-not $Message) { throw 'Save requires -Message with a short description.' }
            $cli.Add('--message'); $cli.Add($Message)
            if ($UserName) { $cli.Add('--name'); $cli.Add($UserName) }
            if ($UserEmail) { $cli.Add('--email'); $cli.Add($UserEmail) }
        }
        'Pull' { $helper='jeet_git.py'; $cli.Add('pull') }
        'Push' { $helper='jeet_git.py'; $cli.Add('push') }
        'EnvCheck' { $helper='jeet_env.py'; $cli.Add('check'); $cli.Add('--python'); $cli.Add($python) }
        'EnvFreeze' { $helper='jeet_env.py'; $cli.Add('freeze'); $cli.Add('--python'); $cli.Add($python) }
        'EnvCreate' {
            $helper='jeet_env.py'; $cli.Add('create')
            if ($BasePython) { $cli.Add('--base-python'); $cli.Add($BasePython) }
        }
        'Export' {
            $helper='jeet_handover.py'; $cli.Add('export')
            if (-not $Destination) { throw 'Export requires -Destination outside the workspace, for example E:\JEET_TRANSFER.' }
            $cli.Add('--destination'); $cli.Add($Destination)
            if ($IncludeInputs) { $cli.Add('--include-inputs') }
        }
        'Verify' {
            $helper='jeet_handover.py'; $cli.Add('verify')
            if (-not $Bundle) { throw 'Verify requires -Bundle with the complete handover folder path.' }
            $cli.Add('--bundle'); $cli.Add($Bundle)
        }
        'Import' {
            $helper='jeet_handover.py'; $cli.Add('import')
            if (-not $Bundle) { throw 'Import requires -Bundle with the complete handover folder path.' }
            $cli.Add('--bundle'); $cli.Add($Bundle)
        }
    }
    Write-Host "JEET $Action | workspace=$Root"
    & $python (Join-Path $PSScriptRoot $helper) @cli
    $exitCode = $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine($_.ToString())
    $exitCode = 1
} finally {
    if ($transcriptStarted) {
        try { Stop-Transcript | Out-Null } catch { [Console]::Error.WriteLine('Could not close the console transcript.') }
    }
    if ($transcriptPath -and (Test-Path -LiteralPath $transcriptPath -PathType Leaf)) {
        try {
            # Active logs stay outside the handover inventory until the command ends.
            Move-Item -LiteralPath $transcriptPath -Destination $archiveLogPath
            Write-Host "Console log: $archiveLogPath"
        } catch { [Console]::Error.WriteLine("Console log remains at: $transcriptPath") }
    }
}
exit $exitCode
