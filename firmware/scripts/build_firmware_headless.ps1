param(
  [string]$Config = "Debug",
  [string]$CubeIde = "C:\ST\STM32CubeIDE_1.18.1\STM32CubeIDE",
  [string]$ProjectDir = "",
  [string]$ArtifactFileName,
  [ValidateSet("Developer","Production","Pressure","PressureHome","PressureLimitRefuel","PressureLimitPrint")]
  [string]$DiagnosticsProfile = "Production",
  [string]$ProductionBuildDirectory = "",
  [switch]$CheckMainStack
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjName = "LabCraft_firmware"

$developer = $DiagnosticsProfile -eq "Developer"
$reducedHome = $DiagnosticsProfile -eq "PressureHome"
$limitRefuel = $DiagnosticsProfile -eq "PressureLimitRefuel"
$limitPrint = $DiagnosticsProfile -eq "PressureLimitPrint"
$pressure = $limitRefuel -or $limitPrint -or $reducedHome -or $DiagnosticsProfile -eq "Pressure"
if (($limitRefuel -or $limitPrint) -and $PSBoundParameters.ContainsKey("ArtifactFileName")) {
  throw "Staged profiles require their fixed artifact filenames."
}
if ($PSBoundParameters.ContainsKey("ArtifactFileName") -and $ArtifactFileName -like "LabCraft_firmware_limit_*") {
  throw "Reserved staged profile filename."
}
if (($developer -or $pressure) -and $ProductionBuildDirectory) {
  throw "ProductionBuildDirectory requires DiagnosticsProfile Production."
}
if (!$developer -and $Config -ne "Debug") {
  throw "The production diagnostic profile is qualified only with Debug settings."
}
if (-not $PSBoundParameters.ContainsKey("ArtifactFileName")) {
  $ArtifactFileName = if ($developer) { "LabCraft_firmware_developer.bin" }
                      elseif ($limitRefuel) { "LabCraft_firmware_limit_refuel.bin" }
                      elseif ($limitPrint) { "LabCraft_firmware_limit_print.bin" }
                      elseif ($reducedHome) { "LabCraft_firmware_pressure_home.bin" }
                      elseif ($pressure) { "LabCraft_firmware_pressure.bin" }
                      elseif ($ProductionBuildDirectory) { "LabCraft_firmware_production.bin" }
                      else { "LabCraft_firmware.bin" }
}
if (($developer -or $pressure -or $ProductionBuildDirectory) -and $ArtifactFileName -ieq "LabCraft_firmware.bin") {
  throw "The integration artifact filename is reserved for the default Production build."
}
if (($reducedHome -and $ArtifactFileName -ieq "LabCraft_firmware_pressure.bin") -or
    (!$reducedHome -and $ArtifactFileName -ieq "LabCraft_firmware_pressure_home.bin")) {
  throw "The two pressure profiles require distinct artifact filenames."
}

if ([string]::IsNullOrWhiteSpace($ArtifactFileName) -or
    $ArtifactFileName.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
    -not $ArtifactFileName.EndsWith(".bin", [System.StringComparison]::OrdinalIgnoreCase)) {
  throw "ArtifactFileName must be a .bin filename without a directory: $ArtifactFileName"
}
if ([string]::IsNullOrWhiteSpace($ProjectDir)) {
  $ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
} else {
  $ProjectDir = (Resolve-Path $ProjectDir).Path
}

$artifactDir = Join-Path $ProjectDir "artifacts"
$profileOptions = @()
$buildDirectory = $ProductionBuildDirectory
if ($developer -or $pressure) {
  # CubeIDE's -D rewrites .cproject metadata. Apply it only to disposable inputs.
  $profileName = if ($pressure) { "pressure" } else { "developer" }
  $definition = if ($limitRefuel) { "LC_PRESSURE_QUALIFICATION=3" }
                elseif ($limitPrint) { "LC_PRESSURE_QUALIFICATION=4" }
                elseif ($reducedHome) { "LC_PRESSURE_QUALIFICATION=2" }
                elseif ($pressure) { "LC_PRESSURE_QUALIFICATION=1" } else { "LC_PRODUCTION_DIAGNOSTICS=0" }
  $profileOptions = @("-D", $definition)
  $buildDirectory = Join-Path $env:TEMP ("labcraft_" + $profileName + "_" + [guid]::NewGuid())
  $artifactDir = Join-Path $artifactDir $profileName
}
if ($buildDirectory) {
  $buildDirectory = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($buildDirectory)
  if ($buildDirectory.StartsWith(($ProjectDir + [IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)) {
    throw "Select a new build directory outside the firmware project."
  }
  $output = New-Item -ItemType Directory -Path $buildDirectory -ErrorAction Stop
  foreach ($name in @(".project", ".cproject", ".settings", "Core", "Middlewares", "Drivers",
                      "STM32F446ZETX_FLASH.ld", "STM32F446ZETX_RAM.ld")) {
    Copy-Item -LiteralPath (Join-Path $ProjectDir $name) -Destination $output.FullName -Recurse
  }
  $ProjectDir = $output.FullName
  if ($ProductionBuildDirectory) { $artifactDir = Join-Path $ProjectDir "artifacts" }
}

if (-not (Test-Path $CubeIde)) {
  throw "STM32CubeIDE directory not found: $CubeIde"
}

$headlessBuild = Join-Path $CubeIde "headless-build.bat"
if (-not (Test-Path $headlessBuild)) {
  throw "headless-build.bat not found under STM32CubeIDE directory: $CubeIde"
}

$Ws = Join-Path $env:TEMP ("cubeide_ws_" + $ProjName + "_" + [guid]::NewGuid().ToString())
New-Item -ItemType Directory -Force -Path $Ws | Out-Null

# CubeIDE persists environment hashes even for headless builds. Preserve the
# caller's settings bytes when those generated hashes are the only changes.
# Substantive concurrent edits remain untouched and visible in Git.
$languageSettings = Join-Path $ProjectDir ".settings/language.settings.xml"
$binPath = Join-Path $ProjectDir (Join-Path $Config "$ProjName.bin")
$previousBinTime = if (Test-Path -LiteralPath $binPath -PathType Leaf) {
  [IO.File]::GetLastWriteTimeUtc($binPath)
}
$settingsBefore = $null
if (Test-Path -LiteralPath $languageSettings -PathType Leaf) {
  $settingsBefore = [System.IO.File]::ReadAllBytes($languageSettings)
}
Push-Location $CubeIde
try {
  & $headlessBuild -no-indexer -data $Ws -import $ProjectDir @profileOptions -cleanBuild "$ProjName/$Config"
  $exit = $LASTEXITCODE
} finally {
  Pop-Location
  if ($null -ne $settingsBefore -and (Test-Path -LiteralPath $languageSettings -PathType Leaf)) {
    $beforeText = [System.Text.Encoding]::UTF8.GetString($settingsBefore)
    $afterText = [System.IO.File]::ReadAllText($languageSettings)
    $beforeSemantic = [regex]::Replace($beforeText, 'env-hash="[^"]*"', 'env-hash=""').TrimEnd()
    $afterSemantic = [regex]::Replace($afterText, 'env-hash="[^"]*"', 'env-hash=""').TrimEnd()
    if ($beforeSemantic -ceq $afterSemantic) {
      [System.IO.File]::WriteAllBytes($languageSettings, $settingsBefore)
    }
  }
}

Write-Host "Headless build exit code: $exit"
if ($exit -ne 0) {
  throw "Headless firmware build failed with exit code $exit; artifact was not updated."
}

if (-not (Test-Path -LiteralPath $binPath -PathType Leaf)) {
  throw "Expected build output was not produced: $binPath"
}
$bin = Get-Item -LiteralPath $binPath
if ($bin.LastWriteTimeUtc -eq $previousBinTime) {
  throw "The clean build did not refresh $binPath. Artifact was not copied."
}

# Verify the linked profile. This also detects a CubeIDE invocation that ignored -D.
$imageBytes = [IO.File]::ReadAllBytes($bin.FullName)
if ($imageBytes.Length -gt 384KB) { throw "Image exceeds the 384 KiB application partition." }
if ($Config -eq "Debug") {
  $imageText = [Text.Encoding]::ASCII.GetString($imageBytes)
  if (!$imageText.Contains("fw_build_info") -or !$imageText.Contains("pressure_recovery_trace_custom") -or
      $imageText.Contains("pressure_sweep_summary_s2301") -ne $developer -or
      $imageText.Contains("[Perf] %u begin v=2 ") -or
      $imageText.Contains("[Perf] %u begin v=3 ") -or
      $imageText.Contains("[Perf] %u begin v=4 ") -or
      $imageText.Contains("[Perf] %u begin v=5 ") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u exit id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u request id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u read id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u reset id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u settle id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u outcome id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u vent id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u visit id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u reject id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u peaks pairs=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u peak %u id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("[Perf] %u end id=") -ne ($DiagnosticsProfile -eq "Pressure") -or
      $imageText.Contains("home_2104=1") -ne $reducedHome -or
      $imageText.Contains("limit_2104=1") -ne ($limitPrint -or $limitRefuel) -or
      $imageText.Contains("limit_2104=1;l_port=1") -ne $limitRefuel -or
      $imageText.Contains("limit_2104=1;l_port=0") -ne $limitPrint -or
      $imageText.Contains("pressure_session_probe") -ne ($developer -or $pressure)) {
    throw "Linked diagnostic profile mismatch. Artifact was not copied."
  }
}

if ($CheckMainStack) {
  & (Join-Path $PSScriptRoot '..\..\env\Scripts\python.exe') (Join-Path $PSScriptRoot 'check_firmware_resources.py') --main-stack-only $bin.FullName
  if ($LASTEXITCODE -ne 0) { throw "Linked main stack check failed. Artifact was not copied." }
}

New-Item -ItemType Directory -Force -Path $artifactDir | Out-Null

$artifactPath = Join-Path $artifactDir $ArtifactFileName
$staged = Join-Path $artifactDir ([guid]::NewGuid().ToString() + ".tmp")
try {
  [IO.File]::WriteAllBytes($staged, $imageBytes)
  $sha256 = [Security.Cryptography.SHA256]::Create()
  try { $digest = [BitConverter]::ToString($sha256.ComputeHash($imageBytes)).Replace("-", "") }
  finally { $sha256.Dispose() }
  if ([IO.File]::Exists($artifactPath)) {
    [IO.File]::Replace($staged, $artifactPath, [System.Management.Automation.Language.NullString]::Value)
  } else {
    [IO.File]::Move($staged, $artifactPath)
  }
} finally {
  if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) }
}
Write-Host "$DiagnosticsProfile ($Config): $($imageBytes.Length) bytes, SHA-256 $digest"
Write-Host "Build output: $($bin.FullName)"
Write-Host "Free application flash: $(384KB - $imageBytes.Length) bytes"
Write-Host "Artifact: $artifactPath"

exit $exit
