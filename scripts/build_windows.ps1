# Build a portable Windows executable for Local PDF Redaction.
# Run from the repository root on Windows 10/11 with Python 3.10+.

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv-build")) {
    py -m venv .venv-build
}

& ".\.venv-build\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv-build\Scripts\python.exe" -m pip install -e ".[desktop]" pyinstaller

$Version = (& ".\.venv-build\Scripts\python.exe" -c "from local_pdf_redaction import __version__; print(__version__)").Trim()
$Icon = "packaging\icon.ico"
$PyInstallerArgs = @(
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--name", "LocalPDFRedaction",
    "--collect-all", "local_pdf_redaction",
    "--collect-all", "pymupdf",
    "--collect-all", "webview",
    "--collect-all", "clr_loader"
)

if (Test-Path $Icon) {
    $PyInstallerArgs += @("--icon", $Icon)
}

$TessData = "packaging\tessdata"
if (Test-Path $TessData) {
    $PyInstallerArgs += @("--add-data", "$TessData;tessdata")
}

$PyInstallerArgs += "desktop_app.py"

& ".\.venv-build\Scripts\pyinstaller.exe" @PyInstallerArgs

$DistDir = Join-Path $Root "dist"
$ZipPath = Join-Path $DistDir "LocalPDFRedaction-windows-x64-v$Version.zip"
if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}

Compress-Archive -Path (Join-Path $DistDir "LocalPDFRedaction.exe") -DestinationPath $ZipPath
Write-Host "Build complete:"
Write-Host (Join-Path $DistDir "LocalPDFRedaction.exe")
Write-Host $ZipPath
