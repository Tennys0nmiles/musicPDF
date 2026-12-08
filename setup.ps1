# musicPDF setup for Windows (10/11, 64-bit). Run setup.bat (double-click), or:
#   powershell -ExecutionPolicy Bypass -File setup.ps1
# Downloads the programs musicPDF drives into .\vendor (about 450 MB of downloads,
# 1.2 GB unpacked; nothing is installed system-wide, no admin rights needed), makes a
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

$AudiverisUrl = "https://github.com/Audiveris/audiveris/releases/download/5.11.0/Audiveris-5.11.0-windowsConsole-x86_64.msi"
$MuseScoreUrl = "https://github.com/musescore/MuseScore/releases/download/v4.7.5/MuseScore-Studio-4.7.5.260831071-x86_64.msi"
$UvUrl = "https://github.com/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip"
$Maven = "https://repo1.maven.org/maven2/org/bytedeco"
$TesseractJar = "$Maven/tesseract/5.5.2-1.5.13/tesseract-5.5.2-1.5.13-windows-x86_64.jar"
$LeptonicaJar = "$Maven/leptonica/1.87.0-1.5.13/leptonica-1.87.0-1.5.13-windows-x86_64.jar"
$TessdataUrl = "https://github.com/tesseract-ocr/tessdata/raw/main/eng.traineddata"
$TessdataBestUrl = "https://github.com/tesseract-ocr/tessdata_best/raw/main/eng.traineddata"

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

# Copy the programs and libraries for one platform out of a JavaCPP .jar (a zip).
function Expand-Jar([string]$Jar, [string]$Prefix, [string]$Dest) {
    $zip = [IO.Compression.ZipFile]::OpenRead($Jar)
    try {
        foreach ($e in $zip.Entries) {
            if ($e.FullName.StartsWith($Prefix) -and $e.Name -match '\.(exe|dll)$' -and $e.Name -notlike 'jni*') {
                [IO.Compression.ZipFileExtensions]::ExtractToFile($e, (Join-Path $Dest $e.Name), $true)
            }
        }
    } finally { $zip.Dispose() }
}

$Audiveris = Join-Path $Vendor "audiveris"
if (-not (Get-ChildItem $Audiveris -Filter "Audiveris*.exe" -ErrorAction SilentlyContinue)) {
    Write-Host "== Audiveris (music recognition)"
    $msi = Join-Path $Dl "audiveris.msi"
    Get-File $AudiverisUrl $msi
    $x = Join-Path $Dl "audiveris-msi"
    Expand-Msi $msi $x
    $exe = Get-ChildItem $x -Recurse -Filter "Audiveris*.exe" | Sort-Object { $_.Name.Length } | Select-Object -First 1
    if (-not $exe) { throw "Audiveris.exe not found in the installer" }
    if (Test-Path $Audiveris) { Remove-Item -Recurse -Force $Audiveris }
    Move-Item $exe.DirectoryName $Audiveris
    # Audiveris ships with an 8 GB Java heap; 2 GB is plenty for a song and leaves room on 8-16 GB machines.
    Get-ChildItem $Audiveris -Recurse -Filter "*.cfg" | ForEach-Object {
        (Get-Content $_.FullName) -replace '^java-options=-Xmx.*', 'java-options=-Xmx2G' | Set-Content $_.FullName
    }
}

$MuseScore = Join-Path $Vendor "musescore"
if (-not (Get-ChildItem (Join-Path $MuseScore "bin") -Filter "MuseScore*.exe" -ErrorAction SilentlyContinue)) {
    Write-Host "== MuseScore (transposing and engraving)"
    $msi = Join-Path $Dl "musescore.msi"
    Get-File $MuseScoreUrl $msi
    $x = Join-Path $Dl "musescore-msi"
    Expand-Msi $msi $x
    $exe = Get-ChildItem $x -Recurse -Filter "MuseScore*.exe" | Where-Object { $_.Directory.Name -eq "bin" } |
        Select-Object -First 1
    if (-not $exe) { throw "MuseScore's program not found in the installer" }
    if (Test-Path $MuseScore) { Remove-Item -Recurse -Force $MuseScore }
    Move-Item $exe.Directory.Parent.FullName $MuseScore
}

$Tesseract = Join-Path $Vendor "tesseract"
New-Item -ItemType Directory -Force $Tesseract | Out-Null
if (-not (Test-Path (Join-Path $Tesseract "tesseract.exe"))) {
    Write-Host "== Tesseract (chord-name OCR)"
    $jar = Join-Path $Dl "tesseract.jar"; Get-File $TesseractJar $jar
    Expand-Jar $jar "org/bytedeco/tesseract/windows-x86_64/" $Tesseract
    $jar = Join-Path $Dl "leptonica.jar"; Get-File $LeptonicaJar $jar
    Expand-Jar $jar "org/bytedeco/leptonica/windows-x86_64/" $Tesseract
}
foreach ($pair in @(@("tessdata", $TessdataUrl), @("tessdata_best", $TessdataBestUrl))) {
    $dir = Join-Path $Tesseract $pair[0]
    $file = Join-Path $dir "eng.traineddata"
    if (-not (Test-Path $file) -or (Get-Item $file).Length -eq 0) {
        Write-Host "== Tesseract English model ($($pair[0]))"
        New-Item -ItemType Directory -Force $dir | Out-Null
        Get-File $pair[1] $file
    }
}

# Audiveris reads titles and lyrics with the same model, from its own config folder.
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
