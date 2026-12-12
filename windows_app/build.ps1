<#
.SYNOPSIS
    Build the self-contained XeFM Windows application bundle.

.DESCRIPTION
    Windows counterpart of macos_app/build.sh. Assembles build\XeFM\ containing a
    compiled C launcher (XeFM.exe), an embedded CPython (from the python.org
    "embeddable" package matching the .venv's version), XeFM's own code, PuiKit,
    and all third-party dependencies. See doc/dev/WINDOWS_APP_BUILD_SYSTEM.md.

    The embedded CPython is the free-threaded build (GIL off), like the macOS
    app's, so the .venv has to be one too: 'make venv' picks it (py -3.XXt).

.PARAMETER Arch
    The architecture the bundle is for: x64 (the default, in build\XeFM) or
    arm64 (in build\arm64\XeFM). The .venv need not match it. When it does not,
    the build cross-compiles: the embeddable, the headers and import library
    (python.org's full package for the target) and the dependency wheels are all
    fetched for the target, at the versions the venv holds. So one machine of
    either architecture builds both.

.PARAMETER Version
    Version string embedded in XeFM.exe (e.g. 1.0.0). Defaults to xefm/__init__.py's __version__.

.PARAMETER PythonEmbedUrl
    Override the embeddable-package download URL (default: python.org, matching
    the venv's exact version, verified against the SHA-256 python.org's
    index-windows.json publishes; an override is not verified).

.PARAMETER ShaderBundle
    The graph background scenes' precompiled shaders (tools/fetch_shader_bundle.py):
    a bundle's path, or 'none' for a development build without one. By default,
    the checkout's own xefm\assets\shaders\bundle.zip when there is one, else
    one compiled here with puikit-shaderc, fetched for the compile and not
    shipped (tools/fetch_shaderc.py). A stale bundle, or one that cannot be
    made, stops the build.

.PARAMETER Zip
    Also produce build\XeFM-<version>-win-x64.zip (arm64: -win-arm64) for
    distribution.

.PARAMETER Clean
    Remove the build directory and exit.

.PARAMETER Install
    Install the already-built bundle to -InstallDir (default C:\Program Files\XeFM),
    self-elevating via UAC. Does not build; run the default build first.

.PARAMETER InstallDir
    Target directory for -Install (default C:\Program Files\XeFM).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows_app\build.ps1
    powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Version 1.0.0 -Zip
    powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Arch arm64 -Zip
    powershell -ExecutionPolicy Bypass -File windows_app\build.ps1 -Install
#>
[CmdletBinding()]
param(
    [ValidateSet('x64', 'arm64')]
    [string]$Arch = 'x64',
    [string]$Version,
    [string]$PythonEmbedUrl,
    [string]$ShaderBundle = '',
    [switch]$Zip,
    [switch]$Clean,
    [switch]$Install,
    [string]$InstallDir = 'C:\Program Files\XeFM'
)

$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
$ScriptDir   = $PSScriptRoot
$ProjectRoot = Split-Path -Parent $ScriptDir
$SrcDir      = Join-Path $ScriptDir 'src'
$ResDir      = Join-Path $ScriptDir 'resources'
$BuildDir    = Join-Path $ScriptDir 'build'
# Named XeFM under either, because that is the folder a zip unpacks to.
$ArchDir     = if ($Arch -eq 'x64') { $BuildDir } else { Join-Path $BuildDir $Arch }
$AppRoot     = Join-Path $ArchDir 'XeFM'      # the distributable folder
$ObjDir      = Join-Path $ArchDir 'obj'      # launcher intermediates
$CacheDir    = Join-Path $ScriptDir '.cache'  # downloaded embeddable zips

$AppName = 'XeFM'

function Info    ($m) { Write-Host "[INFO] $m" }
function Success ($m) { Write-Host "[SUCCESS] $m" -ForegroundColor Green }
function Warn    ($m) { Write-Host "[WARNING] $m" -ForegroundColor Yellow }
function Fail    ($m) { Write-Host "[ERROR] $m" -ForegroundColor Red; exit 1 }
. (Join-Path $ScriptDir 'install_dir.ps1')

if ($Clean) {
    if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir; Info "Removed $BuildDir" }
    else { Info "Nothing to clean." }
    return
}

# ---------------------------------------------------------------------------
# Install action: copy the built bundle to $InstallDir (default Program Files).
# Writing under Program Files needs elevation, so re-launch elevated via UAC if
# we are not already an administrator; the (unelevated) parent then verifies the
# result so the outcome is reported in the visible shell.
# ---------------------------------------------------------------------------
function Invoke-Install {
    if (-not (Test-Path (Join-Path $AppRoot 'XeFM.exe'))) {
        Fail "No built bundle at $AppRoot. Run 'make windows-app ARCH=$Arch' first."
    }

    $isAdmin = ([Security.Principal.WindowsPrincipal] `
                [Security.Principal.WindowsIdentity]::GetCurrent()
               ).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)

    if (-not $isAdmin) {
        Info "Administrator rights are required to write to '$InstallDir'."
        Info 'Requesting elevation (accept the UAC prompt)...'
        $psExe = (Get-Process -Id $PID).Path
        $argLine = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Arch $Arch -Install -InstallDir `"$InstallDir`""
        try {
            Start-Process -FilePath $psExe -Verb RunAs -Wait -ArgumentList $argLine
        } catch {
            Fail "Elevation was declined or failed: $($_.Exception.Message)"
        }
        # Verify from the (unelevated) parent so success/failure is visible here.
        if (Test-Path (Join-Path $InstallDir 'XeFM.exe')) {
            Success "Installed to $InstallDir"
        } else {
            Fail "Install did not complete (the elevated step failed or was cancelled)."
        }
        return
    }

    # --- Elevated: do the copy -------------------------------------------------
    Info "Installing XeFM to $InstallDir ..."
    # Aside first, so a folder in use is refused whole instead of emptied (#1174).
    $aside = $null
    if (Test-Path $InstallDir) {
        Info "Moving the existing $InstallDir aside"
        $aside = Move-InstallAside $InstallDir
    }
    New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
    robocopy $AppRoot $InstallDir /E /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) {
        $code = $LASTEXITCODE
        Restore-InstallAside $InstallDir $aside
        Fail "robocopy failed copying the bundle (code $code)"
    }
    $global:LASTEXITCODE = 0
    Remove-InstallAside $aside
    Remove-StaleAsides $InstallDir

    # Start Menu shortcut (all users) for discoverability; non-fatal if it fails.
    try {
        $startMenu = [Environment]::GetFolderPath('CommonPrograms')
        $lnkPath = Join-Path $startMenu 'XeFM.lnk'
        $exePath = Join-Path $InstallDir 'XeFM.exe'
        $shell = New-Object -ComObject WScript.Shell
        $sc = $shell.CreateShortcut($lnkPath)
        $sc.TargetPath = $exePath
        # Not the install folder: XeFM and every app it opens would inherit it
        # as their current directory and keep it in use (#1174). The shell
        # expands the variable at launch, for whichever user starts it.
        $sc.WorkingDirectory = '%USERPROFILE%'
        $sc.IconLocation = "$exePath,0"
        $sc.Description = 'XeFM - a dual-pane file manager for desktop and terminal'
        $sc.Save()
        Info "Created Start Menu shortcut: $lnkPath"
    } catch {
        Warn "Could not create Start Menu shortcut: $($_.Exception.Message)"
    }

    Success "Installed to $InstallDir"
    Info "Launch it from the Start Menu (XeFM) or run: `"$($exePath)`""
}

if ($Install) {
    Invoke-Install
    return
}

# ---------------------------------------------------------------------------
# Step 1: Locate the build virtual environment and derive Python facts
# ---------------------------------------------------------------------------
Info 'Step 1: Inspecting the build virtual environment...'

$VenvPy = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    Fail ".venv not found at $VenvPy. Run 'make venv' first."
}

# One round-trip that prints the facts we need, tab-separated.
$probe = & $VenvPy -c @"
import sys, sysconfig, platform
print('\t'.join([
    platform.python_version(),                                   # 3.15.2
    '%d.%d' % sys.version_info[:2],                              # 3.15
    '%d%d' % sys.version_info[:2],                               # 315
    sys.base_prefix,                                             # full-CPython root
    sysconfig.get_paths()['purelib'],                           # venv site-packages
    sysconfig.get_platform(),                                    # win-amd64 / win-arm64
    str(int(bool(sysconfig.get_config_var('Py_GIL_DISABLED')))), # 1 = free-threaded
]))
"@
if ($LASTEXITCODE -ne 0) { Fail 'Failed to probe the venv interpreter.' }
$parts        = $probe.Trim() -split "`t"
$PyFull       = $parts[0]
$PyXY         = $parts[1]
$PyNoDot      = $parts[2]
$BasePrefix   = $parts[3]
$SitePkgs     = $parts[4]
$VenvPlatform = $parts[5]
$FreeThreaded = $parts[6] -eq '1'

# The app ships the free-threaded interpreter, so the .venv must be one: its
# version picks the embeddable, and its compileall and its wheels' ABI (cp3XXt)
# are what go into the bundle. A regular venv would build a bundle whose
# extension modules the embedded interpreter refuses to load.
if (-not $FreeThreaded) {
    Fail @"
The .venv is a regular (GIL) Python $PyFull; the Windows app ships the free-threaded build.
Install it and recreate the venv:
  py install $($PyXY)t
  make clean-venv
  make venv
"@
}
# The free-threaded runtime's own names: python315t.dll / python315t.lib. Its
# stdlib zip keeps the plain python315.zip name.
$PyDllName = "python$($PyNoDot)t"

# platform.machine() will not do here: it says ARM64 in an x64 Python running
# under emulation, which is how a build machine on Windows on Arm often is.
$Cross = $VenvPlatform -ne @{ x64 = 'win-amd64'; arm64 = 'win-arm64' }[$Arch]

Info "Python:        $PyFull free-threaded (ABI cp$($PyNoDot)t), $VenvPlatform"
Info "Target:        $Arch$(if ($Cross) { ' (cross-compiling)' })"
Info "base_prefix:   $BasePrefix"
Info "site-packages: $SitePkgs"

New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null

# python.org's index of its Windows packages - what Python's install manager
# reads - names each package's URL and SHA-256, so a download is verified, and
# the URL is looked up rather than spelled: the embeddable's file name changed
# between 3.14 (-embed-) and 3.15 (-embeddable-). The index is paged by "next".
function Find-PythonPackage([string]$Id, [string]$PyVersion) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $url = 'https://www.python.org/ftp/python/index-windows.json'
    while ($url) {
        try {
            $page = Invoke-RestMethod -Uri $url -UseBasicParsing
        } catch {
            Fail "Could not read $url to find $Id $PyVersion.`n$($_.Exception.Message)"
        }
        $hit = $page.versions | Where-Object { $_.id -eq $Id -and $_.'sort-version' -eq $PyVersion } |
               Select-Object -First 1
        if ($hit) { return $hit }
        $url = if ($page.next) { [Uri]::new([Uri]$url, $page.next).AbsoluteUri } else { $null }
    }
    Fail "python.org lists no $Id at $PyVersion (index-windows.json)."
}

