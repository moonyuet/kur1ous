<#
.SYNOPSIS
    Build the kur1ous abi3 wheel and install it into every compatible DCC.

.DESCRIPTION
    DCCs covered: Maya, Blender, Houdini and 3ds Max. Nuke is intentionally NOT
    covered (it loads .krs* through its own ReadGeo/WriteGeo nodes and has no
    Python package to install).

    Steps:
      1. build   - run `maturin build --release` with the first interpreter that
                   has maturin (see -PythonExe, .venv, PATH, then mayapy)
      2. discover- find installed DCC interpreters (newest version per family,
                   or every version with -AllVersions)
      3. gate    - skip interpreters older than the wheel's `requires-python`
                   (the wheel is cp311-abi3, so Python >= 3.11)
      4. install - `<interpreter> -m pip install --force-reinstall --no-deps <wheel>`
      5. plugin  - copy the host's installable UI entry point (see plugins/README.md):
                   Blender add-on, Maya plug-in, Houdini shelf, 3ds Max MacroScripts
      6. verify  - import kur1ous from each DCC and report where it loaded from

    Blender needs special handling: its bundled Python is isolated from the user
    site-packages and its own site-packages usually lives under Program Files
    (admin-only). The script installs into Blender's user script modules
    directory (`...\scripts\addons\modules`), which Blender puts on sys.path for
    add-ons; if a plain headless Blender still cannot import kur1ous it reports
    the `--python-use-system-env` alternative instead of pretending to succeed.

    Exit codes: 0 = everything requested succeeded, 1 = at least one DCC failed,
                2 = usage/setup error (nothing was installed).

.PARAMETER Dcc
    Which families to deploy: maya, blender, houdini, max.
    Aliases: hou -> houdini, 3ds/3dsmax -> max. Default: all four.

.PARAMETER AllVersions
    Install into every installed version of each family, not just the newest.

.PARAMETER SkipBuild
    Use an existing wheel (newest in -DistDir, or the one given with -Wheel).

.PARAMETER BuildOnly
    Build the wheel and stop; do not touch any DCC.

.PARAMETER DryRun
    Show what would be built, installed and verified, without changing anything.

.PARAMETER NoVerify
    Install but skip the import verification step.

.PARAMETER Wheel
    Explicit wheel path (implies -SkipBuild).

.PARAMETER RepoRoot
    Repository root. Defaults to the parent of this script's directory.

.PARAMETER DistDir
    Where maturin writes the wheel. Defaults to <RepoRoot>\dist.

.PARAMETER PythonExe
    Interpreter used to run maturin. Defaults to KUR1OUS_PYTHON, then the first candidate
    that has it.

.EXAMPLE
    .\scripts\build_wheel.ps1
    Build and deploy to Maya, Blender, Houdini and 3ds Max (newest of each).

.EXAMPLE
    .\scripts\build_wheel.ps1 -DryRun -AllVersions
    Show the full plan, including every installed version, without changing anything.

.EXAMPLE
    .\scripts\build_wheel.ps1 -SkipBuild -Dcc maya,houdini
    Re-install the newest existing wheel into Maya and Houdini only.

.EXAMPLE
    .\scripts\build_wheel.ps1 -BuildOnly
    Just produce dist\kur1ous-<version>-cp311-abi3-win_amd64.whl.
#>
[CmdletBinding()]
param(
    [string[]]$Dcc,
    [switch]$AllVersions,
    [switch]$SkipBuild,
    [switch]$BuildOnly,
    [switch]$DryRun,
    [switch]$NoVerify,
    [string]$Wheel,
    [string]$RepoRoot,
    [string]$DistDir,
    [string]$PythonExe
)

$ErrorActionPreference = 'Continue'
if (Get-Variable -Name PSNativeCommandUseErrorActionPreference -ErrorAction SilentlyContinue) {
    $PSNativeCommandUseErrorActionPreference = $false   # handle exit codes ourselves
}

$script:Failures = New-Object System.Collections.Generic.List[string]
$script:Notes = New-Object System.Collections.Generic.List[string]

