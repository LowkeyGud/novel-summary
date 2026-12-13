# Build the Python sidecar into a standalone exe with PyInstaller.
#
# Usage (from the repo root, exactly as documented in README.md):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build-sidecar.ps1
#
# What it does:
#   1. Locates Python (python, then the py launcher).
#   2. Creates sidecar\.venv-build if missing; installs sidecar\requirements.txt
#      and PyInstaller into it.
#   3. Runs PyInstaller from the sidecar directory.
#   4. Copies the result to src-tauri\binaries\novel-summary-sidecar-<target>.exe
#      (the file name the Tauri `externalBin` mechanism expects on Windows).
#
# Any failing step aborts the script with exit code 1.

param(
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'

# Repo root = parent of scripts\ (script location is stable regardless of cwd).
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

function Get-Sha256Hex([string]$text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
        $hash = $sha.ComputeHash($bytes)
        return ([System.BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Get-SidecarInputHash([string]$root) {
    $sidecarRoot = Join-Path $root 'sidecar'
    $contractsRoot = Join-Path $root 'contracts'
    $scriptPath = Join-Path $root 'scripts\build-sidecar.ps1'

    $files = New-Object System.Collections.Generic.List[System.IO.FileInfo]
    if (Test-Path $sidecarRoot) {
        Get-ChildItem -Path $sidecarRoot -Recurse -File | Where-Object {
            $p = $_.FullName
            $p -notmatch '\\(\.venv-build|build|dist|__pycache__)\\' -and
            $_.Name -ne '_build_stamp.py' -and
            $_.Name -ne '.build.sha256' -and
            $_.Extension -ne '.spec'
        } | ForEach-Object { $files.Add($_) }
    }
    if (Test-Path $contractsRoot) {
        Get-ChildItem -Path $contractsRoot -Recurse -File | Where-Object {
            $_.FullName -notmatch '\\__pycache__\\'
        } | ForEach-Object { $files.Add($_) }
    }
    if (Test-Path $scriptPath) {
        $files.Add((Get-Item $scriptPath))
    }

    $sb = New-Object System.Text.StringBuilder
    foreach ($f in ($files | Sort-Object FullName)) {
        $h = (Get-FileHash -Path $f.FullName -Algorithm SHA256).Hash
        [void]$sb.AppendLine("$($f.FullName)=$h")
    }
    return Get-Sha256Hex $sb.ToString()
}

# ---------------------------------------------------------------------------
# 1. Locate Python
# ---------------------------------------------------------------------------
$python = $null
foreach ($candidate in @('python', 'py')) {
    $found = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($null -ne $found) { $python = $candidate; break }
}
if ($null -eq $python) {
    Write-Host "ERROR: no Python found (tried 'python' and 'py'). Install Python 3.12+ first." -ForegroundColor Red
    exit 1
}
& $python --version | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: '$python' is present but not runnable (Windows Store stub?)." -ForegroundColor Red
    exit 1
}
Write-Host "Using Python: $python"

# ---------------------------------------------------------------------------
# 2. Build venv + install dependencies
# ---------------------------------------------------------------------------
$venvDir = Join-Path $repoRoot 'sidecar\.venv-build'
if (-not (Test-Path (Join-Path $venvDir 'Scripts\python.exe'))) {
    Write-Host "Creating build venv at $venvDir"
    & $python -m venv $venvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: venv creation failed (exit $LASTEXITCODE)." -ForegroundColor Red
        exit 1
    }
}
$venvPython = Join-Path $venvDir 'Scripts\python.exe'
$pyinstaller = Join-Path $venvDir 'Scripts\pyinstaller.exe'

$reqPath = Join-Path $repoRoot 'sidecar\requirements.txt'
$reqStampPath = Join-Path $venvDir '.req.sha256'
$pyVer = (& $venvPython --version 2>&1) | Out-String
$reqHash = Get-Sha256Hex ("$($pyVer.Trim())`n" + (Get-FileHash -Path $reqPath -Algorithm SHA256).Hash)
$cachedReqHash = if (Test-Path $reqStampPath) { (Get-Content -Path $reqStampPath -Raw).Trim() } else { '' }

if ($Clean -or ($reqHash -ne $cachedReqHash) -or -not (Test-Path $pyinstaller)) {
    Write-Host "Installing sidecar runtime requirements..."
    & $venvPython -m pip install --quiet -r $reqPath
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: pip install of sidecar\requirements.txt failed." -ForegroundColor Red
        exit 1
    }

    Write-Host "Installing PyInstaller..."
    & $venvPython -m pip install --quiet 'pyinstaller>=6'
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: pip install of pyinstaller failed." -ForegroundColor Red
        exit 1
    }
    Set-Content -Path $reqStampPath -Value $reqHash -Encoding UTF8
} else {
    Write-Host "Sidecar requirements unchanged; skipping pip install." -ForegroundColor DarkGray
}