# Download a python.org package into the cache once, checking its SHA-256 on
# every use: a cached zip is no more trusted than a fresh one.
function Get-PythonPackage([string]$Id) {
    $pkg = Find-PythonPackage $Id $PyFull
    $name = Split-Path -Leaf ([Uri]$pkg.url).AbsolutePath
    $file = Join-Path $CacheDir $name
    if (Test-Path $file) {
        if ((Get-FileHash -Algorithm SHA256 $file).Hash.ToLower() -eq $pkg.hash.sha256) {
            Info "Using cached $name"
            return $file
        }
        Warn "Cached $name has the wrong hash; re-downloading."
        Remove-Item -Force $file
    }
    Info "Downloading $($pkg.url)"
    try {
        Invoke-WebRequest -Uri $pkg.url -OutFile $file -UseBasicParsing
    } catch {
        Fail "Failed to download $($pkg.url)`n$($_.Exception.Message)"
    }
    $have = (Get-FileHash -Algorithm SHA256 $file).Hash.ToLower()
    if ($have -ne $pkg.hash.sha256) {
        Remove-Item -Force $file
        Fail "SHA-256 mismatch for $name`n  expected $($pkg.hash.sha256)`n  got      $have"
    }
    return $file
}

# python.org's package ids name the architecture its own way.
$PyOrgArch = @{ x64 = '64'; arm64 = 'arm64' }[$Arch]

