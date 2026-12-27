$ErrorActionPreference = 'Stop'
# Guard the launcher before touching the shared log or Tcl cache. An existing
# Python process handles activation. During its startup there is nothing to raise yet.
$firstLauncher = $false
$launcherGuard = [Threading.Mutex]::new($false, 'Local\BetterSymphoria.Launcher', [ref]$firstLauncher)
if (-not $firstLauncher) {
    $showPanel = $null
    if ([Threading.EventWaitHandle]::TryOpenExisting('Local\BetterSymphoria.ShowPanel', [ref]$showPanel)) {
        [void]$showPanel.Set()
        $showPanel.Dispose()
    }
    $launcherGuard.Dispose()
    exit 0
}
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPYCACHEPREFIX = Join-Path $PSScriptRoot '.cache\pycache'
$env:TEMP = Join-Path $PSScriptRoot '.cache\tmp'
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
$startupLog = Join-Path $PSScriptRoot '.cache\startup.log'
Set-Content -LiteralPath $startupLog -Value ("Startup: " + (Get-Date -Format o)) -Encoding UTF8
try {
    # Runtime packages are replaced during Codex updates. Resolve installed
    # versions each launch instead of persisting a versioned WindowsApps path.
    $runtimeFolders = @()
    # Standard users can read registered package locations even when listing
    # the WindowsApps parent directory itself is denied.
    $packageRegistry = 'Registry::HKEY_CLASSES_ROOT\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages'
    foreach ($packageKey in @(Get-ChildItem -LiteralPath $packageRegistry -ErrorAction SilentlyContinue)) {
        if ($packageKey.PSChildName -notlike 'OpenAI.CodexPrimaryRuntime*') { continue }
        $package = Get-ItemProperty -LiteralPath $packageKey.PSPath -ErrorAction SilentlyContinue
        if ($package.PackageRootFolder) {
            $runtimeFolders += [pscustomobject]@{ Name=$packageKey.PSChildName; FullName=$package.PackageRootFolder }
        }
    }
    $runtimeFolders += @(Get-ChildItem -LiteralPath (Join-Path $env:ProgramFiles 'WindowsApps') `
        -Directory -Filter 'OpenAI.CodexPrimaryRuntime*' -ErrorAction SilentlyContinue)
    $runtimeFolders = @($runtimeFolders | Sort-Object FullName -Unique)
    $runtimeFolders = @($runtimeFolders | Sort-Object -Property @{
        Expression = {
            if ($_.Name -match '_(\d+\.\d+\.\d+\.\d+)_') { [version]$Matches[1] }
            else { [version]'0.0.0.0' }
        }; Descending = $true
    })
    $pythonRuntime = $null
    # Probe the exact dependencies used by this application. An incomplete or
    # incompatible new package should not prevent trying another installed one.
    $probe = 'import sys; sys.path.insert(0,sys.argv[1]); import tkinter, numpy, PIL, cv2, windows_capture; r=tkinter.Tk(); r.withdraw(); r.update_idletasks(); print(sys.version.split()[0],tkinter.TclVersion); r.destroy()'
    foreach ($runtimeFolder in $runtimeFolders) {
        $candidate = Join-Path $runtimeFolder.FullName 'dependencies\python\python.exe'
        if (-not (Test-Path -LiteralPath $candidate)) { continue }
        $runtimeTcl = Join-Path (Split-Path -Parent $candidate) 'tcl'
        if ((Test-Path -LiteralPath (Join-Path $runtimeTcl 'tcl8.6\init.tcl')) -and
            (Test-Path -LiteralPath (Join-Path $runtimeTcl 'tk8.6\tk.tcl'))) {
            # Tcl cannot reliably traverse protected WindowsApps package paths.
            # Cache the matching scripts locally, keyed by installed version.
            $cachedTcl = Join-Path $PSScriptRoot ('.cache\tcl\' + $runtimeFolder.Name)
            $cacheReady = Join-Path $cachedTcl '.ready'
            if (-not (Test-Path -LiteralPath $cacheReady)) {
                New-Item -ItemType Directory -Force -Path $cachedTcl | Out-Null
                Get-ChildItem -LiteralPath $runtimeTcl -Directory | Where-Object {
                    $_.Name -in @('tcl8', 'tcl8.6', 'tk8.6', 'reg1.3', 'dde1.4')
                } | ForEach-Object {
                    Copy-Item -LiteralPath $_.FullName -Destination $cachedTcl -Recurse -Force
                }
                Set-Content -LiteralPath $cacheReady -Value $runtimeTcl -Encoding UTF8
            }
            $env:TCL_LIBRARY = Join-Path $cachedTcl 'tcl8.6'
            $env:TK_LIBRARY = Join-Path $cachedTcl 'tk8.6'
        } else {
            $env:TCL_LIBRARY = Join-Path $PSScriptRoot '.deps\tcl\tcl8.6'
            $env:TK_LIBRARY = Join-Path $PSScriptRoot '.deps\tcl\tk8.6'
        }
        $ErrorActionPreference = 'Continue'
        $probeOutput = & $candidate -c $probe (Join-Path $PSScriptRoot '.deps') 2>&1
        $probeCode = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        Add-Content -LiteralPath $startupLog -Value ("Probe: $candidate`n$probeOutput") -Encoding UTF8
        if ($probeCode -eq 0) { $pythonRuntime = $candidate; break }
    }
    if (-not $pythonRuntime) {
        throw 'No compatible Codex Python runtime was found. Open/update Codex, then try again. See .cache\startup.log for details.'
    }
    Add-Content -LiteralPath $startupLog -Value ("Using: " + $pythonRuntime) -Encoding UTF8
    # Native stderr includes harmless libpng warnings. Record them without
    # interpreting them as terminating PowerShell exceptions (Windows PS 5.1).
    $ErrorActionPreference = 'Continue'
    & $pythonRuntime (Join-Path $PSScriptRoot 'azur_promilia_overlay.py') @args 2>&1 | ForEach-Object {
        Add-Content -LiteralPath $startupLog -Value ($_ | Out-String) -Encoding UTF8
        Write-Output $_
    }
    $applicationExitCode = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($applicationExitCode -ne 0) { throw "Application exited with code $applicationExitCode" }
} catch {
    Add-Content -LiteralPath $startupLog -Value ($_ | Out-String) -Encoding UTF8
    Write-Error $_ -ErrorAction Continue
    exit 1
} finally {
    $launcherGuard.Dispose()
}