function Write-Step { param([string]$Text) Write-Host "`n== $Text" -ForegroundColor Cyan }
function Write-Info { param([string]$Text) Write-Host "   $Text" }
function Write-Warn { param([string]$Text) Write-Host "   ! $Text" -ForegroundColor Yellow }
function Write-Err  { param([string]$Text) Write-Host "   x $Text" -ForegroundColor Red }

function Invoke-Capture {
    <# Run a native command, returning its exit code and combined output. #>
    param([string]$FilePath, [string[]]$Arguments)
    if (-not (Test-Path -LiteralPath $FilePath)) {
        return [pscustomobject]@{ Code = 127; Output = "not found: $FilePath" }
    }
    try {
        $output = & $FilePath @Arguments 2>&1 | Out-String
        return [pscustomobject]@{ Code = $LASTEXITCODE; Output = $output }
    } catch {
        return [pscustomobject]@{ Code = 1; Output = $_.Exception.Message }
    }
}

function Get-VersionKey {
    <# Numeric sort key from a folder name: "3ds Max 2027" -> 2027.0.0.0,
       "Houdini 22.0.429" -> 22.0.429.0. [version] requires at least major.minor,
       so single-number names are zero-padded (otherwise they become $null and
       sort to the bottom, which silently picks an older DCC). #>
    param([string]$Name)
    $matches = [regex]::Matches($Name, '\d+(?:\.\d+)*')
    if ($matches.Count -eq 0) { return [version]'0.0.0.0' }
    $parts = @($matches[$matches.Count - 1].Value.Split('.'))
    while ($parts.Count -lt 4) { $parts += '0' }
    try { return [version]($parts[0..3] -join '.') } catch { return [version]'0.0.0.0' }
}

function Get-PythonVersion {
    <# Python version of an interpreter, parsed from a marker line so that startup
       banners cannot confuse it (3ds Max's python.exe prints a PYTHONPATH notice
       before any output). #>
    param([string]$Interp)
    if (-not (Test-Path -LiteralPath $Interp)) { return $null }
    $result = Invoke-Capture $Interp @('-c', 'import sys;print("KUR1OUSPY %d.%d" % sys.version_info[:2])')
    if ($result.Code -ne 0) { return $null }
    $found = [regex]::Matches($result.Output, 'KUR1OUSPY\s+(\d+\.\d+)')
    if ($found.Count -eq 0) { return $null }
    return [version]$found[$found.Count - 1].Groups[1].Value
}

function New-Target {
    param([string]$Family, [string]$Version, [string]$Interp, [string]$Kind,
          [string]$BundledPython, [string]$BlenderExe)
    [pscustomobject]@{
        Family        = $Family
        Version       = $Version
        Interp        = $Interp
        Kind          = $Kind            # mayapy | hython | python | blender
        BundledPython = $BundledPython   # Blender only
        BlenderExe    = $BlenderExe      # Blender only
        Python        = $null
        Install       = 'pending'
        Verify        = 'pending'
        Detail        = ''
    }
}

function Get-ProgramFilesRoots {
    @($env:ProgramFiles, ${env:ProgramFiles(x86)}, 'C:\Program Files') |
        Where-Object { $_ -and (Test-Path -LiteralPath $_) } |
        Select-Object -Unique
}