$PyInclude = Join-Path $BasePrefix 'include'
$PyLibs    = Join-Path $BasePrefix 'libs'
if ($Cross) {
    # The venv's own headers and import library are for its architecture, and
    # the embeddable has neither, so they come from python.org's full package for
    # the target - the one Python's install manager installs - at the venv's
    # exact version.
    $CoreZip = Get-PythonPackage "pythoncore-$($PyXY)t-$PyOrgArch"
    $CoreDir = Join-Path $CacheDir ([IO.Path]::GetFileNameWithoutExtension($CoreZip))
    if (-not (Test-Path (Join-Path $CoreDir "libs\$PyDllName.lib"))) {
        if (Test-Path $CoreDir) { Remove-Item -Recurse -Force $CoreDir }
        Info "Extracting the headers and import library from $(Split-Path -Leaf $CoreZip)"
        Expand-Archive -Path $CoreZip -DestinationPath $CoreDir -Force
    }
    $PyInclude = Join-Path $CoreDir 'include'
    $PyLibs    = Join-Path $CoreDir 'libs'
}

if (-not (Test-Path (Join-Path $PyInclude 'Python.h'))) {
    Fail "Python.h not found under $PyInclude. The .venv must be backed by a full CPython install (headers + libs), which 'make venv' provides."
}
if (-not (Test-Path (Join-Path $PyLibs "$PyDllName.lib"))) {
    Fail "$PyDllName.lib not found under $PyLibs."
}

# Resolve the version string to embed.
if (-not $Version) {
    $xefmInit = Join-Path $ProjectRoot 'xefm/__init__.py'
    $m = Select-String -Path $xefmInit -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { $Version = $m.Matches[0].Groups[1].Value } else { $Version = '0.0.0' }
}
Info "Bundle version: $Version"

# ---------------------------------------------------------------------------
# Step 2: Locate the C toolchain (cl.exe + rc.exe), importing VS env if needed
# ---------------------------------------------------------------------------
Info 'Step 2: Locating the MSVC toolchain...'

# vswhere.exe always installs under the 32-bit Program Files, whatever the host
# architecture. Read that root from the environment when it is there and
# construct it when it is not: a process launched from a shell whose MSYS
# runtime differs from the one its parent was built against inherits only a
# handful of variables, and ProgramFiles(x86) is not among them (Git Bash ->
# C:\msys64 make, on this project's Windows box). An empty root made the path
# below a bare "\Microsoft Visual Studio\...", so an installed toolchain looked
# absent and the error told you to install Build Tools you already had.
function Get-ProgramFilesX86 {
    if (${env:ProgramFiles(x86)}) { return ${env:ProgramFiles(x86)} }
    $drive = if ($env:SystemDrive) { $env:SystemDrive } else { 'C:' }
    return (Join-Path $drive 'Program Files (x86)')
}

$VsTarget    = @{ x64 = 'amd64'; arm64 = 'arm64' }[$Arch]
$VsComponent = @{ x64 = 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64'
                  arm64 = 'Microsoft.VisualStudio.Component.VC.Tools.ARM64' }[$Arch]

function Import-VsDevEnv {
    $vswhere = Join-Path (Get-ProgramFilesX86) 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path $vswhere)) { return $false }
    $vsPath = & $vswhere -latest -products * `
        -requires $VsComponent `
        -property installationPath
    if (-not $vsPath) { return $false }
    $devCmd = Join-Path $vsPath 'Common7\Tools\VsDevCmd.bat'
    if (-not (Test-Path $devCmd)) { return $false }
    # The compiler that runs here. Windows on Arm can run an x64-hosted one too,
    # and may only have that, so the x64 tools are the fallback. Asked of the
    # OS rather than of PROCESSOR_ARCHITECTURE alone, which an x64 PowerShell
    # under emulation reports as AMD64.
    $hostArch = 'amd64'
    $native = $env:PROCESSOR_ARCHITEW6432
    if (-not $native) { $native = $env:PROCESSOR_ARCHITECTURE }
    if ($native -eq 'ARM64' -and
            (Test-Path "$vsPath\VC\Tools\MSVC\*\bin\HostARM64\$($Arch)\cl.exe")) {
        $hostArch = 'arm64'
    }
    Info "Importing environment from $devCmd (host $hostArch, target $VsTarget)"
    cmd /c "`"$devCmd`" -arch=$VsTarget -host_arch=$hostArch && set" | ForEach-Object {
        if ($_ -match '^([^=]+)=(.*)$') {
            [System.Environment]::SetEnvironmentVariable($matches[1], $matches[2])
        }
    }
    return $true
}

# A cl.exe already on PATH is used only if it builds for this target. A developer
# prompt says what it targets; one that does not say is taken to be x64.
$ClTarget = if ($env:VSCMD_ARG_TGT_ARCH) { $env:VSCMD_ARG_TGT_ARCH } else { 'x64' }
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue) -or $ClTarget -ne $Arch) {
    if (-not (Import-VsDevEnv)) {
        Fail @"
MSVC toolchain (cl.exe) for $Arch not found.

Install the 'Build Tools for Visual Studio' with the 'Desktop development with
C++' workload (includes cl.exe, rc.exe, and the Windows SDK), plus, for arm64,
the 'MSVC ARM64/ARM64EC build tools' component (make windows-toolchain adds both):
  https://visualstudio.microsoft.com/downloads/  (scroll to 'Tools for Visual Studio')

This is the Windows analog of the macOS build's Xcode Command Line Tools.
Once installed, re-run this script from a normal PowerShell prompt (it will
auto-import the VS environment) or from a 'x64 Native Tools Command Prompt'.
"@
    }
}
if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) { Fail 'cl.exe still not on PATH after importing the VS environment.' }
if (-not (Get-Command rc.exe -ErrorAction SilentlyContinue)) { Fail 'rc.exe (Windows SDK) not found. Install the Windows 10/11 SDK component.' }
Info "cl.exe: $((Get-Command cl.exe).Source)"
Info "rc.exe: $((Get-Command rc.exe).Source)"

# ---------------------------------------------------------------------------
# Step 3: Fetch + extract the embeddable CPython (version-locked to the venv)
# ---------------------------------------------------------------------------
Info 'Step 3: Preparing the embedded CPython runtime...'

if (Test-Path $AppRoot) { Remove-Item -Recurse -Force $AppRoot }
New-Item -ItemType Directory -Force -Path $AppRoot | Out-Null

if ($PythonEmbedUrl) {
    $EmbedZipName = Split-Path -Leaf ([Uri]$PythonEmbedUrl).AbsolutePath
    $CachedZip = Join-Path $CacheDir $EmbedZipName
    if (-not (Test-Path $CachedZip)) {
        Info "Downloading $PythonEmbedUrl"
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        try {
            Invoke-WebRequest -Uri $PythonEmbedUrl -OutFile $CachedZip -UseBasicParsing
        } catch {
            Fail "Failed to download $PythonEmbedUrl`n$($_.Exception.Message)"
        }
    }
    Warn "Using $EmbedZipName from -PythonEmbedUrl, unverified."
} else {
    $CachedZip = Get-PythonPackage "pythonembed-$($PyXY)t-$PyOrgArch"
}