# ---------------------------------------------------------------------------
# 2b. Skip PyInstaller if sidecar inputs and outputs are already up to date
# ---------------------------------------------------------------------------
$resourceDest = Join-Path $repoRoot 'src-tauri\resources\sidecar'
$target = Join-Path $repoRoot 'src-tauri\binaries\novel-summary-sidecar-x86_64-pc-windows-msvc.exe'
$resourceExe = Join-Path $resourceDest 'novel-summary-sidecar.exe'
$buildStampFile = Join-Path $repoRoot 'sidecar\.build.sha256'
$inputHash = Get-SidecarInputHash $repoRoot
$cachedInputHash = if (Test-Path $buildStampFile) { (Get-Content -Path $buildStampFile -Raw).Trim() } else { '' }

if (-not $Clean -and ($inputHash -eq $cachedInputHash) -and (Test-Path $resourceExe) -and (Test-Path $target)) {
    Write-Host "Sidecar inputs unchanged; skipping PyInstaller." -ForegroundColor Green
    exit 0
}

# Generate build stamp from git HEAD + UTC timestamp (only when rebuilding)
$gitSha = (& git -C $repoRoot rev-parse --short HEAD 2>$null)
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($gitSha)) { $gitSha = 'nogit' }
$utcStamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$buildId = "$($gitSha.Trim())-$utcStamp"
$stampPath = Join-Path $repoRoot 'sidecar\_build_stamp.py'
Set-Content -Path $stampPath -Value "BUILD_ID = `"$buildId`"`n" -Encoding UTF8
Write-Host "Sidecar build_id: $buildId"