function Find-DccTargets {
    param([string[]]$Families)
    $targets = @()
    $roots = Get-ProgramFilesRoots

    if ($Families -contains 'maya') {
        foreach ($root in $roots) {
            $autodesk = Join-Path $root 'Autodesk'
            if (-not (Test-Path -LiteralPath $autodesk)) { continue }
            Get-ChildItem -LiteralPath $autodesk -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like 'Maya*' -and $_.Name -notlike '*USD*' } |
                ForEach-Object {
                    $exe = Join-Path $_.FullName 'bin\mayapy.exe'
                    if (Test-Path -LiteralPath $exe) {
                        $targets += New-Target 'maya' $_.Name $exe 'mayapy'
                    }
                }
        }
    }

    if ($Families -contains 'houdini') {
        $hfs = $env:HFS
        if ($hfs) {
            $exe = Join-Path $hfs 'bin\hython.exe'
            if (Test-Path -LiteralPath $exe) {
                $targets += New-Target 'houdini' (Split-Path -Leaf $hfs) $exe 'hython'
            }
        }
        foreach ($root in $roots) {
            $se = Join-Path $root 'Side Effects Software'
            if (-not (Test-Path -LiteralPath $se)) { continue }
            Get-ChildItem -LiteralPath $se -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like 'Houdini*' -and $_.Name -notlike '*Engine*' -and $_.Name -notlike '*Server*' } |
                ForEach-Object {
                    $exe = Join-Path $_.FullName 'bin\hython.exe'
                    if (Test-Path -LiteralPath $exe) {
                        $targets += New-Target 'houdini' $_.Name $exe 'hython'
                    }
                }
        }
    }

    if ($Families -contains 'blender') {
        foreach ($root in $roots) {
            $bf = Join-Path $root 'Blender Foundation'
            if (-not (Test-Path -LiteralPath $bf)) { continue }
            Get-ChildItem -LiteralPath $bf -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like 'Blender*' } |
                ForEach-Object {
                    $exe = Join-Path $_.FullName 'blender.exe'
                    if (-not (Test-Path -LiteralPath $exe)) { return }
                    # <dir>\<version>\python\bin\python.exe
                    $bundled = Get-ChildItem -LiteralPath $_.FullName -Directory -ErrorAction SilentlyContinue |
                        ForEach-Object { Join-Path $_.FullName 'python\bin\python.exe' } |
                        Where-Object { Test-Path -LiteralPath $_ } |
                        Select-Object -First 1
                    $targets += New-Target 'blender' $_.Name $exe 'blender' $bundled $exe
                }
        }
    }

    if ($Families -contains 'max') {
        foreach ($root in $roots) {
            $autodesk = Join-Path $root 'Autodesk'
            if (-not (Test-Path -LiteralPath $autodesk)) { continue }
            Get-ChildItem -LiteralPath $autodesk -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -like '3ds Max*' } |
                ForEach-Object {
                    $batch = Join-Path $_.FullName '3dsmaxbatch.exe'
                    $python = Join-Path $_.FullName 'Python\python.exe'
                    if ((Test-Path -LiteralPath $batch) -and (Test-Path -LiteralPath $python)) {
                        $targets += New-Target 'max' $_.Name $python 'python'
                    }
                }
        }
    }

    return $targets
}

function Select-NewestPerFamily {
    param($Targets)
    $kept = @()
    foreach ($family in ($Targets | Select-Object -ExpandProperty Family -Unique)) {
        $ofFamily = @($Targets | Where-Object { $_.Family -eq $family })
        $kept += ($ofFamily | Sort-Object -Property @{ Expression = { Get-VersionKey $_.Version } } -Descending | Select-Object -First 1)
    }
    return $kept
}

function Resolve-BuildPython {
    param([string]$Preferred, [string]$Repo)
    $candidates = New-Object System.Collections.Generic.List[string]
    if ($Preferred) { $candidates.Add($Preferred) }
    $candidates.Add((Join-Path $Repo '.venv\Scripts\python.exe'))
    $candidates.Add((Join-Path $Repo 'venv\Scripts\python.exe'))
    $candidates.Add('python')
    $candidates.Add('python3')
    # mayapy usually carries maturin, so it is a good last resort
    foreach ($exe in (Find-DccTargets @('maya') | Sort-Object -Property @{ Expression = { Get-VersionKey $_.Version } } -Descending | Select-Object -ExpandProperty Interp)) {
        $candidates.Add($exe)
    }

    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        $exe = $candidate
        if ($candidate -match '\\|/') {
            if (-not (Test-Path -LiteralPath $candidate)) { continue }
        } else {
            $resolved = Get-Command $candidate -ErrorAction SilentlyContinue
            if (-not $resolved) { continue }
            $exe = $resolved.Source
        }
        $result = Invoke-Capture $exe @('-c', 'import maturin;print(getattr(maturin,"__version__","ok"))')
        if ($result.Code -eq 0) {
            return [pscustomobject]@{ Exe = $exe; Version = $result.Output.Trim() }
        }
    }
    return $null
}