# The whole embedded CPython goes under runtime\ (keeps the bundle root tidy).
# XeFM.exe delay-loads python3XXt.dll from here after adding runtime\ to the DLL
# search path - see launcher.c - so nothing from the runtime needs to sit at the
# root next to the exe.
$RuntimeDir = Join-Path $AppRoot 'runtime'
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
Info "Extracting embedded CPython into $RuntimeDir"
Expand-Archive -Path $CachedZip -DestinationPath $RuntimeDir -Force

# The embeddable ships a python3XX._pth that would force an isolated sys.path if
# someone ran the bundled python.exe directly. Our launcher configures paths
# explicitly via PyConfig; remove it so the two mechanisms can't disagree.
Get-ChildItem -Path $RuntimeDir -Filter '*._pth' -File | Remove-Item -Force -ErrorAction SilentlyContinue

# python.org's arm64 embeddable carries an x64 vcruntime140_1.dll (that DLL has
# no arm64 build; nothing arm64 imports it). A binary for another CPU can never
# load in this bundle, so drop any the package ships rather than distribute it.
$PeMachine = @{ x64 = 0x8664; arm64 = 0xAA64 }[$Arch]
Get-ChildItem -Path $RuntimeDir -Recurse -File -Include '*.dll', '*.pyd', '*.exe' | ForEach-Object {
    $bytes = [IO.File]::ReadAllBytes($_.FullName)
    if ($bytes.Length -lt 0x40) { return }
    $peOff = [BitConverter]::ToInt32($bytes, 0x3C)
    if ($peOff -lt 0 -or $peOff + 6 -gt $bytes.Length) { return }
    $machine = [BitConverter]::ToUInt16($bytes, $peOff + 4)
    if ($machine -ne $PeMachine) {
        Info ("Dropping {0} from the runtime: built for machine 0x{1:X4}, not {2}" -f $_.Name, $machine, $Arch)
        Remove-Item -Force $_.FullName
    }
}

if (-not (Test-Path (Join-Path $RuntimeDir "$PyDllName.dll"))) {
    Fail "$PyDllName.dll missing after extraction - the embeddable package may not be Python $PyFull's free-threaded one."
}

# ---------------------------------------------------------------------------
# Step 4: Assemble XeFM's own code under app\
# ---------------------------------------------------------------------------
Info 'Step 4: Copying XeFM source, PuiKit, and LICENSE...'

$AppDir = Join-Path $AppRoot 'app'
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null

function Copy-Tree ($src, $dst) {
    # robocopy exit codes 0-7 indicate success; >=8 is a real failure.
    robocopy $src $dst /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "robocopy failed copying $src -> $dst (code $LASTEXITCODE)" }
    $global:LASTEXITCODE = 0
}

Copy-Tree (Join-Path $ProjectRoot 'xefm') (Join-Path $AppDir 'xefm')

# Resolve PuiKit's real source dir from the venv (installed editable), like
# macos_app/build.sh does, so PUIKIT_DIR overrides are honoured.
$PuikitSrc = & $VenvPy -c "import puikit, os; print(os.path.dirname(os.path.abspath(puikit.__file__)))"
if ($LASTEXITCODE -ne 0 -or -not $PuikitSrc -or -not (Test-Path $PuikitSrc)) {
    Fail "PuiKit not importable from the venv (resolved: '$PuikitSrc'). Install it: make install-puikit"
}
# The version of the source actually being copied. PuiKit is normally installed
# editable, and an editable install's .dist-info records the version that was
# current when `pip install -e` ran - it is never rewritten as __version__ moves
# on, so package metadata is not a trustworthy source here. __version__ in the
# copied source is.
$PuikitVersion = & $VenvPy -c "import puikit; print(puikit.__version__)"
if ($LASTEXITCODE -ne 0 -or -not $PuikitVersion) {
    Fail "Could not read puikit.__version__ from the venv. The bundle's third-party notices must name the version they ship."
}
Info "PuiKit source: $PuikitSrc (version $PuikitVersion)"
Copy-Tree $PuikitSrc (Join-Path $AppDir 'puikit')

# XeFM's own LICENSE goes at the bundle root, alongside THIRD_PARTY_NOTICES.txt.
if (Test-Path (Join-Path $ProjectRoot 'LICENSE')) {
    Copy-Item (Join-Path $ProjectRoot 'LICENSE') (Join-Path $AppRoot 'LICENSE') -Force
}

# ---------------------------------------------------------------------------
# Step 4b: Fetch the libarchive DLL and place it inside the copied xefm package
# ---------------------------------------------------------------------------
# XeFM reads .7z, .rar, .iso, .cab, .cpio and .rpm through libarchive, reached
# by the pure-ctypes libarchive-c binding that Step 5 collects. That binding
# carries no binary: on macOS and Linux it finds the system library, and on
# Windows there is none to find, so the bundle has to carry one.
#
# It comes from crftwr/xefm-bin-deps rather than from this repository so that a
# CVE in zlib, bzip2, liblzma or libzstd - all statically linked into that DLL -
# is answered by re-releasing there, without an XeFM release.
#
# Pinned by tag AND checksum, not "latest": a Store submission has to be
# reproducible, and the whole point of a pin is that it does not move when
# nobody is looking.
Info 'Step 4b: Fetching the bundled libarchive...'