# ---------------------------------------------------------------------------
# 3. Run PyInstaller from the sidecar directory
# ---------------------------------------------------------------------------
# NOVEL_SUMMARY_GTK_BIN — WeasyPrint's GTK runtime override (PDF export).
#   WeasyPrint needs the GTK3 runtime DLLs, which ship neither in the wheel
#   nor inside this exe: THE FROZEN BINARY IS NOT SELF-CONTAINED FOR PDF
#   WITHOUT GTK. Runtime resolution order (sidecar/exporter/_gtk.py):
#     1. NOVEL_SUMMARY_GTK_BIN env var (semicolon-separated list allowed)
#     2. <repo>/.gtk3/bin              (repo-local, git-ignored)
#     3. C:\Program Files\GTK3-Runtime Win64\bin
#     4. %LOCALAPPDATA%\Programs\GTK\bin
#   Python 3.14 IGNORES PATH for dependent-DLL resolution, so the
#   os.add_dll_directory() call in _gtk.py — not PATH — is what makes PDF
#   work in frozen mode. For PDF export a machine running the frozen exe
#   needs the GTK runtime installed (candidates 1/3/4 above); candidates
#   2/.gtk3 resolves against sys._MEIPASS inside the onefile exe and only
#   works if the GTK DLLs are explicitly bundled beside the exe (not done
#   by this script).
#
# Why the extra flags:
#   * --paths <repo_root>: lets PyInstaller's analyzer resolve the frozen
#     `contracts` package (contracts\entities.py), which sidecar\main.py and
#     the routers import from the repo root instead of sidecar\.
#   * --hidden-import contracts.entities: same package, imported dynamically
#     enough that an explicit hint keeps it in the bundle.
#   * --add-data <repo_root>\contracts\schema.sql;contracts: bundles the SQL
#     schema next to the package inside the exe, so in frozen mode it is found
#     under sys._MEIPASS\contracts\schema.sql (importlib.resources / Path(__file__)
#     in contracts land inside the extraction dir).
$distSidecarDir = Join-Path $repoRoot 'sidecar\dist\novel-summary-sidecar'
if (Test-Path $distSidecarDir) {
    Remove-Item -Recurse -Force $distSidecarDir -ErrorAction SilentlyContinue
}
$buildWorkDir = Join-Path $repoRoot 'sidecar\build'
if ($Clean -and (Test-Path $buildWorkDir)) {
    Remove-Item -Recurse -Force $buildWorkDir -ErrorAction SilentlyContinue
}
$pyinstallerArgs = @(
    '--onedir',
    '--noconfirm'
)
if ($Clean) {
    $pyinstallerArgs += '--clean'
}
$pyinstallerArgs += @(
    '--console',
    '--name', 'novel-summary-sidecar',
    '--distpath', 'dist',
    '--workpath', 'build',
    '--paths', $repoRoot,
    '--hidden-import', 'contracts.entities',
    '--add-data', "$repoRoot\contracts\schema.sql;contracts",
    '--add-data', "$repoRoot\sidecar\db\migrations;db\migrations",
    '--add-data', "$repoRoot\sidecar\scraper\adapters\configs;scraper\adapters\configs",
    '--add-data', "$repoRoot\sidecar\summarizer\profiles;summarizer\profiles",
    # Exporter templates (templates/chapter.css + templates/cover.html) are
    # read via Path(__file__)/templates — plain data files static analysis
    # never bundles. Found by the Phase 2 frozen-binary smoke test: without
    # this, EVERY export (EPUB/TXT/PDF) fails inside the exe with
    # "No such file or directory: <_MEIPASS>\exporter\templates\chapter.css".
    '--add-data', "$repoRoot\sidecar\exporter\templates;exporter\templates",
    # Phase 1-A (scraping engine): trafilatura ships YAML query/data files that
    # static analysis misses; playwright bundles its node driver + browsers
    # launcher. --collect-all keeps both working inside the frozen exe.
    '--collect-all', 'trafilatura',
    '--collect-all', 'playwright',
    '--collect-all', 'readability',
    '--hidden-import', 'tenacity',
    '--hidden-import', 'yaml',
    '--hidden-import', 'pypdf',
    # Phase 1-C & Phase 7 (export engine) + Phase 2 (runner):
    #   * ebooklib ships data/templates the analyzer misses;
    #   * lxml is a C-extension package (bundled DLLs).
    '--collect-all', 'ebooklib',
    '--collect-all', 'lxml',
    # Cheap insurance for lazily-imported modules the Phase 2 runner pulls in
    # (all three exist in this repo; a missing module would FAIL the build,
    # which is why the jobs.* pair below is guarded instead).
    '--hidden-import', 'summarizer.providers.generic_chat',
    '--hidden-import', 'summarizer.browser',
    '--hidden-import', 'scraper.registry',
    # Reader v4: edge-tts is imported lazily inside sidecar/tts/engine.py, so
    # static analysis would drop it from the bundle and the neural voice
    # picker would report "unavailable" in the installed app.
    '--collect-all', 'edge_tts',
    # Offline neural voice packs: tts/neural.py imports kokoro_onnx /
    # sherpa_onnx lazily, and the native runtimes they pull in (onnxruntime
    # provider DLLs, sherpa-onnx C++ engine, numpy C extensions) need
    # collect-all to land in the bundle.
    '--collect-all', 'kokoro_onnx',
    '--collect-all', 'sherpa_onnx',
    '--collect-all', 'onnxruntime',
    '--collect-all', 'numpy',
    # kokoro_onnx's phonemizer chain ships data/DLLs static analysis misses:
    # language_tags JSON, the espeak-ng loader lib + data, and phonemizer.
    '--collect-all', 'language_tags',
    '--collect-all', 'espeakng_loader',
    '--collect-all', 'phonemizer',
    '--collect-all', 'colorlog',
    '--hidden-import', 'routers.tts',
    '--hidden-import', 'routers.providers',
    '--hidden-import', 'covers',
    '--exclude-module', 'tkinter',
    '--exclude-module', 'pydoc',
    '--exclude-module', 'doctest',
    '--exclude-module', 'pytest',
    '--exclude-module', 'IPython',
    '--exclude-module', 'matplotlib',
    '--exclude-module', 'scipy',
    '--exclude-module', 'pandas'
)