function Get-WheelPath {
    param([string]$Dir)
    if (-not (Test-Path -LiteralPath $Dir)) { return $null }
    Get-ChildItem -LiteralPath $Dir -Filter 'kur1ous-*.whl' -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
}

function Install-Target {
    param($Target, [string]$WheelPath)
    $pipArgs = @('-m', 'pip', 'install', '--force-reinstall', '--no-deps')

    if ($Target.Family -eq 'blender') {
        # Blender's own site-packages is usually admin-only and it ignores the user
        # site by default, so install into the per-user add-on modules directory,
        # which Blender puts on sys.path for add-ons.
        $bundled = $Target.BundledPython
        if (-not $bundled) {
            return [pscustomobject]@{ Ok = $false; Detail = 'no bundled python found'; Command = '' }
        }
        $versionDir = Split-Path -Leaf (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $bundled)))
        $userScripts = Join-Path $env:APPDATA "Blender Foundation\Blender\$versionDir\scripts"
        $modulesDir = Join-Path $userScripts 'addons\modules'
        # pip --target refuses to replace existing files, so drop any previous
        # copy inside this directory only (nothing outside it is ever removed).
        $stale = Get-ChildItem -LiteralPath $modulesDir -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like 'kur1ous*' }
        $installArgs = @('-m', 'pip', 'install', '--no-deps', '--upgrade', '--target', $modulesDir, $WheelPath)
        if ($DryRun) {
            $detail = "would install into $modulesDir"
            if ($stale) { $detail += " (replacing $($stale.Count) existing entr$(if ($stale.Count -eq 1) { 'y' } else { 'ies' }))" }
            return [pscustomobject]@{ Ok = $true; Detail = $detail; Command = "$bundled $($installArgs -join ' ')" }
        }
        New-Item -ItemType Directory -Force -Path $modulesDir | Out-Null
        foreach ($entry in $stale) { Remove-Item -LiteralPath $entry.FullName -Recurse -Force }
        $result = Invoke-Capture $bundled $installArgs
        if ($result.Code -ne 0) {
            return [pscustomobject]@{ Ok = $false; Detail = ($result.Output.Trim() -split "`n" | Select-Object -Last 2) -join ' / '; Command = "$bundled $($installArgs -join ' ')" }
        }
        return [pscustomobject]@{ Ok = $true; Detail = "installed into $modulesDir"; Command = "$bundled $($installArgs -join ' ')" }
    }

    $installArgs = $pipArgs + @($WheelPath)
    if ($DryRun) {
        return [pscustomobject]@{ Ok = $true; Detail = 'would install into this interpreter'; Command = "$($Target.Interp) $($installArgs -join ' ')" }
    }
    $result = Invoke-Capture $Target.Interp $installArgs
    if ($result.Code -ne 0) {
        return [pscustomobject]@{ Ok = $false; Detail = ($result.Output.Trim() -split "`n" | Select-Object -Last 2) -join ' / '; Command = "$($Target.Interp) $($installArgs -join ' ')" }
    }
    $already = ($result.Output -split "`n" | Where-Object { $_ -match 'already satisfied' }).Count -gt 0
    return [pscustomobject]@{ Ok = $true; Detail = $(if ($already) { 'already satisfied' } else { 'installed' }); Command = "$($Target.Interp) $($installArgs -join ' ')" }
}

