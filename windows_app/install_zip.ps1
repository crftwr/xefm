<#
.SYNOPSIS
    Install (or uninstall) XeFM on this machine from the portable distribution zip.

.DESCRIPTION
    The Windows counterpart of `make install-macos-dmg`: it installs the exact
    artifact end users download (windows_app\build\XeFM-<version>-win-<arch>.zip,
    produced by build.ps1 -Zip) rather than copying windows_app\build\XeFM\
    directly. Expanding the real zip is what catches a truncated or incomplete
    archive here, instead of leaving it for the first person to download it.

      (default)   expand the zip into -InstallDir, replacing any existing install
      -Uninstall  remove -InstallDir; needs no zip at all

    Per-user by default (%LOCALAPPDATA%\Programs\XeFM), so no UAC prompt and no
    elevated shell is needed. Pass -InstallDir 'C:\Program Files\XeFM' for a
    machine-wide install, which does require an elevated shell.

    Invoked by `make install-windows-zip` (which builds the zip first if it is
    missing) and `make uninstall-windows-zip`, both passing WINDOWS_INSTALL_DIR
    through as -InstallDir. Install and uninstall share this one script so they
    cannot disagree about where the default install lives.

.NOTES
    The zip holds a single XeFM\ folder at its root (build.ps1 compresses the
    bundle directory itself), so it expands into the PARENT of the destination
    to land exactly at the destination.

    Any existing install is REPLACED rather than expanded over the top of:
    Expand-Archive -Force overwrites files it has replacements for, but leaves
    behind ones a later build stopped shipping, which is how a stale .pyd
    survives an "upgrade" and produces failures no clean install can reproduce.
    The old folder is renamed aside first and deleted only once the new one is
    in place, so a folder still in use is left intact (install_dir.ps1, #1174).
#>
[CmdletBinding()]
param(
    # Defaults (in the body, not here) to windows_app\build\XeFM-<version>-win-<arch>.zip,
    # for -Arch, or else this machine's architecture.
    # $PSScriptRoot is not reliably populated in a param default under
    # 'powershell -File' — the form the Makefile uses — so it is resolved below.
    [string]$Zip,
    [ValidateSet('', 'x64', 'arm64')]
    [string]$Arch,
    # Defaults (in the body) to %LOCALAPPDATA%\Programs\XeFM.
    [string]$InstallDir,
    [switch]$Uninstall                                    # remove the install, no zip needed
)

$ErrorActionPreference = "Stop"

function Info    ($m) { Write-Host "[INFO] $m" }
function Success ($m) { Write-Host "[SUCCESS] $m" -ForegroundColor Green }
function Warn    ($m) { Write-Host "[WARN] $m" -ForegroundColor Yellow }
function Fail    ($m) { Write-Host "[ERROR] $m" -ForegroundColor Red; exit 1 }

$ScriptDir = $PSScriptRoot
if (-not $ScriptDir) { $ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$projectRoot = Split-Path -Parent $ScriptDir
. (Join-Path $ScriptDir 'install_dir.ps1')

# Resolved before anything else so -Uninstall never needs a zip: deleting an
# install must work long after the build directory is gone.
if (-not $InstallDir) { $InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\XeFM' }

if ($Uninstall) {
    # An absent install is reported, not an error: re-running an uninstall should
    # converge on "not installed" rather than fail the second time.
    if (-not (Test-Path $InstallDir)) {
        Info "Not installed: $InstallDir"
        exit 0
    }
    # Aside first, so a folder in use is refused whole instead of emptied.
    Remove-InstallAside (Move-InstallAside $InstallDir)
    Remove-StaleAsides $InstallDir
    Success "Removed $InstallDir"
    exit 0
}

# Resolve the zip from xefm/__init__.py's __version__ — the same single source of
# truth build.ps1 names the zip after — so the default cannot drift from what the
# build just produced.
if (-not $Zip) {
    $init = Join-Path $projectRoot 'xefm\__init__.py'
    $m = Select-String -Path $init -Pattern '^__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if (-not $m) { Fail "Could not read __version__ from $init" }
    $version = $m.Matches[0].Groups[1].Value
    if (-not $Arch) {
        # The OS's architecture, not this PowerShell's: an x64 one under
        # emulation on Windows on Arm reports AMD64.
        $native = $env:PROCESSOR_ARCHITEW6432
        if (-not $native) { $native = $env:PROCESSOR_ARCHITECTURE }
        $Arch = if ($native -eq 'ARM64') { 'arm64' } else { 'x64' }
    }
    $Zip = Join-Path $ScriptDir "build\XeFM-$version-win-$Arch.zip"
}

if (-not (Test-Path $Zip)) {
    Fail "Zip not found: $Zip`nBuild it first with 'make windows-zip ARCH=$Arch'."
}

$parent = Split-Path $InstallDir -Parent

$aside = $null
if (Test-Path $InstallDir) {
    Info "Moving the existing $InstallDir aside"
    $aside = Move-InstallAside $InstallDir
}

New-Item -ItemType Directory -Force -Path $parent | Out-Null

Info "Expanding $(Split-Path $Zip -Leaf) into $parent ..."
try {
    Expand-Archive -Path $Zip -DestinationPath $parent -Force
} catch {
    Restore-InstallAside $InstallDir $aside
    Fail "Could not expand $Zip : $($_.Exception.Message)"
}

# The zip is the deliverable, so verify what came out of it rather than trusting
# that Expand-Archive succeeding means the payload is complete.
$exe = Join-Path $InstallDir 'XeFM.exe'
if (-not (Test-Path $exe)) {
    Restore-InstallAside $InstallDir $aside
    Fail "XeFM.exe not found at $exe after expanding the zip - the archive looks incomplete."
}

Remove-InstallAside $aside
Remove-StaleAsides $InstallDir
Success "Installed to $InstallDir"
Info "Run it:  & '$exe'"