# One pin per architecture, each from the release that holds it.
$LibarchivePins = @{
    x64   = @{ Tag = 'libarchive-3.8.9-3'; Sha256 = 'f32bfafc74dff57573abd5b87292f2b08d011e9f8878cb7fe405fb906a13ea9a' }
    arm64 = @{ Tag = 'libarchive-3.8.9-3'; Sha256 = '647dac9070a301dbbde54434ded4cf08f3a84985df87305f5d57d965908f2d86' }
}
$LibarchiveTag     = $LibarchivePins[$Arch].Tag
$LibarchivePkgName = "libarchive-3.8.9-windows-$Arch"
$LibarchiveSha256  = $LibarchivePins[$Arch].Sha256
$LibarchiveUrl     = "https://github.com/crftwr/xefm-bin-deps/releases/download/$LibarchiveTag/$LibarchivePkgName.zip"

$LibarchiveZip = Join-Path $CacheDir "$LibarchivePkgName.zip"
if (Test-Path $LibarchiveZip) {
    $have = (Get-FileHash -Algorithm SHA256 $LibarchiveZip).Hash.ToLower()
    if ($have -ne $LibarchiveSha256) {
        Warn "Cached $LibarchivePkgName.zip has the wrong hash; re-downloading."
        Remove-Item -Force $LibarchiveZip
    }
}
if (-not (Test-Path $LibarchiveZip)) {
    Info "Downloading $LibarchiveUrl"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    try {
        Invoke-WebRequest -Uri $LibarchiveUrl -OutFile $LibarchiveZip -UseBasicParsing
    } catch {
        Fail "Failed to download $LibarchiveUrl`n$($_.Exception.Message)"
    }
}
$have = (Get-FileHash -Algorithm SHA256 $LibarchiveZip).Hash.ToLower()
if ($have -ne $LibarchiveSha256) {
    Remove-Item -Force $LibarchiveZip
    Fail "SHA-256 mismatch for $LibarchivePkgName.zip`n  expected $LibarchiveSha256`n  got      $have"
}

$LibarchiveDir = Join-Path $CacheDir $LibarchivePkgName
if (Test-Path $LibarchiveDir) { Remove-Item -Recurse -Force $LibarchiveDir }
Expand-Archive -Path $LibarchiveZip -DestinationPath $CacheDir -Force

$LibarchiveDll = Join-Path $LibarchiveDir 'bin\archive.dll'
if (-not (Test-Path $LibarchiveDll)) { Fail "archive.dll missing from $LibarchivePkgName.zip" }

# Into the package rather than beside the exe: xefm/archive_libarchive.py finds
# it relative to its own __file__, so it needs no knowledge of the bundle layout
# around it and the same lookup works if the DLL is ever shipped in a wheel.
$LibarchiveDest = Join-Path $AppDir 'xefm\_bin'
# Emptied first: Step 4 robocopies the whole xefm\ tree, so a library a developer
# dropped into their working copy to test this path has already arrived here.
# Overwriting archive.dll would not remove one saved under another of the names
# bundled_library_path() accepts.
if (Test-Path $LibarchiveDest) { Remove-Item -Recurse -Force $LibarchiveDest }
New-Item -ItemType Directory -Force -Path $LibarchiveDest | Out-Null
Copy-Item -Force $LibarchiveDll (Join-Path $LibarchiveDest 'archive.dll')

# Prove the DLL is the one intended before it ships. This check exists because
# the failure it catches is silent: XeFM's capability probe answers a missing
# codec by not offering the format, so a truncated download or a library built
# without liblzma yields a working XeFM with .7z quietly absent.
$LibarchiveCheck = @'
import ctypes, sys
lib = ctypes.CDLL(sys.argv[1])
lib.archive_version_details.restype = ctypes.c_char_p
details = lib.archive_version_details().decode()
print(details)
missing = [c for c in ('zlib', 'liblzma', 'bz2lib', 'libzstd') if c + '/' not in details]
if missing:
    sys.exit('missing codecs: ' + ', '.join(missing))
'@
$LibarchiveCheckFile = Join-Path $CacheDir 'check_libarchive.py'
Set-Content -Path $LibarchiveCheckFile -Value $LibarchiveCheck -Encoding utf8
if (-not $Cross) {
    $details = & $VenvPy $LibarchiveCheckFile (Join-Path $LibarchiveDest 'archive.dll')
    if ($LASTEXITCODE -ne 0) {
        Fail "The bundled libarchive is not usable: $details"
    }
    Info "Bundled libarchive: $details"
} else {
    # A DLL of another architecture cannot load into the venv's interpreter. The
    # string archive_version_details() returns is assembled from literals - " zlib/"
    # and the rest - so finding each in the binary settles the same question.
    $text = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes((Join-Path $LibarchiveDest 'archive.dll')))
    $missing = @('zlib', 'liblzma', 'bz2lib', 'libzstd') | Where-Object { $text -notmatch [regex]::Escape(" $_/") }
    if ($missing) { Fail "The bundled libarchive is missing codecs: $($missing -join ', ')" }
    Info "Bundled libarchive ($Arch, cross-built here): zlib, liblzma, bz2lib and libzstd present"
}

# Everything statically linked into that DLL has to appear in the bundle's
# notices, and none of it has a .dist-info for Step 5b's scanner to find - the
# license text travels inside the release asset instead. Named explicitly rather
# than by globbing licenses\, because which file is the right one is a judgement:
# zstd is dual-licensed and ships the GPLv2 that covers its command-line tools
# next to the BSD that covers the library, and only the library is here.
$LibarchiveNotices = @(
    @{ Name = 'libarchive 3.8.9 (New BSD License)';  File = 'libarchive-COPYING.txt' }
    @{ Name = 'zlib 1.3.2 (zlib License)';           File = 'zlib-LICENSE.txt' }
    @{ Name = 'bzip2 1.0.8 (BSD-style License)';     File = 'bzip2-LICENSE.txt' }
    @{ Name = 'liblzma (xz) 5.8.3 (0BSD License)';   File = 'xz-COPYING.0BSD.txt' }
    @{ Name = 'Zstandard 1.5.7 (BSD 3-Clause License)'; File = 'zstd-LICENSE.txt' }
)
$LibarchiveNoticeExtras = @()
foreach ($n in $LibarchiveNotices) {
    $p = Join-Path $LibarchiveDir "licenses\$($n.File)"
    if (-not (Test-Path $p)) {
        Fail "License $($n.File) missing from $LibarchivePkgName.zip; the bundle cannot ship $($n.Name) without it."
    }
    $LibarchiveNoticeExtras += @('--extra', "$($n.Name)=$p")
}