function Install-Plugin {
    <# Copy the host's installable UI entry point after the wheel is installed. #>
    param($Target, [string]$Repo)
    $pluginRoot = Join-Path $Repo 'plugins'
    $source = $null
    $destination = $null

    switch ($Target.Family) {
        'blender' {
            $source = Join-Path $pluginRoot 'blender\kur1ous_blender.py'
            if ($Target.BundledPython) {
                $versionDir = Split-Path -Leaf (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $Target.BundledPython)))
                $destination = Join-Path $env:APPDATA "Blender Foundation\Blender\$versionDir\scripts\addons\kur1ous_blender.py"
            }
        }
        'maya' {
            $source = Join-Path $pluginRoot 'maya\kur1ous_maya.py'
            if (-not $DryRun) {
                $probe = 'import maya.standalone; maya.standalone.initialize(name="python"); import os; print("KUR1OUSPLUGIN", os.environ.get("MAYA_PLUG_IN_PATH", "").split(os.pathsep)[0])'
                $result = Invoke-Capture $Target.Interp @('-c', $probe)
                foreach ($line in ($result.Output -split "`r?`n")) {
                    $trimmed = $line.Trim()
                    if ($trimmed.StartsWith('KUR1OUSPLUGIN ')) {
                        $pluginDir = $trimmed.Substring(14).Trim()
                        if ($pluginDir) { $destination = Join-Path $pluginDir 'kur1ous_maya.py' }
                    }
                }
            }
        }
        'houdini' {
            $source = Join-Path $pluginRoot 'houdini\Kur1ous.shelf'
            if (-not $DryRun) {
                $probe = 'import hou; print("KUR1OUSPREF", hou.getenv("HOUDINI_USER_PREF_DIR"))'
                $result = Invoke-Capture $Target.Interp @('-c', $probe)
                foreach ($line in ($result.Output -split "`r?`n")) {
                    $trimmed = $line.Trim()
                    if ($trimmed.StartsWith('KUR1OUSPREF ')) {
                        $prefDir = $trimmed.Substring(12).Trim()
                        if ($prefDir) { $destination = Join-Path $prefDir 'toolbar\Kur1ous.shelf' }
                    }
                }
            }
        }
        'max' {
            $source = Join-Path $pluginRoot 'max\kur1ous_max.ms'
            $yearMatch = [regex]::Match($Target.Version, '(\d{4})')
            if ($yearMatch.Success) {
                $year = $yearMatch.Groups[1].Value
                $macroRoot = Join-Path $env:LOCALAPPDATA 'Autodesk\3dsMax'
                $macroDir = $null
                if (Test-Path -LiteralPath $macroRoot) {
                    $found = Get-ChildItem -LiteralPath $macroRoot -Directory -ErrorAction SilentlyContinue |
                        Where-Object { $_.Name -like "$year*" } |
                        ForEach-Object {
                            Get-ChildItem -LiteralPath $_.FullName -Recurse -Directory -ErrorAction SilentlyContinue |
                                Where-Object { $_.Name -eq 'usermacros' } | Select-Object -First 1
                        } | Select-Object -First 1
                    if ($found) { $macroDir = $found.FullName }
                }
                if (-not $macroDir) {
                    $macroDir = Join-Path $env:LOCALAPPDATA "Autodesk\3dsMax\$year - 64bit\ENU\usermacros"
                }
                $destination = Join-Path $macroDir 'kur1ous_max.ms'
            }
        }
    }

    if (-not $source -or -not (Test-Path -LiteralPath $source)) {
        return [pscustomobject]@{ Ok = $false; Detail = "plugin source missing: $source" }
    }
    if ($DryRun) {
        if ($destination) {
            return [pscustomobject]@{ Ok = $true; Detail = "would install plugin into $destination" }
        }
        return [pscustomobject]@{ Ok = $true; Detail = "would install plugin $(Split-Path -Leaf $source)" }
    }
    if (-not $destination) {
        return [pscustomobject]@{ Ok = $false; Detail = "could not discover the $($Target.Family) plugin directory" }
    }
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination) | Out-Null
    Copy-Item -LiteralPath $source -Destination $destination -Force
    return [pscustomobject]@{ Ok = $true; Detail = "plugin installed at $destination" }
}

