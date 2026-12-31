<#
.SYNOPSIS
    Register or unregister Windows Explorer file icons for kur1ous (.krs*) output files.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register_file_icons.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\register_file_icons.ps1 -Unregister
#>
param(
    [string]$IconPath = (Join-Path $PSScriptRoot "..\icons\kur1ous_logo.ico"),
    [switch]$Unregister
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$fileTypes = @(
    @{ Ext = ".krs";    ProgId = "Kur1ous.Json";      Description = "Kur1ous JSON Container" }
    @{ Ext = ".krsm";   ProgId = "Kur1ous.Model";     Description = "Kur1ous Model" }
    @{ Ext = ".krsz";   ProgId = "Kur1ous.Look";      Description = "Kur1ous Look" }
    @{ Ext = ".krsx";   ProgId = "Kur1ous.Light";     Description = "Kur1ous Light Rig" }
    @{ Ext = ".krsc";   ProgId = "Kur1ous.Combo";     Description = "Kur1ous Combo Bundle" }
    @{ Ext = ".krsl";   ProgId = "Kur1ous.Library";   Description = "Kur1ous Library" }
    @{ Ext = ".krsly";  ProgId = "Kur1ous.Layout";    Description = "Kur1ous Layout" }
    @{ Ext = ".krscam"; ProgId = "Kur1ous.Camera";    Description = "Kur1ous Camera Rig" }
    @{ Ext = ".krsr";   ProgId = "Kur1ous.Rig";       Description = "Kur1ous Rig" }
    @{ Ext = ".krsa";   ProgId = "Kur1ous.Animation"; Description = "Kur1ous Animation Clip" }
    @{ Ext = ".krsf";   ProgId = "Kur1ous.Cache";     Description = "Kur1ous FX Cache" }
    @{ Ext = ".krsb";   ProgId = "Kur1ous.Blend";     Description = "Kur1ous Blend Shapes" }
    @{ Ext = ".krsgeo"; ProgId = "Kur1ous.Geometry";  Description = "Kur1ous Geometry" }
    @{ Ext = ".krsmt";  ProgId = "Kur1ous.Material";  Description = "Kur1ous Material" }
    @{ Ext = ".krspt";  ProgId = "Kur1ous.PointCloud"; Description = "Kur1ous Point Cloud" }
    @{ Ext = ".krsvol"; ProgId = "Kur1ous.Volume";     Description = "Kur1ous Volume References" }
    @{ Ext = ".krstx";  ProgId = "Kur1ous.Texture";    Description = "Kur1ous KTX2 Texture" }
    @{ Ext = ".krsref"; ProgId = "Kur1ous.Reference";  Description = "Kur1ous Reference Layer" }
    @{ Ext = ".krsgrant"; ProgId = "Kur1ous.OpticsGrant"; Description = "Kur1ous Optics Grant" }
    @{ Ext = ".krskeystore"; ProgId = "Kur1ous.Keystore"; Description = "Kur1ous Keystore" }
)

$classesRoot = "HKCU:\Software\Classes"

if ($Unregister) {
    foreach ($entry in $fileTypes) {
        $extKey = Join-Path $classesRoot $entry.Ext
        if (Test-Path -LiteralPath $extKey) {
            $current = (Get-ItemProperty -LiteralPath $extKey -ErrorAction SilentlyContinue)."(default)"
            if ($current -like "Kur1ous.*") {
                Remove-Item -LiteralPath $extKey -Recurse -Force
            }
        }
        $progIdKey = Join-Path $classesRoot $entry.ProgId
        if (Test-Path -LiteralPath $progIdKey) {
            Remove-Item -LiteralPath $progIdKey -Recurse -Force
        }
    }
    Write-Output "Unregistered $($fileTypes.Count) Kur1ous file types from $classesRoot."
} else {
    $resolvedIcon = (Resolve-Path -LiteralPath $IconPath).ProviderPath
    $iconValue = "`"$resolvedIcon`",0"

    foreach ($entry in $fileTypes) {
        $extKey = Join-Path $classesRoot $entry.Ext
        $progIdKey = Join-Path $classesRoot $entry.ProgId
        $defaultIconKey = Join-Path $progIdKey "DefaultIcon"

        New-Item -Path $extKey -Force | Out-Null
        Set-ItemProperty -LiteralPath $extKey -Name "(Default)" -Value $entry.ProgId

        New-Item -Path $progIdKey -Force | Out-Null
        Set-ItemProperty -LiteralPath $progIdKey -Name "(Default)" -Value $entry.Description

        New-Item -Path $defaultIconKey -Force | Out-Null
        Set-ItemProperty -LiteralPath $defaultIconKey -Name "(Default)" -Value $iconValue
    }
    Write-Output "Registered $($fileTypes.Count) .krs* file types with icon $iconValue."
}

if (-not ("Kur1ous.ShellNotify" -as [type])) {
    Add-Type -Namespace "Kur1ous" -Name "ShellNotify" -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("shell32.dll")]
public static extern void SHChangeNotify(uint wEventId, uint uFlags, System.IntPtr dwItem1, System.IntPtr dwItem2);
"@
}
[Kur1ous.ShellNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)

# Explorer sometimes keeps the old shell icon until the icon cache is rebuilt.
$ie4uinit = Join-Path $env:WINDIR "System32\ie4uinit.exe"
if (Test-Path -LiteralPath $ie4uinit) {
    try {
        Start-Process -FilePath $ie4uinit -ArgumentList "-show" -Wait -WindowStyle Hidden
    } catch {
        # The association change above is still enough; do not fail registration.
    }
}
