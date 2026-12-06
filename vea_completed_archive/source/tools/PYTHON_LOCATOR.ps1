Set-StrictMode -Version Latest

function Resolve-JeetPython {
    param([string]$Root, [string]$Preferred = '')
    if ($Preferred) {
        if (-not (Test-Path -LiteralPath $Preferred -PathType Leaf)) { throw "Python executable not found: $Preferred" }
        return (Resolve-Path -LiteralPath $Preferred).Path
    }
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    $localFile = Join-Path $Root '.local\vea-machine.json'
    if (Test-Path -LiteralPath $localFile -PathType Leaf) {
        $localConfig = Get-Content -LiteralPath $localFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($localConfig.PSObject.Properties.Name -contains 'python_executable') {
            $candidates.Add([string]$localConfig.python_executable)
        }
    }
    $candidates.Add((Join-Path $Root 'vea\.venv_paper310\Scripts\python.exe'))
    if ($env:USERPROFILE) {
        $candidates.Add((Join-Path $env:USERPROFILE 'JEET_VEA\.venv_paper310\Scripts\python.exe'))
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $candidate }
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $located = & $launcher.Source -3.10 -c 'import sys; print(sys.executable)'
        if ($LASTEXITCODE -eq 0 -and $located) {
            $candidate = ([string]($located | Select-Object -Last 1)).Trim()
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
        }
    }
    throw 'Python 3.10 was not found. Use -PythonExe with the existing VEA python.exe, or install Python 3.10 on this PC.'
}
