# ==============================================================================
# Build Standalone Portable Windows EXE for XCPC Resolver (Zero-Python PC Ready)
# Requires: pip install -r requirements.txt && pip install pyinstaller
# ==============================================================================
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$DistDir = Join-Path $Root 'dist'
$WorkDir = Join-Path $Root 'build'

Write-Host 'Building Nowcoder_XCPC_Resolver standalone bundle...' -ForegroundColor Cyan
& python -m PyInstaller `
  --noconfirm --onedir --windowed `
  --name 'Nowcoder_XCPC_Resolver' `
  --distpath $DistDir --workpath $WorkDir --specpath $WorkDir `
  --paths $Root `
  --collect-all customtkinter --collect-all certifi `
  --hidden-import PIL._tkinter_finder --hidden-import darkdetect --hidden-import packaging `
  --hidden-import resolver.app --hidden-import resolver.board_canvas `
  --hidden-import resolver.ceremony_art --hidden-import resolver.engine `
  --hidden-import common.nowcoder_api --hidden-import common.filters `
  --hidden-import common.models --hidden-import common.sample_data `
  --exclude-module numpy --exclude-module scipy --exclude-module matplotlib --exclude-module pandas `
  "$Root\resolver\run_resolver.py"

if ($LASTEXITCODE -ne 0) { Write-Host 'Build failed!' -ForegroundColor Red; exit $LASTEXITCODE }

$OutDir = Join-Path $DistDir 'Nowcoder_XCPC_Resolver'
if (Test-Path (Join-Path $Root 'logos')) { $dstLogos = Join-Path $OutDir 'logos'; if (Test-Path $dstLogos) { Remove-Item -Recurse -Force $dstLogos }; Copy-Item -Recurse -Force (Join-Path $Root 'logos') $dstLogos }
New-Item -ItemType Directory -Force -Path (Join-Path $OutDir 'data') | Out-Null
if (Test-Path (Join-Path $Root 'data\roster.json')) { Copy-Item -Force (Join-Path $Root 'data\roster.json') (Join-Path $OutDir 'data\roster.json') }
Write-Host "Done! Portable bundle ready at: $OutDir" -ForegroundColor Green