function Test-Target {
    <# Import kur1ous from the DCC and report where it came from. A marker line is
       used because Blender and 3ds Max print their own startup output, and
       Blender exits 0 even when the import raises. #>
    param($Target, [string]$Repo)
    $probe = 'import kur1ous, kur1ous._native as n; print("KUR1OUSPATH", kur1ous.__file__); print("KUR1OUSVER", n.VERSION)'

    function Get-Loaded {
        <# Read marker lines rather than one regex: interpreter paths contain spaces
           ("C:\Program Files\Blender Foundation\..."), which a \S+ capture splits. #>
        param([string]$Text)
        $path = $null
        $version = '?'
        foreach ($line in ($Text -split "`r?`n")) {
            $trimmed = $line.Trim()
            if ($trimmed.StartsWith('KUR1OUSPATH ')) { $path = $trimmed.Substring(12).Trim() }
            elseif ($trimmed.StartsWith('KUR1OUSVER ')) { $version = $trimmed.Substring(11).Trim() }
        }
        if (-not $path) { return $null }
        return [pscustomobject]@{ Path = $path; Version = $version }
    }

    if ($Target.Family -eq 'blender') {
        $plain = Invoke-Capture $Target.BlenderExe @('-b', '--factory-startup', '--python-expr', $probe)
        $loaded = Get-Loaded $plain.Output
        if (-not $loaded) {
            $withEnv = Invoke-Capture $Target.BlenderExe @('-b', '--factory-startup', '--python-use-system-env', '--python-expr', $probe)
            $loaded = Get-Loaded $withEnv.Output
            if ($loaded) {
                return [pscustomobject]@{ Ok = $true; Detail = 'ok with --python-use-system-env'; Where = "$($loaded.Path) (v$($loaded.Version))" }
            }
            $tail = ($plain.Output.Trim() -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
            return [pscustomobject]@{ Ok = $false; Detail = 'Blender cannot import kur1ous'; Where = $tail }
        }
    } else {
        $result = Invoke-Capture $Target.Interp @('-c', $probe)
        $loaded = Get-Loaded $result.Output
        if (-not $loaded) {
            $tail = ($result.Output.Trim() -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
            return [pscustomobject]@{ Ok = $false; Detail = 'import failed'; Where = $tail }
        }
    }

    $checkout = Join-Path $Repo 'python'
    $shadowed = $loaded.Path -like "*$checkout*"
    return [pscustomobject]@{
        Ok     = $true
        Detail = $(if ($shadowed) { 'ok (loading the checkout, not the install)' } else { 'ok' })
        Where  = "$($loaded.Path) (v$($loaded.Version))"
    }
}

# ============================== main ==============================

$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
if (-not $RepoRoot) { $RepoRoot = Split-Path -Parent $scriptDir }
if (-not $DistDir) { $DistDir = Join-Path $RepoRoot 'dist' }

$validFamilies = @('maya', 'blender', 'houdini', 'max')
if (-not $Dcc -or $Dcc.Count -eq 0) { $Dcc = $validFamilies }
$families = @()
foreach ($entry in $Dcc) {
    # Both `-Dcc maya,hou` (PowerShell passes an array) and a quoted `"maya,hou"` (one string)
    # are accepted, as are spaces around the commas.
    foreach ($name in ($entry -split ',')) {
        $trimmed = $name.Trim()
        if (-not $trimmed) { continue }
        switch ($trimmed.ToLower()) {
            'maya'    { $families += 'maya' }
            'blender' { $families += 'blender' }
            'houdini' { $families += 'houdini' }
            'hou'     { $families += 'houdini' }
            'max'     { $families += 'max' }
            '3dsmax'  { $families += 'max' }
            '3ds'     { $families += 'max' }
            default   { Write-Host "unknown -Dcc '$trimmed' (expected: $($validFamilies -join ', '))" -ForegroundColor Red; exit 2 }
        }
    }
}
$families = $families | Select-Object -Unique

if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot 'pyproject.toml'))) {
    Write-Host "not a kur1ous checkout: $RepoRoot (no pyproject.toml)" -ForegroundColor Red
    exit 2
}

