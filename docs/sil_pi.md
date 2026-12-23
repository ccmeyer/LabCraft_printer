# Running software workflows on the Pi

Use the [SIL operator runbook](sil_virtual_workflow_operator_runbook.md#choosing-a-manual-lane) to choose a workflow.
Shared Pi access requires the applicable [development scope](pi_development.md).
Milestone results below describe the recorded revisions. They do not set current test requirements.
Run command examples from the repository root.

## Raspberry Pi Software-In-The-Loop

The target-Pi SIL lane runs the same real-UI workflow on Raspberry Pi CPU and
storage without exposing printer devices to the process. It does not launch
`FreeRTOS-interface/App.py`. The designated command uses the explicit
in-process simulator and additionally requires:

- 64-bit Raspberry Pi OS on a Raspberry Pi;
- the repository-local `venv`, `.venv`, or `env`;
- real PySide6/Qt and `psutil` from `requirements-pi.lock`;
- `bubblewrap`, `strace`, and `findmnt`; and
- at least 1 GiB free beneath the ignored
  `verification_reports/virtual_workflows/` root.

Install the two SIL-only system tools once:

```bash
sudo apt-get install -y bubblewrap strace
```

The wrapper fails closed if the sandbox cannot start. Bubblewrap presents a
private `/dev`, mounts the repository read-only after creating its private
`/tmp`, makes only the report root and temporary Qt directories writable, and
unshares the network. Rebinding the repository after the private `/tmp` mount
allows a disposable checkout below `/tmp` to remain visible without making it
writable. There is no unsandboxed Pi option. The output root remains on the
Pi's normal filesystem, so persistence measurements still exercise its real
storage.

If Bubblewrap reports that a repository or its Python launcher below `/tmp`
does not exist, confirm the checkout contains this read-only repository
rebind, the configured `RemoteRepo` is the intended disposable checkout, and
the repository-local `venv`, `.venv`, or `env` launcher works before starting
collection. Do not move the qualification checkout outside its approved
temporary root to bypass the failure.

Run preflight and the traced safety audit locally on the Pi:

```bash
bash scripts/pi/run_virtual_workflow_sil.sh preflight \
  --output-root verification_reports/virtual_workflows/pi-sil \
  --qt-platform offscreen \
  --output verification_reports/virtual_workflows/pi-sil/pi-safety/preflight.json

bash scripts/pi/run_virtual_workflow_sil.sh prove \
  --output-root verification_reports/virtual_workflows/pi-sil \
  --qt-platform offscreen \
  --preflight verification_reports/virtual_workflows/pi-sil/pi-safety/preflight.json \
  --output verification_reports/virtual_workflows/pi-sil/pi-safety/hardware_proof.json
```

The audit runs one accelerated scenario under `strace`. It fails if the
private-device process accesses UART/serial, GPIO, camera/video, I2C, or USB/DFU
paths. Its timings are safety evidence only and are never included in a
performance report set.

### Manual Pi SIL suites

The complete operator decision table, failure triage, source-freshness rules,
Pi authorization boundary, and non-destructive retention policy are maintained
in `docs/sil_virtual_workflow_operator_runbook.md`.

For pytest runs containing SIL session tests, use a unique `--basetemp` beneath
`$env:LOCALAPPDATA\Temp\LabCraft`; an in-repository basetemp is rejected by the
intentional session-root safety boundary.

Milestone 8 Slice 7 routes the registered `pi_primary` and `pi_stress` suites
through the same fresh-process aggregate contract used on Windows. Suite mode
still performs one preflight and one traced 96-well proof before execution; the
aggregate parent and every scenario child then remain inside the same
Bubblewrap private-device and network namespace. Pi capability selectors are
planning-only so they cannot launch the stress workload indirectly.

Preview the bounded primary run and exact replay without contacting a Pi:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\run_pi_virtual_workflow.ps1 `
  -PiHost pi-test `
  -Suite pi_primary `
  -Seed 1 `
  -SpeedMultiplier 100 `
  -ReplaySuite `
  -DryRun
```

After separately authorizing the target and confirming that its checkout
contains the exact source under test, remove `-DryRun` and use the approved host
and user. `-ReplaySuite` validates and executes the first aggregate's exact
allowlisted command, then retrieves one bundle containing both aggregates and
their shared proof:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <approved-host> `
  -PiUser <approved-user> `
  -Suite pi_primary `
  -Seed 1 `
  -SpeedMultiplier 100 `
  -ReplaySuite
```

Suite timeouts default to the manifest: 180 seconds for `pi_primary` and 1,800
seconds for `pi_stress`. A positive `-TimeoutSeconds` override is recorded in
the exact replay. The 384x10 lane requires the explicit `-Suite pi_stress`; it
is never implied by primary or capability execution.

Suite artifacts use `labcraft.pi_sil_artifact_bundle` v2 and remain beneath the
ignored `verification_reports/virtual_workflows/` tree locally and remotely.
The wrapper verifies the archive sidecar, every member hash and size, both
aggregate trees, all child report hashes, source identity, and proof/trace
linkage before reporting success. Suite mode never invokes cleanup. Retain a
failed run for diagnosis and use the separately bounded manifest cleanup command
only after explicit review.

The authorized Milestone 8 Slice 7 qualification on Raspberry Pi 5 passed the
`pi_primary` suite and its exact replay at seed 1 and 100x simulator speed. Each
fresh child completed 96/96 wells with all required assertions passing, zero
unexpected dialogs, zero queue starvation, and clean teardown. The retained
aggregate SHA-256 values are `25ec6c8389564041...` and `16799d1e19973d6a...`;
the locally validated two-aggregate bundle SHA-256 is `ecb9fccc83017583...`.
The remote evidence was intentionally retained and `pi_stress` was not run.
See
`docs/sil_interactive_simulation_milestone_8_slice_7_completion_record.md`
for exact paths, full hashes, safety identity, and the focused bootstrap fixes.

Milestone 8 final closeout requalified `pi_primary` after the final reusable
Qt-driver corrections. The fresh primary and its exact replay each passed
96/96 from commit `1e7efa86f95461a2865c075c717f06af06ae28cd` in a separate,
clean Pi worktree. Their aggregate SHA-256 values are
`c884a480054f31fff6d435e5cb0aae7efd9223d6525bff342ca9c2af1baa25f8`
and `228fd7aad64d28d03a93511cdd37791825737e70ccfddba11261c7c3293172a6`;
the validated 53-member bundle SHA-256 is
`785bcbbc8e6d6e34eff13c11fd7fcc4f20c1afa54b349d53810e89deae7b8ff0`.
No cleanup or `pi_stress` run occurred. The complete Windows/Pi evidence,
focused and full-suite results, source identities, and retained paths are in
`docs/sil_interactive_simulation_milestone_8_slice_8_completion_record.md`.

If suite selection fails before Qt starts, verify the suite name, evidence file
paths, source-tree identity, and Qt platform in preflight/proof. A completed
failing aggregate returns `2` and is still bundled; orchestration or evidence
validation failures return `3` and leave remote artifacts in place.

From Windows, the operator-light wrapper performs preflight, proof, one warm-up,
five measured runs, bundle retrieval, hash/path validation, and optional
same-Pi comparison:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <pi-host> `
  -HostLabel pi5-sil-primary-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 5 `
  -TimeoutSeconds 600
```

For the opt-in 384-well by 10-stock characterization, collect one measured
accelerated run and emit a standard one-report report set:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost 192.168.0.33 `
  -PiUser labcraft `
  -Scenario virtual_print_array_384x10_v1 `
  -HostLabel pi5-sil-384x10-v1 `
  -WarmupRuns 0 `
  -MeasuredRuns 1 `
  -SpeedMultiplier 100 `
  -TimeoutSeconds 1800
```

The safety proof remains the short, fixed 96-well workload. The stress run
uses the same fail-closed Bubblewrap lane and manifest/hash validation, but it
is not eligible to create or compare against the tracked 96-well baseline.
On the reviewed Pi 5, an accelerated run durably completed 3,791 of 3,840
stock/well entries in 20 minutes before an operator-enforced stop, so allow the
full 30-minute scenario timeout and expect roughly 20–25 minutes on comparable
storage. Speed acceleration does not shorten JSON serialization, `fsync`, or
atomic replacement. Always announce and poll this long opt-in command; do not
include it in routine validation.

Use `-PreflightOnly` or `-SafetyProofOnly` for setup diagnosis.
`-KeepRemoteArtifacts` retains the exact remote run directories; otherwise
only manifest-listed run roots are removed after local extraction and
validation. Failures always retain their evidence. The tool never installs
packages, updates the checkout, changes Pi configuration/groups, or starts the
production application.

A reviewed clean-host collection may create the candidate Pi baseline:

```powershell
.\tools\run_pi_virtual_workflow.ps1 `
  -PiHost <pi-host> `
  -HostLabel pi5-sil-primary-v1 `
  -WarmupRuns 1 `
  -MeasuredRuns 5 `
  -TimeoutSeconds 600 `
  -CreateCandidateBaseline `
  -BaselineDestination `
    tests\performance\baselines\virtual_print_array_96_v1_pi5_sil_primary_v1.json
```

The tracked Pi baseline was collected from clean commit `1f09d022b749` on a
Raspberry Pi 5 using NVMe/ext4, CPython 3.11.2, PySide6/Qt 6.7.1, offscreen Qt,
speed 1, and the documented 600-second timeout. It passed functionally with
acceptable primary noise and remains candidate maturity. Independent same-Pi
comparison crossed only absolute responsiveness warning rules; all relative
regression rules passed.

The UI repaint remediation candidate at clean commit `3ee0a1906eb7` passed a
new same-Pi 1+5 collection with acceptable noise. Against that tracked
pre-remediation baseline, median scheduling-lateness p95 improved from 176.665
to 68.824 ms, p99 from 251.777 to 118.722 ms, well-widget update p95 from
50.903 to 0.522 ms, and scenario duration from 28.518 to 18.925 seconds. Every
relative comparison rule passed. The candidate still warns because its
287.254 ms maximum event-loop gap exceeds the candidate policy's informational
250 ms budget; scheduling-lateness p99 now passes the 250 ms absolute rule.

Pi candidates may be compared only with the exact same Pi model, filesystem,
sandbox method, OS/CPU, Python, PySide/Qt, Qt platform, timing policy, timeout,
and host label. A Windows/Pi comparison is intentionally rejected as
incompatible.

Retrieved archives and extracted reports remain ignored. Each archive carries a
versioned manifest with SHA-256 and size evidence for every raw JSON report,
event timeline, screenshot, safety trace, and retained scenario file.