# ---------------------------------------------------------------------------
# Step 4c: Fetch libghostty-vt and place it inside the copied puikit package
# ---------------------------------------------------------------------------
# XeFM's terminal (discussion #900) is PuiKit's TerminalView on libghostty-vt.
# puikit._ghostty looks for the library at puikit\_bin\ beside itself and
# searches nothing per-user, so without this the app has no terminal of its
# own and falls back to the TERMINAL application. tools/fetch_libghostty.py
# takes ghostty-vt.dll from Ghostty's official release, pinned by version and
# SHA-256 per architecture, and loads it to check when the host can (a cross
# build cannot load the other architecture's DLL). The DLL imports only system
# DLLs and the UCRT. Whatever a development checkout had in _bin\ is replaced.
Info 'Step 4c: Fetching the bundled libghostty-vt...'
$GhosttyDest = Join-Path $AppDir 'puikit\_bin'
if (Test-Path $GhosttyDest) { Remove-Item -Recurse -Force $GhosttyDest }
& $VenvPy (Join-Path $ProjectRoot 'tools\fetch_libghostty.py') --target "windows-$Arch" `
    --dest $GhosttyDest --cache (Join-Path $CacheDir 'libghostty')
if ($LASTEXITCODE -ne 0) { Fail "Could not bundle libghostty-vt (see above); the app would have no terminal." }
if (-not (Test-Path (Join-Path $GhosttyDest 'ghostty-vt.dll'))) { Fail "ghostty-vt.dll missing from $GhosttyDest" }

# Its license and those of the libraries compiled into it. The release zip
# names only Ghostty's own, so the texts are kept in tools\licenses\libghostty\.
$GhosttyNoticeExtras = @()
foreach ($line in (& $VenvPy (Join-Path $ProjectRoot 'tools\fetch_libghostty.py') --print-notices)) {
    if ($line) { $GhosttyNoticeExtras += @('--extra', $line) }
}
if ($LASTEXITCODE -ne 0 -or $GhosttyNoticeExtras.Count -eq 0) { Fail "Could not list libghostty-vt's license notices." }

# ---------------------------------------------------------------------------
# Step 4c2: puikit-resvg, PuiKit's SVG decoder, beside libghostty-vt
# ---------------------------------------------------------------------------
# Direct2D's own SVG support draws no <text>, so PuiKit decodes SVG with resvg;
# without it an SVG is shown as its alt text. tools/fetch_resvg.py takes the DLL
# from puikit-bin-deps' release, pinned by tag and SHA-256 (it imports only
# Windows' own DLLs), and joins its crates' license texts for the notices.
Info 'Step 4c2: Fetching the bundled puikit-resvg...'
$ResvgCache = Join-Path $CacheDir 'resvg'
& $VenvPy (Join-Path $ProjectRoot 'tools\fetch_resvg.py') --target "windows-$Arch" `
    --dest $GhosttyDest --cache $ResvgCache
