param(
  [string]$Config = "Debug",
  [string]$CubeIde = "C:\ST\STM32CubeIDE_1.18.1\STM32CubeIDE",
  [string]$ProjectDir = "",
  [string]$ArtifactFileName,
  [ValidateSet("Native2209","Legacy2208")]
  [string]$HardwareProfile = "Native2209",
  [ValidateSet("Developer","Production","GantryTiming","GantryHome","SixDriver")]
  [string]$DiagnosticsProfile = "Production",
  [string]$ProductionBuildDirectory = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjName = "LabCraft_firmware"

$homeRepeat = $DiagnosticsProfile -eq "GantryHome"
$gantryTiming = $homeRepeat -or $DiagnosticsProfile -eq "GantryTiming"
$leased = $gantryTiming -or $DiagnosticsProfile -eq "SixDriver"
$native = $HardwareProfile -eq "Native2209"
$developer = $DiagnosticsProfile -ne "Production" -or !$native
if ($leased -and !$native) { throw "Qualification requires the six native TMC2209 ports." }
if ($Config -ne "Debug" -and ($native -or $leased)) { throw "Native motor profiles require Debug." }
if ($developer -and $ProductionBuildDirectory) {
  throw "ProductionBuildDirectory requires DiagnosticsProfile Production."
}
if ($DiagnosticsProfile -eq "Production" -and $Config -ne "Debug") {
  throw "The production diagnostic profile is qualified only with Debug settings."
}
if (-not $PSBoundParameters.ContainsKey("ArtifactFileName")) {
  $ArtifactFileName = if (!$native) { "LabCraft_firmware_legacy2208_$DiagnosticsProfile.bin" }
                      elseif ($homeRepeat) { "LabCraft_firmware_gantry_home.bin" }
                      elseif ($gantryTiming) { "LabCraft_firmware_gantry_timing.bin" }
                      elseif ($leased) { "LabCraft_firmware_six_driver.bin" }
                      elseif ($developer) { "LabCraft_firmware_developer.bin" }
                      elseif ($ProductionBuildDirectory) { "LabCraft_firmware_production.bin" }
                      else { "LabCraft_firmware.bin" }
}
if (($developer -or $ProductionBuildDirectory) -and $ArtifactFileName -ieq "LabCraft_firmware.bin") {
  throw "The integration artifact filename is reserved for the default Production build."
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
if ($developer) {
  # CubeIDE's -D rewrites .cproject metadata. Apply it only to disposable inputs.
  $diagnosticBase = [int]($DiagnosticsProfile -ne "Developer")
  $profileOptions = @("-D", "LC_PRODUCTION_DIAGNOSTICS=$diagnosticBase",
                      "-D", "LC_SIX_DRIVER_UART=$([int]$native)",
                      "-D", "LC_LEASED_DRIVERS=$([int]$leased)")
  if ($homeRepeat) { $profileOptions += @("-D", "LC_XY_HOME_REPEAT=1") }
  if ($gantryTiming) { $profileOptions += @("-D", "LC_GANTRY_TIMING=1") }
  $buildDirectory = Join-Path $env:TEMP ("labcraft_developer_" + [guid]::NewGuid())
  $artifactDir = Join-Path $artifactDir "developer"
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
if ($Config -eq "Debug") {
  $imageText = [Text.Encoding]::ASCII.GetString($imageBytes)
  if (!$imageText.Contains("fw_build_info") -or !$imageText.Contains("pressure_recovery_trace_custom") -or
      $imageText.Contains("pressure_sweep_summary_s2301") -ne ($DiagnosticsProfile -eq "Developer") -or
      $imageText.Contains("uart6=1") -ne $native -or
      $imageText.Contains("[MotorGuard] application ready") -ne ($native -and !$leased) -or
      $imageText.Contains("[MotorGuard] setup=") -ne $native -or
      $imageText.Contains("sg_xyz=1") -ne $native -or
      $imageText.Contains("sg_timing=1") -ne $gantryTiming -or
      $imageText.Contains("xy_home_probe") -ne $homeRepeat -or
      $imageText.Contains("xy_step_phase") -ne ($gantryTiming -and !$homeRepeat) -or
      ($native -and ($imageText.Contains("tmc2208_production_mres3_config") -or
                     !$imageText.Contains("stage=uart6_ready") -or !$imageText.Contains("stage=uart6_idle"))) -or
      ($leased -and !$imageText.Contains("service_motion_ready")) -or
      ($leased -and !$gantryTiming -and !$imageText.Contains("pressure_session_ready")) -or
      $imageText.Contains("socket6_tmc2209_config") -or $imageText.Contains("[XSearch]")) {
    throw "Linked diagnostic profile mismatch. Artifact was not copied."
  }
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
Write-Host "$HardwareProfile $DiagnosticsProfile ($Config): $($imageBytes.Length) bytes, SHA-256 $digest"
Write-Host "Build output: $($bin.FullName)"
Write-Host "Artifact: $artifactPath"

exit $exit
