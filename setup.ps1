param([string]$PythonExe)

$ErrorActionPreference = 'Stop'

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -or
    -not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    throw 'FFmpeg and FFprobe must be available on PATH.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    $venvPython = '.\.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $pythonArgs = @()
        if (-not $PythonExe) {
            if (Get-Command py -ErrorAction SilentlyContinue) {
                $PythonExe = 'py'
                $pythonArgs = @('-3.12')
            } else {
                $PythonExe = 'python'
            }
        }
        & $PythonExe @pythonArgs -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) and sys.maxsize > 2**32 else 1)'
        if ($LASTEXITCODE -ne 0) { throw 'Use Python 3.12 64-bit.' }
        & $PythonExe @pythonArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
    }
    & $venvPython -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Python dependencies.' }
    & $venvPython -m foo_sonic model
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the MusiCNN model.' }
} finally {
    Pop-Location
}
