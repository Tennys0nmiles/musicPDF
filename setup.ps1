# musicPDF setup for Windows (10/11, 64-bit). Run setup.bat (double-click), or:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# Downloads the programs musicPDF drives into .\vendor (about 300 MB of downloads,
# 500 MB unpacked; nothing is installed system-wide, no admin rights needed), makes a
# Python environment, and adds a "musicPDF" shortcut to the Desktop and Start menu.
# Safe to re-run: finished steps are skipped.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest crawls while drawing its progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.IO.Compression.FileSystem

$Root = $PSScriptRoot
$Vendor = Join-Path $Root "vendor"
$Dl = Join-Path $Vendor "download"
New-Item -ItemType Directory -Force $Dl | Out-Null

# Our music reader: musicPDF-omr, our own copy of Audiveris 5.11 (AGPL-3.0), built by that
# repository's release workflow. Changing $OmrRelease makes setup replace an older copy.
$OmrRelease = "mp10"
$AudiverisUrl = "https://github.com/Tennys0nmiles/musicPDF-omr/releases/download/$OmrRelease/Audiveris-5.11.0-windowsConsole-x86_64.msi"
$UvUrl = "https://github.com/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip"
$TessdataUrl = "https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata"

function Get-File([string]$Url, [string]$Path) {
    Write-Host "   downloading $(Split-Path $Url -Leaf)"
    if (Get-Command curl.exe -ErrorAction SilentlyContinue) {  # built into Windows 10+, much faster
        & curl.exe -fL --retry 3 --progress-bar -o $Path $Url
        if ($LASTEXITCODE -ne 0) { throw "download failed: $Url" }
    } else {
        Invoke-WebRequest -Uri $Url -OutFile $Path -UseBasicParsing
    }
}

# Unpack an .msi without installing it (an "administrative install" into a folder).
function Expand-Msi([string]$Msi, [string]$Dest) {
    if (Test-Path $Dest) { Remove-Item -Recurse -Force $Dest }
    $p = Start-Process msiexec.exe -ArgumentList "/a `"$Msi`" /qn TARGETDIR=`"$Dest`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "unpacking $(Split-Path $Msi -Leaf) failed (msiexec exit code $($p.ExitCode))" }
}

$Audiveris = Join-Path $Vendor "audiveris"
$OmrMarker = Join-Path $Audiveris "RELEASE"
$installed = if (Test-Path $OmrMarker) { (Get-Content $OmrMarker -Raw).Trim() } else { "" }
if (-not (Get-ChildItem $Audiveris -Filter "Audiveris*.exe" -ErrorAction SilentlyContinue) -or $installed -ne $OmrRelease) {
    Write-Host "== Music reader (musicPDF-omr $OmrRelease)"
    $msi = Join-Path $Dl "audiveris.msi"
    Get-File $AudiverisUrl $msi
    $x = Join-Path $Dl "audiveris-msi"
    Expand-Msi $msi $x
    $exe = Get-ChildItem $x -Recurse -Filter "Audiveris*.exe" | Sort-Object { $_.Name.Length } | Select-Object -First 1
    if (-not $exe) { throw "Audiveris.exe not found in the installer" }
    if (Test-Path $Audiveris) { Remove-Item -Recurse -Force $Audiveris }
    Move-Item $exe.DirectoryName $Audiveris
    # (Our build has a 2 GB Java heap built in.)
    Set-Content -Path $OmrMarker -Value $OmrRelease
}

# The music reader reads titles and lyrics with Tesseract's English model (our own text
# reader, ocr.py, does the rest).
$Tesseract = Join-Path $Vendor "tesseract"
$file = Join-Path $Tesseract "tessdata\eng.traineddata"
if (-not (Test-Path $file) -or (Get-Item $file).Length -eq 0) {
    Write-Host "== English text model (for the music reader)"
    New-Item -ItemType Directory -Force (Join-Path $Tesseract "tessdata") | Out-Null
    Get-File $TessdataUrl $file
}

# The music reader looks for that model in its own config folder.
$AudiverisTessdata = Join-Path $env:APPDATA "AudiverisLtd\audiveris\tessdata"
if (-not (Test-Path (Join-Path $AudiverisTessdata "eng.traineddata"))) {
    New-Item -ItemType Directory -Force $AudiverisTessdata | Out-Null
    Copy-Item (Join-Path $Tesseract "tessdata\eng.traineddata") $AudiverisTessdata
}

# Python: uv fetches its own copy into vendor\python (any installed Python is left alone).
$Uv = Join-Path $Vendor "uv\uv.exe"
if (-not (Test-Path $Uv)) {
    Write-Host "== Python"
    $zip = Join-Path $Dl "uv.zip"
    Get-File $UvUrl $zip
    Expand-Archive -Force $zip (Join-Path $Vendor "uv")
}
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Vendor "python"
$env:UV_CACHE_DIR = Join-Path $Dl "uv-cache"
$Venv = Join-Path $Root ".venv"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    & $Uv venv --quiet --managed-python --python 3.12 $Venv
    if ($LASTEXITCODE -ne 0) { throw "making the Python environment failed" }
}
& $Uv pip install --quiet --python (Join-Path $Venv "Scripts\python.exe") -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "installing Python packages failed" }
# The symbol detector's runtime: optional, the app reads scans without it
& $Uv pip install --quiet --python (Join-Path $Venv "Scripts\python.exe") onnxruntime
if ($LASTEXITCODE -ne 0) { Write-Host "(no onnxruntime for this computer: scans and photos are read without the symbol detector)" }

# Shortcuts: "musicPDF" on the Desktop and in the Start menu. pythonw runs it without a console window.
$Pythonw = Join-Path $Venv "Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { $Pythonw = Join-Path $Venv "Scripts\python.exe" }
$Shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    if (-not $dir) { continue }
    $lnk = $Shell.CreateShortcut((Join-Path $dir "musicPDF.lnk"))
    $lnk.TargetPath = $Pythonw
    $lnk.Arguments = "`"$(Join-Path $Root 'musicpdf.py')`" --app"
    $lnk.WorkingDirectory = $Root
    $lnk.IconLocation = Join-Path $Root "icon.ico"
    $lnk.Description = "Transpose sheet-music PDFs and make practice tracks"
    $lnk.Save()
}

Remove-Item -Recurse -Force $Dl -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "Done. Open musicPDF from the shortcut on your Desktop or in the Start menu."