# The wheel is cp311-abi3; read the real floor from pyproject instead of hardcoding.
$minPython = [version]'3.11'
$pyprojectPath = Join-Path $RepoRoot 'pyproject.toml'
$match = Select-String -LiteralPath $pyprojectPath -Pattern 'requires-python\s*=\s*">=\s*([0-9]+\.[0-9]+)' | Select-Object -First 1
if ($match) { $minPython = [version]$match.Matches[0].Groups[1].Value }

Write-Host "kur1ous build + deploy" -ForegroundColor Green
Write-Info "repo      : $RepoRoot"
Write-Info "dist      : $DistDir"
Write-Info "families  : $($families -join ', ')"
Write-Info "min python: $minPython (wheel is cp311-abi3)"
if ($DryRun) { Write-Warn 'DRY RUN - nothing will be built, installed or changed' }

# ---- 1. build -------------------------------------------------------------
if ($Wheel) { $SkipBuild = $true }

if (-not $PythonExe -and $env:KUR1OUS_PYTHON) { $PythonExe = $env:KUR1OUS_PYTHON }


if (-not $SkipBuild) {
    Write-Step 'Building the wheel'
    $buildPy = Resolve-BuildPython -Preferred $PythonExe -Repo $RepoRoot
    if (-not $buildPy) {
        Write-Err 'no interpreter with maturin found'
        Write-Info "install it first, e.g.  $((Find-DccTargets @('maya') | Select-Object -First 1).Interp) -m pip install maturin"
        exit 2
    }
    Write-Info "maturin via $($buildPy.Exe)"
    if ($DryRun) {
        Write-Info "would run: maturin build --release -o $DistDir   (cwd $RepoRoot)"
    } else {
        New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
        Push-Location $RepoRoot
        try {
            $result = Invoke-Capture $buildPy.Exe @('-m', 'maturin', 'build', '--release', '-o', $DistDir)
        } finally {
            Pop-Location
        }
        foreach ($line in ($result.Output.Trim() -split "`n" | Select-Object -Last 4)) { Write-Info $line }
        if ($result.Code -ne 0) {
            Write-Err "maturin build failed (exit $($result.Code))"
            exit 2
        }
        $script:Notes.Add('wheel rebuilt')
    }
}

# ---- 2. locate the wheel --------------------------------------------------
$wheelFile = if ($Wheel) { Get-Item -LiteralPath $Wheel -ErrorAction SilentlyContinue } else { Get-WheelPath $DistDir }
$wheelPath = if ($wheelFile) { $wheelFile.FullName } else { $null }
$wheelWouldBuild = $false
if (-not $wheelPath) {
    if ($DryRun -and -not $SkipBuild) {
        $wheelPath = Join-Path $DistDir 'kur1ous-*.whl (would be built)'
        $wheelWouldBuild = $true
    } else {
        Write-Err "no kur1ous-*.whl found in $DistDir"
        exit 2
    }
}
Write-Step 'Wheel'
Write-Info "$wheelPath"
if ($wheelWouldBuild) {
    Write-Info 'would be produced by the build above'
} else {
    Write-Info ("{0:N0} bytes, built {1}" -f $wheelFile.Length, $wheelFile.LastWriteTime)
}

if ($BuildOnly) {
    Write-Host "`nbuild-only: no DCC was touched" -ForegroundColor Green
    exit 0
}

# ---- 3. discover and deploy ----------------------------------------------
Write-Step 'Discovering DCC interpreters'
$allTargets = Find-DccTargets -Families $families
foreach ($family in $families) {
    if (-not ($allTargets | Where-Object { $_.Family -eq $family })) {
        Write-Warn "$family : no interpreter found"
        $script:Failures.Add("$family not found")
    }
}
$targets = if ($AllVersions) { $allTargets } else { Select-NewestPerFamily -Targets $allTargets }
$targets = $targets | Sort-Object -Property Family, @{ Expression = { Get-VersionKey $_.Version } } -Descending