if ($LASTEXITCODE -ne 0) { Fail "Could not bundle puikit-resvg (see above); SVG images would not be decoded." }
if (-not (Test-Path (Join-Path $GhosttyDest 'puikit-resvg.dll'))) { Fail "puikit-resvg.dll missing from $GhosttyDest" }
$ResvgNotice = (& $VenvPy (Join-Path $ProjectRoot 'tools\fetch_resvg.py') --target "windows-$Arch" `
    --cache $ResvgCache --print-notices)
if ($LASTEXITCODE -ne 0 -or -not $ResvgNotice) { Fail "Could not list puikit-resvg's license notices." }

# ---------------------------------------------------------------------------
# Step 4d: The graph background scenes' precompiled shaders
# ---------------------------------------------------------------------------
# Earth (and the scenes after it) are PuiKit render graphs, compiled from GLSL
# by glslang and spirv-cross - which a Windows machine does not have. So the
# package carries them precompiled as Direct3D's HLSL, never committed.
# tools/fetch_shader_bundle.py takes the one -ShaderBundle names, the
# checkout's own, or compiles one here with puikit-shaderc (the two tools as
# one DLL, fetched into .cache\shaders\shaderc\ and put on PATH for the
# compile alone), and checks it holds every stage of the tree copied above
# before writing it. Whatever a development checkout had in assets\shaders\
# is replaced.
Info 'Step 4d: Bundling the precompiled shaders...'
$ShaderDest = Join-Path $AppDir 'xefm\assets\shaders'
if (Test-Path $ShaderDest) { Remove-Item -Recurse -Force $ShaderDest }
# Windows PowerShell drops an empty argument to a native program: -ShaderBundle
# goes only when given.
$ShaderArgs = @('--app', $AppDir,
    '--dest', (Join-Path $ShaderDest 'bundle.zip'), '--cache', (Join-Path $CacheDir 'shaders'),
    '--checkout', (Join-Path $ProjectRoot 'xefm\assets\shaders\bundle.zip'))
if ($ShaderBundle) { $ShaderArgs += @('--bundle', $ShaderBundle) }
& $VenvPy (Join-Path $ProjectRoot 'tools\fetch_shader_bundle.py') @ShaderArgs
if ($LASTEXITCODE -ne 0) { Fail "Could not bundle the precompiled shaders (see above); Earth would not draw." }

# ---------------------------------------------------------------------------
# Step 5: Collect third-party dependencies into Lib\site-packages
# ---------------------------------------------------------------------------
# Uses the shared, platform-agnostic collector in tools/ (it makes no OS
# assumptions; its PyObjC check self-skips off darwin). It resolves
# the runtime closure of requirements.txt via installed metadata - honouring
# environment markers, so windows-curses is picked up and pyobjc is not.
# --include-deps-of puikit pulls in PuiKit's own runtime deps (numpy, which the
# win32 Direct2D backend imports) without copying PuiKit itself (its source is
# copied into app\puikit above). Each dist is copied with its .dist-info, whose
# license text the notices generator reads in Step 5b. Cross-compiling, the venv
# still decides what goes in and at which versions, but its files are for the
# wrong architecture, so the collector installs wheels for the target instead.
Info 'Step 5: Collecting third-party dependencies...'

$SitePkgsDest = Join-Path $AppRoot 'Lib\site-packages'
$SharedCollector = Join-Path $ProjectRoot 'tools\collect_dependencies.py'
$Requirements = Join-Path $ProjectRoot 'requirements.txt'
$CollectorArgs = @('--requirements', $Requirements, '--dest', $SitePkgsDest, '--include-deps-of', 'puikit')
if ($Cross) {
    $CollectorArgs += @('--target-platform', @{ x64 = 'win_amd64'; arm64 = 'win_arm64' }[$Arch])
}
& $VenvPy $SharedCollector @CollectorArgs
if ($LASTEXITCODE -ne 0) { Fail 'Dependency collection failed.' }

# ---------------------------------------------------------------------------
# Step 5b: Generate aggregated THIRD_PARTY_NOTICES.txt
# ---------------------------------------------------------------------------
# Reproduces the license text of every bundled Python distribution (scanned from
# their .dist-info under Lib\site-packages) plus the non-distribution components:
# the embedded CPython, the copied-in PuiKit source, and the bundled Noto fonts.
# The generator (shared with macos_app/build.sh) fails the build if any bundled
# distribution has no discoverable license, so an incomplete notice can't ship.
Info 'Step 5b: Generating third-party license notices...'

$NoticesScript = Join-Path $ProjectRoot 'tools\generate_third_party_notices.py'
if (-not (Test-Path $NoticesScript)) { Fail "Notices generator not found at $NoticesScript" }
$NoticesOut = Join-Path $AppRoot 'THIRD_PARTY_NOTICES.txt'
$NoticesExtras = @()

# Embedded interpreter's PSF license (ships as the embeddable's LICENSE.txt,
# now under runtime\ after the Step 3 consolidation).
$PyLicense = Join-Path $RuntimeDir 'LICENSE.txt'
if (Test-Path $PyLicense) {
    $NoticesExtras += @('--extra', "Python $PyXY interpreter and standard library (Python Software Foundation License Agreement)=$PyLicense")
} else {
    Warn "Embedded Python LICENSE.txt not found at $PyLicense; interpreter will be omitted from notices."
}

# PuiKit's LICENSE location depends on how PuiKit is installed:
#   * editable checkout (PUIKIT_DIR / ..\puikit): LICENSE sits at the checkout
#     root, one level above the package dir.
#   * published wheel: LICENSE ships inside puikit-*.dist-info (…\licenses\LICENSE).
# In the wheel case the package dir's parent IS the venv site-packages, which
# holds that .dist-info; in the editable case the checkout-root LICENSE is found
# first. So a single parent path resolves both layouts.
$PuikitParent = Split-Path -Parent $PuikitSrc
$PuikitLicense = $null
$rootLicense = Join-Path $PuikitParent 'LICENSE'
if (Test-Path $rootLicense) {
    $PuikitLicense = $rootLicense
} else {
    $distInfo = Get-ChildItem -Path $PuikitParent -Directory -Filter 'puikit-*.dist-info' -ErrorAction SilentlyContinue |
                Select-Object -First 1
    if ($distInfo) {
        $PuikitLicense = Get-ChildItem -Path $distInfo.FullName -Recurse -File -ErrorAction SilentlyContinue |
                         Where-Object { $_.Name -match '^LICEN[SC]E' } |
                         Select-Object -First 1 -ExpandProperty FullName
    }
}
if ($PuikitLicense -and (Test-Path $PuikitLicense)) {
    $NoticesExtras += @('--extra', "PuiKit $PuikitVersion (MIT License)=$PuikitLicense")
} else {
    Fail "PuiKit LICENSE not found (looked for '$rootLicense' and puikit-*.dist-info under '$PuikitParent'). Install it: make install-puikit"
}

# Bundled fonts (SIL OFL 1.1) - OFL.txt travels inside the copied puikit\fonts.
$FontsOfl = Join-Path $AppDir 'puikit\fonts\OFL.txt'
if (Test-Path $FontsOfl) {
    $NoticesExtras += @('--extra', "Noto Sans & Noto Sans Mono fonts (SIL Open Font License 1.1)=$FontsOfl")
} else {
    Fail "Font license OFL.txt not found at $FontsOfl"
}

# libarchive and the four compression libraries linked into it (built in Step 4b
# from crftwr/xefm-bin-deps).
$NoticesExtras += $LibarchiveNoticeExtras
$NoticesExtras += $GhosttyNoticeExtras
$NoticesExtras += @('--extra', "$ResvgNotice")

$NoticesArgs = @('--title', 'XeFM', '--scan', $SitePkgsDest) + $NoticesExtras + @('--output', $NoticesOut)
& $VenvPy $NoticesScript @NoticesArgs
if ($LASTEXITCODE -ne 0) { Fail 'Failed to generate third-party license notices (see errors above).' }

# ---------------------------------------------------------------------------
# Step 6: Pre-compile app + deps to .pyc (launcher runs with write_bytecode=0)
# ---------------------------------------------------------------------------
Info 'Step 6: Pre-compiling Python files...'
& $VenvPy -m compileall -q $AppDir $SitePkgsDest
if ($LASTEXITCODE -ne 0) { Warn 'compileall reported problems (non-fatal).' }

# ---------------------------------------------------------------------------
# Step 7: Build resources and compile the launcher
# ---------------------------------------------------------------------------
Info 'Step 7: Compiling the launcher...'

New-Item -ItemType Directory -Force -Path $ObjDir | Out-Null

# Stage .rc + .manifest into the obj dir so the .rc's relative includes resolve.
Copy-Item (Join-Path $ResDir 'XeFM.rc') $ObjDir -Force
Copy-Item (Join-Path $ResDir 'XeFM.manifest') $ObjDir -Force

# Generate the .ico (Pillow -> from XeFM.icns; else placeholder), preferring a
# hand-authored resources\XeFM.ico if one has been committed.
$IcoDest = Join-Path $ObjDir 'XeFM.ico'
if (Test-Path (Join-Path $ResDir 'XeFM.ico')) {
    Copy-Item (Join-Path $ResDir 'XeFM.ico') $IcoDest -Force
    Info 'Using committed resources\XeFM.ico'
} else {
    & $VenvPy (Join-Path $ScriptDir 'make_icon.py') --out $IcoDest
    if ($LASTEXITCODE -ne 0) { Warn 'Icon generation failed; continuing without an icon file may break rc.exe.' }
}
# The icon is compiled into XeFM.exe as a resource (see XeFM.rc) and the window
# icon loads from there at runtime, so no loose XeFM.ico is shipped in the bundle.

# Generate version_generated.h from $Version (major,minor,patch,build).
$vparts = @($Version -split '[.\-+]') | Where-Object { $_ -match '^\d+$' }
while ($vparts.Count -lt 4) { $vparts += '0' }
$verHeader = @"
/* Generated by build.ps1 - do not edit. */
#pragma once
#define XEFM_VER_MAJOR $($vparts[0])
#define XEFM_VER_MINOR $($vparts[1])
#define XEFM_VER_PATCH $($vparts[2])
#define XEFM_VER_BUILD $($vparts[3])
#define XEFM_VER_STR   "$Version"
"@
Set-Content -Path (Join-Path $ObjDir 'version_generated.h') -Value $verHeader -Encoding ASCII

# Compile the resource script -> XeFM.res
$ResOut = Join-Path $ObjDir 'XeFM.res'
& rc.exe /nologo /fo $ResOut (Join-Path $ObjDir 'XeFM.rc')
if ($LASTEXITCODE -ne 0) { Fail 'rc.exe failed.' }

# Compile + link the launcher -> XeFM.exe (GUI subsystem, no console).
# /MT (static CRT) so XeFM.exe has no load-time DLL dependency of its own - the
# whole CPython runtime, CRT included, lives under runtime\. python3XXt.dll is
# delay-loaded (delayimp.lib) so it is not resolved until the launcher has added
# runtime\ to the DLL search path.
#
# Py_GIL_DISABLED is defined here because on Windows nothing else defines it:
# one pyconfig.h serves both builds, and an embedder of the free-threaded one
# has to say so. It picks python3XXt.lib (pyconfig.h's #pragma), the object
# layout of the free-threaded ABI, and the DLL name launcher.c loads.
$ExeOut = Join-Path $AppRoot "$AppName.exe"
$clArgs = @(
    '/nologo', '/O2', '/MT', '/W3',
    '/DPy_GIL_DISABLED=1',
    "/I$PyInclude",
    (Join-Path $SrcDir 'launcher.c'),
    $ResOut,
    "/Fe:$ExeOut",
    "/Fo:$ObjDir\",
    '/link',
    "/LIBPATH:$PyLibs",
    '/SUBSYSTEM:WINDOWS',
    "/DELAYLOAD:$PyDllName.dll",
    'delayimp.lib',
    # We embed our own application manifest via XeFM.rc (RT_MANIFEST). Suppress
    # the linker's auto-generated manifest so the exe doesn't end up with two
    # conflicting RT_MANIFEST resources (two <assembly> roots => the SxS loader
    # reports "Invalid Xml syntax" and the app fails to start).
    '/MANIFEST:NO'
)
Info "cl.exe $($clArgs -join ' ')"
& cl.exe @clArgs
if ($LASTEXITCODE -ne 0) { Fail 'cl.exe failed to build the launcher.' }
if (-not (Test-Path $ExeOut)) { Fail "Launcher was not produced at $ExeOut." }

Success "Built $ExeOut"

# Compile + link xefmctl.exe (CONSOLE subsystem: it forwards its standard
# handles to runtime\python.exe running the xefmctl client). The Store
# package's app execution alias names it - the only way a shell outside the
# package can start anything in it (#983, src/xefmctl.c). It embeds no Python,
# so it needs neither the Python headers nor the delay-load machinery; /MT
# keeps it free of any load-time DLL of its own.
$CtlOut = Join-Path $AppRoot 'xefmctl.exe'
$ctlArgs = @(
    '/nologo', '/O2', '/MT', '/W3',
    (Join-Path $SrcDir 'xefmctl.c'),
    "/Fe:$CtlOut",
    "/Fo:$ObjDir\",
    '/link',
    '/SUBSYSTEM:CONSOLE'
)
Info "cl.exe $($ctlArgs -join ' ')"
& cl.exe @ctlArgs
if ($LASTEXITCODE -ne 0) { Fail 'cl.exe failed to build xefmctl.exe.' }
if (-not (Test-Path $CtlOut)) { Fail "xefmctl.exe was not produced at $CtlOut." }

Success "Built $CtlOut"

# ---------------------------------------------------------------------------
# Step 8 (optional): Zip for distribution
# ---------------------------------------------------------------------------
if ($Zip) {
    $ZipSuffix = @{ x64 = 'win-x64'; arm64 = 'win-arm64' }[$Arch]
    $ZipOut = Join-Path $BuildDir "XeFM-$Version-$ZipSuffix.zip"
    if (Test-Path $ZipOut) { Remove-Item -Force $ZipOut }
    Info "Creating $ZipOut"
    # Not Compress-Archive: Windows PowerShell 5.1's writes '\' into entry names,
    # which the zip format forbids - macOS/Linux unzip then drops most files and
    # makes folders with no permissions. Write the entries with '/' ourselves,
    # under the same top-level XeFM/ folder.
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $RootName = Split-Path -Leaf $AppRoot
    $RootLen = $AppRoot.TrimEnd('\').Length + 1
    $archive = [IO.Compression.ZipFile]::Open($ZipOut, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $null = $archive.CreateEntry("$RootName/")
        Get-ChildItem -Path $AppRoot -Recurse -Force | Sort-Object FullName | ForEach-Object {
            $rel = $RootName + '/' + $_.FullName.Substring($RootLen).Replace('\', '/')
            if ($_.PSIsContainer) {
                $null = $archive.CreateEntry("$rel/")
            } else {
                $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                    $archive, $_.FullName, $rel, [IO.Compression.CompressionLevel]::Optimal)
            }
        }
    } finally {
        $archive.Dispose()
    }
    Success "Created $ZipOut"
}

Write-Host ''
Success 'Build complete.'
Info "Bundle: $AppRoot"
Info "Run it:  & '$ExeOut'"
