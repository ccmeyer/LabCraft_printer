[CmdletBinding()]
param(
  [ValidateSet("Preflight", "Cancel", "Launch", "Operator-Print", "Operator-Home")]
  [string]$Action = "Preflight",
  [ValidateSet("Hardware", "No-Hardware")]
  [string]$RuntimeMode = "Hardware",
  [ValidateSet("Normal", "Stale-Commit", "Mismatched-Artifact")]
  [string]$QualificationScenario = "Normal",
  [Parameter(Mandatory = $true)]
  [string]$PiHost,
  [string]$PiUser = "labcraft",
  [string]$SshIdentityFile = "",
  [string]$ProductionRepo = "/home/labcraft/LabCraft_printer",
  [string]$DevelopmentRepo = "/home/labcraft/LabCraft_printer-dev",
  [string]$SharedPython = "/home/labcraft/LabCraft_printer/env/bin/python",
  [string]$WorkflowConfig = "/home/labcraft/.config/LabCraft/development_workflow.json",
  [string]$FirmwareStatePath = "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/firmware-state.json",
  [string]$ReleasedTag = "v1.3.0-rc.8",
  [string]$RemoteSessionRoot = "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/hardware-sessions",
  [string]$OutputRoot = "verification_reports/development-workflow/hardware",
  [string]$Operator = $env:USERNAME,
  [string]$AttendedConfirmation = "",
  [string]$PrintSessionId = "",
  [string]$HomeSessionId = "",
  [string]$ExpiresUtc = "",
  [ValidateRange(30, 86400)]
  [int]$LaunchTimeoutSeconds = 1800,
  [switch]$Execute,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
if ($Action -in @("Operator-Print", "Operator-Home")) {
  $homeTest = $Action -eq "Operator-Home"
  if (($homeTest -and $PrintSessionId) -or (-not $homeTest -and $HomeSessionId)) {
    throw "Conflicting operator session IDs."
  }
  $sessionId = if ($homeTest) { $HomeSessionId } else { $PrintSessionId }
  if ($RuntimeMode -ne "Hardware" -or $QualificationScenario -ne "Normal" -or
      -not $sessionId -or (-not $DryRun -and (-not $Execute -or -not $ExpiresUtc)) -or
      ($Execute -and $DryRun) -or -not $PSBoundParameters.ContainsKey("OutputRoot") -or
      ($homeTest -and $WorkflowConfig -ne "/home/labcraft/.config/LabCraft/development_workflow.json") -or
      (-not $homeTest -and $WorkflowConfig -ne "/home/labcraft/.config/LabCraft/operator-print-fe439433.json") -or $ReleasedTag -ne "v1.3.1") {
    throw "Operator launch requires the campaign binding, external evidence, session ID, recovery release and a dated grant for execution."
  }
  $candidate = (git -C (Join-Path $PSScriptRoot "..") rev-parse HEAD)
  if ($LASTEXITCODE -ne 0) { throw "Cannot identify the candidate revision." }
  $options = @{
    PiHost = $PiHost; PiUser = $PiUser
    SshIdentityFile = $SshIdentityFile; Operator = $Operator; OutputRoot = $OutputRoot
    WorkflowConfig = $WorkflowConfig; ReleasedTag = $ReleasedTag; ProductionRepo = $ProductionRepo
    DevelopmentRepo = $DevelopmentRepo; SharedPython = $SharedPython; FirmwareStatePath = $FirmwareStatePath
    PilotMachineUuid = "29e9ecec-9fed-48e4-be7d-69d8e40bdea7"; PilotExpiresUtc = $ExpiresUtc
    CandidateCommit = @($candidate); BenchMode = $true; AttendedConfirmation = $AttendedConfirmation
    Execute = $Execute.IsPresent; DryRun = $DryRun.IsPresent
  }
  if ($homeTest) {
    $options.Action = "Attended-Home"
    $options.AttendedHomeId = $sessionId
  } else {
    $options.Action = "Attended-Print"
    $options.AttendedPrintId = $sessionId
  }
  & (Join-Path $PSScriptRoot "run_pi_development_firmware.ps1") @options
  exit $LASTEXITCODE
}
if ($PrintSessionId -or $HomeSessionId -or $ExpiresUtc) { throw "An operator session action is required." }
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$python = @(
  (Join-Path $repoRoot "env\Scripts\python.exe"),
  (Join-Path $repoRoot ".venv\Scripts\python.exe"),
  (Join-Path $repoRoot "venv\Scripts\python.exe")
) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if ([string]::IsNullOrWhiteSpace($python)) {
  throw "No repository-local Windows Python interpreter was found."
}
$arguments = @(
  "tools/pi_development_hardware.py",
  "--action", $Action.ToLowerInvariant(),
  "--runtime-mode", $RuntimeMode.ToLowerInvariant(),
  "--qualification-scenario", $QualificationScenario.ToLowerInvariant(),
  "--pi-host", $PiHost,
  "--pi-user", $PiUser,
  "--production-repo", $ProductionRepo,
  "--development-repo", $DevelopmentRepo,
  "--shared-python", $SharedPython,
  "--workflow-config", $WorkflowConfig,
  "--firmware-state-path", $FirmwareStatePath,
  "--released-tag", $ReleasedTag,
  "--remote-session-root", $RemoteSessionRoot,
  "--output-root", $OutputRoot,
  "--operator", $Operator,
  "--launch-timeout-seconds", $LaunchTimeoutSeconds
)
if (-not [string]::IsNullOrWhiteSpace($SshIdentityFile)) {
  $arguments += @("--ssh-identity-file", $SshIdentityFile)
}
if (-not [string]::IsNullOrWhiteSpace($AttendedConfirmation)) {
  $arguments += @("--attended-confirmation", $AttendedConfirmation)
}
if ($Execute.IsPresent) { $arguments += "--execute" }
if ($DryRun.IsPresent) { $arguments += "--dry-run" }

Push-Location $repoRoot
try {
  & $python @arguments
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
