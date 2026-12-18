$ErrorActionPreference = "Stop"
$MmPy = Join-Path $PSScriptRoot "mm.py"
$PassedArguments = $args

function Test-PythonCommand {
    param([string[]]$Command)
    $executable = $Command[0]
    $prefix = @($Command | Select-Object -Skip 1)
    $preference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $executable @prefix -c "import sys; raise SystemExit(sys.version_info < (3, 9))" 2>$null
        return $LASTEXITCODE -eq 0
    }
    finally {
        $ErrorActionPreference = $preference
    }
}

function Invoke-MachineMaintenance {
    param([string[]]$Command)
    $executable = $Command[0]
    $prefix = @($Command | Select-Object -Skip 1)
    $preference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $executable @prefix $MmPy @PassedArguments
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $preference
    }
    exit $exitCode
}

$python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($python) {
    $command = @($python.Source)
    if (Test-PythonCommand $command) {
        Invoke-MachineMaintenance $command
    }
}

$py = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($py) {
    $command = @($py.Source, "-3")
    if (Test-PythonCommand $command) {
        Invoke-MachineMaintenance $command
    }
}

$uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($uv) {
    $preference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $uvPython = & $uv.Source python find ">=3.9" 2>$null
        $uvExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $preference
    }
    if ($uvExitCode -eq 0 -and $uvPython) {
        $command = @(([string]$uvPython).Trim())
        if (Test-PythonCommand $command) {
            Invoke-MachineMaintenance $command
        }
    }
}

$installRoot = Join-Path $env:LOCALAPPDATA "Programs\Python"
foreach ($install in Get-ChildItem -Path (Join-Path $installRoot "Python*") -Directory -ErrorAction SilentlyContinue) {
    foreach ($relativePath in @("python.exe", "bin/python")) {
        $candidate = Join-Path $install.FullName $relativePath
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $command = @($candidate)
            if (Test-PythonCommand $command) {
                Invoke-MachineMaintenance $command
            }
        }
    }
}

[Console]::Error.WriteLine("mm.ps1: Python 3.9 or newer is required. Install python, use py -3, install uv, or install Python under %LOCALAPPDATA%\Programs\Python.")
exit 1
