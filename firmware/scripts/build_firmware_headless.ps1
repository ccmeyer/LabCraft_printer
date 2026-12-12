param(
  [string]$Config = "Debug",
  [string]$CubeIde = "C:\ST\STM32CubeIDE_1.18.1\STM32CubeIDE",
  [string]$ProjectDir = "",
  [string]$ArtifactFileName,
  [ValidateSet("Developer","Production","Socket6Pilot","Socket6DiagStop","Socket6YSweep","Driver1Y","DualX","ZProof","GantryUart","GantryStallGuard","GantryTiming","SixDriver")]
  [string]$DiagnosticsProfile = "Production",
  [string]$ProductionBuildDirectory = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$ProjName = "LabCraft_firmware"

$gantryTiming = $DiagnosticsProfile -eq "GantryTiming"
$sixDriver = $DiagnosticsProfile -eq "SixDriver"
$stallGuard = $sixDriver -or $gantryTiming -or $DiagnosticsProfile -eq "GantryStallGuard"
$nativeGantry = $stallGuard -or $DiagnosticsProfile -eq "GantryUart"
$dualX = $nativeGantry -or $DiagnosticsProfile -eq "DualX"
$zProof = $DiagnosticsProfile -eq "ZProof"
$driver1 = $dualX -or $zProof -or $DiagnosticsProfile -eq "Driver1Y"
$diagStop = $DiagnosticsProfile -eq "Socket6DiagStop"
$ySweep = $DiagnosticsProfile -eq "Socket6YSweep"
$socket6 = $ySweep -or $diagStop -or $DiagnosticsProfile -eq "Socket6Pilot"
$developer = $DiagnosticsProfile -ne "Production"
if (($socket6 -or $driver1) -and $Config -ne "Debug") { throw "Motor qualification profiles require Debug." }
if ($developer -and $ProductionBuildDirectory) {
  throw "ProductionBuildDirectory requires DiagnosticsProfile Production."
}
if (!$developer -and $Config -ne "Debug") {
  throw "The production diagnostic profile is qualified only with Debug settings."
}
if (-not $PSBoundParameters.ContainsKey("ArtifactFileName")) {
  $ArtifactFileName = if ($zProof) { "LabCraft_firmware_z_proof.bin" }
                      elseif ($gantryTiming) { "LabCraft_firmware_gantry_timing.bin" }
                      elseif ($sixDriver) { "LabCraft_firmware_six_driver.bin" }
                      elseif ($stallGuard) { "LabCraft_firmware_gantry_stallguard.bin" }
                      elseif ($nativeGantry) { "LabCraft_firmware_gantry_uart.bin" }
                      elseif ($dualX) { "LabCraft_firmware_dual_x.bin" }
                      elseif ($driver1) { "LabCraft_firmware_driver1_y.bin" }
                      elseif ($ySweep) { "LabCraft_firmware_socket6_y.bin" }
                      elseif ($diagStop) { "LabCraft_firmware_socket6_diag.bin" }
                      elseif ($socket6) { "LabCraft_firmware_socket6.bin" }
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
  # Qualify production motion with its normal SAFE inventory plus the fixed socket 6 selector.
  $diagnosticBase = if ($ySweep -or $driver1) { 1 } else { 0 }
  $profileOptions = @("-D", "LC_PRODUCTION_DIAGNOSTICS=$diagnosticBase")
  if ($driver1) { $profileOptions += @("-D", "LC_DRIVER1_Y=1") }
  if ($dualX) { $profileOptions += @("-D", "LC_DUAL_X=1") }
  if ($nativeGantry) { $profileOptions += @("-D", "LC_GANTRY_UART=1") }
  if ($sixDriver) { $profileOptions += @("-D", "LC_SIX_DRIVER_UART=1") }
  if ($stallGuard) { $profileOptions += @("-D", "LC_GANTRY_STALLGUARD=1") }
  if ($gantryTiming) { $profileOptions += @("-D", "LC_GANTRY_TIMING=1") }
  if ($zProof) { $profileOptions += @("-D", "LC_Z_PROOF=1") }
  if ($socket6) { $profileOptions += @("-D", "LC_SOCKET6_PILOT=1") }
  if ($ySweep) { $profileOptions += @("-D", "LC_SOCKET6_Y_SWEEP=1") }
  if ($diagStop) { $profileOptions += @("-D", "LC_SOCKET6_DIAG_STOP=1") }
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
      $imageText.Contains("pressure_sweep_summary_s2301") -ne ($developer -and !$ySweep -and !$driver1) -or
      $imageText.Contains("[Driver1Y] setup=") -ne $driver1 -or
      $imageText.Contains("dual_x_driver_checkout") -ne ($dualX -and !$stallGuard) -or
      $imageText.Contains("uart6=1") -ne $sixDriver -or
      $imageText.Contains("stage=uart6_ready") -ne $sixDriver -or
      ($sixDriver -and (!$imageText.Contains("stage=uart6_idle") -or !$imageText.Contains("pressure_session_ready") -or
                       !$imageText.Contains("service_motion_ready") -or $imageText.Contains("[Driver1Y] shared2208=") -or
                       $imageText.Contains("tmc2208_production_mres3_config"))) -or
      $imageText.Contains("sg_xyz=1") -ne $stallGuard -or
      $imageText.Contains("sg_timing=1") -ne $gantryTiming -or
      $imageText.Contains("xy_step_phase") -ne $gantryTiming -or
      $imageText.Contains("[GantryUART] motion") -ne $nativeGantry -or
      $imageText.Contains("z_driver_checkout") -ne $zProof -or
      $imageText.Contains("socket6_y_search_move") -ne $ySweep -or
      $imageText.Contains("socket6_y_foam") -ne $ySweep -or
      $imageText.Contains("socket6_tmc2209_config") -ne $socket6) {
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
Write-Host "$DiagnosticsProfile ($Config): $($imageBytes.Length) bytes, SHA-256 $digest"
Write-Host "Build output: $($bin.FullName)"
Write-Host "Artifact: $artifactPath"

exit $exit
