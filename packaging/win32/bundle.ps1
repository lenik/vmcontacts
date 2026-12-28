# SPDX-License-Identifier: AGPL-3.0-or-later
# Builds a self-contained Windows vmcontacts with PyInstaller.
param(
    [string]$SrcDir,
    [string]$Stage,
    [string]$Version = "0.0.0"
)

$ErrorActionPreference = "Stop"
$Work = Join-Path $env:TEMP "vmcontacts-bundle"
if (Test-Path $Work) { Remove-Item -Recurse -Force $Work }
New-Item -ItemType Directory -Force -Path $Work | Out-Null

& python -m venv (Join-Path $Work "venv")
if ($LASTEXITCODE -ne 0) { throw "python -m venv failed" }
$Py = Join-Path $Work "venv\Scripts\python.exe"
& $Py -m pip install --disable-pip-version-check -r (Join-Path $SrcDir "packaging\desktop\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

$env:VMCONTACTS_VERSION = $Version
& $Py -m PyInstaller --noconfirm --clean --distpath (Join-Path $Work "dist") --workpath (Join-Path $Work "build") `
    (Join-Path $SrcDir "packaging\desktop\vmcontacts.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

New-Item -ItemType Directory -Force -Path (Join-Path $Stage "bin") | Out-Null
Copy-Item -Path (Join-Path $Work "dist\vmcontacts\*") -Destination (Join-Path $Stage "bin") -Recurse -Force
Copy-Item -Path (Join-Path $SrcDir "LICENSE"), (Join-Path $SrcDir "README.md"), (Join-Path $SrcDir "README-zh_CN.md") -Destination $Stage
Remove-Item -Recurse -Force $Work