foreach ($target in $targets) {
    Write-Step "$($target.Family) $($target.Version)"
    # blender.exe takes no -c: ask the bundled interpreter instead.
    $queryExe = if ($target.Family -eq 'blender' -and $target.BundledPython) { $target.BundledPython } else { $target.Interp }
    $target.Python = Get-PythonVersion $queryExe
    Write-Info "interpreter: $($target.Interp)"
    if ($target.Family -eq 'blender') { Write-Info "bundled py : $(if ($target.BundledPython) { $target.BundledPython } else { 'not found' })" }
    Write-Info "python     : $(if ($target.Python) { $target.Python } else { 'unknown' })"

    if (-not $target.Python) {
        $target.Install = 'skipped'; $target.Verify = 'skipped'
        $target.Detail = 'interpreter could not be queried'
        Write-Warn $target.Detail
        $script:Failures.Add("$($target.Family) $($target.Version): $($target.Detail)")
        continue
    }
    if ($target.Python -lt $minPython) {
        $target.Install = 'skipped'; $target.Verify = 'skipped'
        $target.Detail = "python $($target.Python) < $minPython"
        Write-Warn "skipped: $($target.Detail) (wheel is cp311-abi3)"
        continue
    }

    $install = Install-Target -Target $target -WheelPath $wheelPath
    if (-not $install.Ok) {
        $target.Install = 'FAILED'; $target.Verify = 'skipped'
        $target.Detail = $install.Detail
        Write-Err "install failed: $($install.Detail)"
        Write-Info "command: $($install.Command)"
        $script:Failures.Add("$($target.Family) $($target.Version): install failed")
        continue
    }
    $target.Install = if ($DryRun) { 'would install' } else { 'installed' }
    Write-Info $install.Detail

    $plugin = Install-Plugin -Target $target -Repo $RepoRoot
    if ($plugin.Ok) {
        Write-Info "plugin: $($plugin.Detail)"
    } else {
        Write-Err "plugin: $($plugin.Detail)"
        $script:Failures.Add("$($target.Family) $($target.Version): plugin install failed")
    }

    if ($DryRun -or $NoVerify) {
        $target.Verify = 'skipped'
        continue
    }

    $verify = Test-Target -Target $target -Repo $RepoRoot
    $target.Verify = if ($verify.Ok) { 'ok' } else { 'FAILED' }
    $target.Detail = "$($verify.Detail)"
    Write-Info "verify: $($verify.Detail)"
    Write-Info "loaded: $($verify.Where)"
    if (-not $verify.Ok) {
        $script:Failures.Add("$($target.Family) $($target.Version): verify failed")
    } elseif ($verify.Detail -match 'checkout') {
        $script:Notes.Add("$($target.Family) $($target.Version) is loading the checkout (PYTHONPATH?), not the installed wheel")
    } elseif ($verify.Detail -match 'python-use-system-env') {
        $script:Notes.Add("launch Blender with --python-use-system-env for $($target.Family) $($target.Version)")
    }
}

# ---- 4. summary ----------------------------------------------------------
Write-Step 'Summary'
$rows = $targets | ForEach-Object {
    [pscustomobject]@{
        DCC     = $_.Family
        Version = $_.Version
        Python  = if ($_.Python) { $_.Python.ToString() } else { '?' }
        Install = $_.Install
        Verify  = $_.Verify
        Note    = $_.Detail
    }
}
$rows | Format-Table -AutoSize | Out-String | Write-Host

if ($script:Notes.Count -gt 0) {
    Write-Host 'Notes:' -ForegroundColor Cyan
    foreach ($note in ($script:Notes | Select-Object -Unique)) { Write-Host "  - $note" }
}
if ($script:Failures.Count -gt 0) {
    Write-Host "`nFAILED ($($script:Failures.Count)):" -ForegroundColor Red
    foreach ($failure in $script:Failures) { Write-Host "  - $failure" }
    Write-Host "`nBlender reminder: its bundled Python ignores the user site; if verify failed," -ForegroundColor Yellow
    Write-Host "launch Blender with --python-use-system-env, or install with an elevated shell." -ForegroundColor Yellow
    exit 1
}

Write-Host "`nall requested DCCs updated" -ForegroundColor Green
exit 0