# jobs.runner / jobs.queue land with the Phase 2 runner. --hidden-import for
# a module that does not exist yet aborts the PyInstaller build, so the pair
# is passed ONLY when the sidecar\jobs directory exists (per-file check too:
# the sibling agents land runner.py and queue.py independently — this keeps a
# partial Phase 2 checkout from breaking the freeze). At integration time all
# four files exist and both hidden-imports are passed.
$jobsDir = Join-Path $repoRoot 'sidecar\jobs'
if (Test-Path $jobsDir) {
    foreach ($jobsModule in @('runner', 'queue')) {
        if (Test-Path (Join-Path $jobsDir "$jobsModule.py")) {
            $pyinstallerArgs += @('--hidden-import', "jobs.$jobsModule")
        }
    }
}

# Entry point must stay the FINAL argument.
$pyinstallerArgs += 'main.py'

$sidecarDir = Join-Path $repoRoot 'sidecar'
Write-Host "Running PyInstaller in $sidecarDir ..."
Push-Location $sidecarDir
& $pyinstaller @pyinstallerArgs
$pyExit = $LASTEXITCODE
Pop-Location
if ($pyExit -ne 0) {
    Write-Host "ERROR: PyInstaller failed with exit code $pyExit." -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
# 4. Copy the binary and onedir bundle where the Tauri shell expects it
# ---------------------------------------------------------------------------
# In Phase 8 onedir mode:
#   * Shipped as Tauri resource: src-tauri\resources\sidecar\* (fast cold start,
#     no unzipping extraction into %TEMP%\_MEIxxxxxx on every launch)
#   * externalBin backward-compatibility: novel-summary-sidecar-x86_64-pc-windows-msvc.exe
$onedirDist = Join-Path $repoRoot 'sidecar\dist\novel-summary-sidecar'
New-Item -ItemType Directory -Force -Path $resourceDest | Out-Null
& robocopy $onedirDist $resourceDest /MIR /MT:8 /R:2 /W:1 /NFL /NDL /NJH /NJS | Out-Null
if ($LASTEXITCODE -ge 8) {
    Write-Host "ERROR: robocopy failed with exit code $LASTEXITCODE." -ForegroundColor Red
    exit 1
}
Write-Host "Sidecar onedir bundle synced to resources: $resourceDest" -ForegroundColor Green

New-Item -ItemType Directory -Force -Path (Split-Path $target -Parent) | Out-Null
Copy-Item (Join-Path $onedirDist 'novel-summary-sidecar.exe') $target -Force

Set-Content -Path $buildStampFile -Value $inputHash -Encoding UTF8
Write-Host "Sidecar binary ready: $target" -ForegroundColor Green
