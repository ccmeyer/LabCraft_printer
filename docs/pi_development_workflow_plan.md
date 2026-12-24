# Pi Development Worktree and Qualification Workflow

Status: `attended_campaign_complete`

Prepared: 2026-08-21

Current implementation target: complete; Slices 1-7 and the bounded attended
hardware-capable launch are verified

## Purpose

This is the live implementation and qualification plan for running arbitrary
development commits on LC-001 without moving or modifying the protected
production checkout. It covers the Windows wrapper, the linked Pi development
worktree, the shared read-only Python environment, explicit development
machine-data binding, later firmware HIL integration, and safe restoration to
a released firmware state.

For offline recovery checks, preserve the original experiment directory,
including any staged dispense conflict. Follow the
[checkpoint compatibility rules](execution_plan_v1.md) before reopening it
on a different revision. Restoring firmware or resetting the connection
cannot resolve uncertain well counts.

The opt-in realistic stock-optimizer qualification uses this same no-hardware
workflow. After exact-revision Status -> Sync -> Validate, run
`tools/benchmark_optimizer_async.py --suite all` with an explicit external
`--fixture-root` and unique external `--output`. README documents the fixture
manifest and selectors. Use bytecode-disabled execution and the shared
interpreter read-only. The harness supervises only its owned Qt child process,
records completed trials incrementally, and reports failed correctness,
input-coverage, or responsiveness gates as qualification blockers. Finish with
the wrapper offscreen smoke lane and final read-only Status, preserving
production/data/environment/firmware evidence and confirming process cleanup.
This lane adds no hardware authority and changes no wrapper binding or recovery
rules. Its exact-revision measurements and blockers are stored externally.

The bounded optimizer memory lane uses `tools/benchmark_optimizer_memory.py`
under the same validated no-hardware workflow. It retains one Qt application and
worker through repeated real/dense imports, recalculation, cancellation and
editor close/reopen cycles. The default campaign has two warm-up and six measured
rounds, a 30-minute limit, external OS memory sampling and an available-memory
floor of max(256 MiB, 10% of physical RAM). It does not tune GC or change optimizer
behavior. README specifies the growth-screen thresholds and their limits; a
stable bounded run does not prove absence of every memory leak. Evidence stays
outside worktrees, and completion requires owned-process cleanup and final
production/data/environment/firmware comparisons. No shared packages are added.

Update this document whenever a slice begins, implementation decisions change,
unexpected findings appear, validation is run, or a slice is completed. A
slice is not verified until its implementation commit and exact validation
evidence are recorded here.

## Status definitions

- `planned`: scope and exit criteria are defined; implementation has not begun.
- `in_progress`: implementation or validation is active.
- `implementation_complete`: code is committed, but a required gate remains.
- `verified`: every exit criterion and required validation gate passed.
- `blocked`: progress requires user input, additional authority, or an external
  state change.
- `deferred`: removed from the current target with a recorded reason.

## Slice status

| Slice | Scope | Status | Implementation | Validation |
| --- | --- | --- | --- | --- |
| 1 | Read-only Windows/Pi status and preflight | `verified` | `e58129b3` | 24 focused and 5,485 full-suite tests; clean/pushed Pi Preflight and exact read-only invariance passed |
| 2 | Create and synchronize the Pi development worktree | `verified` | `4bef5790` | 32 focused tests; Pi create, idempotent reuse, unregistered-path refusal, and protected invariance passed |
| 3 | Bind the shared interpreter and development machine data | `verified` | `733f9e77`, `fd2fc5e4`, `6756b5a0` | 45 focused tests; Pi create/reuse/path-free validation, dependency/environment/data invariance passed |
| 4 | Launch and qualify the no-hardware development app | `verified` | `c9ed2fda`, `eb4d8fcd` | 72 focused and 5,522 full-suite tests; exact-commit offscreen/visible no-hardware Pi launches and protected invariance passed |
| 5 | Build, flash, and qualify committed development firmware | `verified` | `3719838c`, `816e0e70` | 74 post-commit focused tests; 461 firmware host tests; headless build; exact Pi development SAFE -> rc.5 restore SAFE and protected invariance passed |
| 6 | Launch an attended real-hardware development session | `verified` | `1eedc1e8`, `45453212`, `bdd86711`, `ebd61ce7` | 37 focused tests plus 18 display-correction tests; all refusal/cancel paths and the corrected attended visible launch passed with invariants and no activity |
| 7 | Track and restore released firmware state | `verified` | `e30673a0` | 111 focused tests; 461 firmware host tests; headless build; exact development/released SAFE roundtrip and idempotent released restore passed |
| 8 | Complete the end-to-end workflow qualification and runbook | `planned` | Not started | Not run |

## Current verified baseline

The following state was observed read-only on 2026-08-21. Implementation must
reinspect it rather than assuming that it remains unchanged.

- Windows repository: branch `main`, commit
  `45071568d7112b5246a19960545fc82c4ad16ffb`, clean and synchronized with
  `origin/main`.
- Pi: `labcraft@192.168.0.33` using
  `verification_reports/pi_sil_codex_network_ed25519` from the Windows
  checkout.
- Protected Pi worktree: `/home/labcraft/LabCraft_printer`, branch
  `protected-update-rc5`, commit
  `34841fe0c9f54c6e1c1ceaad2b797ab661084430`, clean.
- Intended persistent development worktree:
  `/home/labcraft/LabCraft_printer-dev`; it does not yet exist.
- Retained qualification worktrees exist at
  `/home/labcraft/LabCraft_printer-m8s8-sil-1e7efa8` and
  `/tmp/labcraft-m4-corrected.thNIP1/second-checkout`. They are out of scope
  and must not be removed or reused by this workflow.
- Shared interpreter:
  `/home/labcraft/LabCraft_printer/env/bin/python`, Python 3.11.2.
- Existing development machine-data store:
  `/home/labcraft/.local/share/LabCraft/LabCraft Printer/development/main-65ba38df-machine-data`.
- No production or development LabCraft application process was running.

## Architecture and call paths

### Application development

```text
Windows tools/run_pi_development.ps1
  -> Windows repository Python
  -> tools/pi_development_workflow.py
  -> SSH to the Pi
  -> /home/labcraft/LabCraft_printer-dev at an exact commit
  -> /home/labcraft/LabCraft_printer/env/bin/python (read-only dependencies)
  -> development tools/run_development_app.py
  -> explicit LABCRAFT_MACHINE_DATA_ROOT and development mode
  -> development FreeRTOS-interface/App.py
  -> machine-data bootstrap
  -> ApplicationComposition.development_dependencies()
  -> Controller / Model / View
  -> SimulatedMachine for Slices 1-4
```

### Firmware development, beginning in Slice 5

```text
Windows wrapper
  -> local firmware unit tests and STM32CubeIDE build
  -> committed firmware/artifacts/LabCraft_firmware.bin
  -> exact Pi development commit and binary hash
  -> firmware/hil/flash_and_test.sh
  -> dfu_update.py
  -> STM32
  -> firmware self-test or qualification
  -> report downloaded and bound to commit plus binary hash
```

## Safety and isolation invariants

1. `/home/labcraft/LabCraft_printer` remains the protected released checkout.
   Development synchronization never switches its branch, moves its HEAD,
   changes its index, or writes tracked or untracked files into it.
2. `/home/labcraft/LabCraft_printer-dev` is the only persistent code worktree
   managed by this workflow. It uses a detached exact commit for qualification.
3. Windows remains the source of development commits. The Pi workflow does not
   create commits.
4. The shared production virtual environment is read-only. Development may
   execute its interpreter but may not install, remove, or update packages in
   it.
5. Reuse of the shared interpreter is allowed only when the production and
   development dependency declarations match and the environment passes its
   integrity checks.
6. Development launch always passes an explicit, validated external
   development machine-data root. It never falls back to production data or a
   checkout-local `local/` directory.
7. Slices 1-4 cannot construct or access serial, cameras, GPIO, the balance,
   physical motion, pressure hardware, firmware/DFU, or the application
   updater.
8. A dirty or ambiguous worktree is a stop condition. Automation never runs
   `git reset --hard`, `git clean`, or an automatic deletion to recover it.
9. Reports, logs, session files, and future HIL staging stay outside tracked
   worktree paths or beneath existing ignored report roots.

Keep mid-run calibration fixtures in the isolated development store. A
version 2 execution plan requires a compatible reader. Validate update and
rollback refusal in [isolated release tests](release_process.md) with the
development launcher’s updater block left in place.
10. Checking out a firmware binary does not flash it. Firmware flashing starts
    only in Slice 5 with separate attended authorization and rollback.
11. No release metadata, release tag, `main`, `stable`, device protocol,
    firmware behavior, motion behavior, or pressure behavior is changed by
    Slices 1-4.

## Slice 1 - Read-only status and preflight

Status: `verified`

### Objective

Add a Windows entry point that inventories the Windows checkout and Pi,
classifies readiness for Slice 2, and writes local evidence without modifying
either machine.

### Public interface

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
  -Action Status `
  -PiHost 192.168.0.33 `
  -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519
```

Parameters:

- `-Action Status|Preflight`, default `Status`.
- Mandatory `-PiHost`; accept a hostname/IP or `user@host`.
- `-PiUser`, default `labcraft`.
- Optional `-SshIdentityFile`.
- `-ProductionRepo`, default `/home/labcraft/LabCraft_printer`.
- `-DevelopmentRepo`, default `/home/labcraft/LabCraft_printer-dev`.
- `-SharedPython`, default
  `/home/labcraft/LabCraft_printer/env/bin/python`.
- Optional `-DevelopmentMachineDataRoot`. When omitted, Slice 1 may discover
  candidates for reporting but cannot persist or launch one.
- `-OutputRoot`, default
  `verification_reports/development-workflow/status`.
- `-DryRun`, which prints sanitized planned commands, performs no SSH call,
  and writes no report.

Exit behavior:

- `Status` returns 0 after complete collection even if blockers are reported.
- `Preflight` returns 0 when ready for Slice 2 and 2 for policy blockers.
- Local Git, tooling, SSH, remote collection, or malformed-output failures
  return 1.

### Implementation

1. Add a thin PowerShell wrapper that resolves
   `env\Scripts\python.exe`, validates OpenSSH and the optional identity,
   preserves host-key checking, uses `BatchMode=yes`, and propagates the Python
   core's exit code.
2. Add a Python orchestration core. Keep Git inspection, classification, JSON
   serialization, and human output in pure functions behind one injectable
   subprocess boundary.
3. Resolve the Windows HEAD, branch, upstream, ahead/behind counts, clean
   state, origin, and whether HEAD is reachable through its upstream.
4. Execute one read-only Pi collector with `ssh ... python3 -`. Pass its
   configuration as encoded JSON and source through stdin so no collector file
   is written on the Pi and shell interpolation is avoided.
5. Inspect Pi worktrees, production status, intended development path,
   additional worktrees, shared Python, relevant application processes, and
   development-store marker/pointer evidence.
6. Write an atomic JSON report under
   `verification_reports/development-workflow/status/<timestamp>_<short-head>/status.json`
   and print a concise human summary.

Planned files:

- `tools/run_pi_development.ps1`
- `tools/pi_development_workflow.py`
- `tests/test_pi_development_workflow.py`
- this live document and `README.md`

### Status schema

Schema name: `labcraft.pi_development_status`

Schema version: 1

The report contains:

- Collection ID, UTC timestamp, action, `ready|warning|blocked`, warnings, and
  blockers.
- Local root, branch, HEAD, upstream, ahead/behind counts, clean state, origin,
  and pushed/reachable state.
- Pi hostname and SSH target, excluding identity-file contents and full key
  paths.
- Production worktree path, HEAD, branch/detached state, validity, and clean
  state.
- Intended development-worktree state:
  `absent|registered_clean|registered_dirty|unregistered_path|invalid`.
- Other worktrees as informational entries.
- Shared-interpreter path, existence, executable state, and version.
- Relevant LabCraft processes.
- Development-store selection source
  `explicit|single_candidate|none|ambiguous`, marker/pointer validity, store
  ID, machine ID, and path separation.

### Readiness classification

Block `Preflight` for:

- Dirty or detached Windows HEAD.
- Missing upstream or a local HEAD not yet reachable from that upstream.
- Missing/invalid/dirty production checkout.
- Unsafe intended development path, dirty registered development worktree, or
  an existing unregistered path at the target.
- Running production, development, updater, or workflow application process.
- Missing or non-executable shared Python.
- Missing, malformed, ambiguous, or unsafe development machine-data evidence.

Do not block for:

- The intended development worktree being absent before Slice 2.
- Additional retained worktrees; report them as warnings.
- A local branch behind its upstream when its exact HEAD is already pushed;
  report it as a warning.

### Tests and qualification

- Unit-test every readiness classification and report schema field.
- Test PowerShell argument forwarding, `user@host`, identity validation,
  `BatchMode`, quoting, dry-run behavior, and exit-code propagation.
- Test fake-SSH success with benign stderr, nonzero failure, malformed JSON,
  and absence of secret material in reports.
- Run `tests/test_pi_development_workflow.py`, then the complete default Python
  suite.
- On the Pi, hash/capture production HEAD/status, worktree registration,
  machine-data marker/pointer, interpreter, and process state before and after
  `Status` and `Preflight`; require exact invariance.
- No hardware authorization is required because Slice 1 is read-only.

### Implementation record

Implemented and published in `e58129b3` on
`feature/pi-development-workflow`. The implementation adds the thin PowerShell wrapper, Python
status/preflight core, stdin-only remote collector, atomic ignored reports,
failure-path tests, and README usage.

### Validation record

- `env\\Scripts\\python.exe -m pytest -q tests\\test_pi_development_workflow.py`:
  24 passed in 3.59 seconds after the completion audit added absolute/disjoint
  remote-path and missing-OpenSSH coverage.
- `env\\Scripts\\python.exe -m pytest -q`: 5,485 passed, 156 skipped, 605
  warnings in 356.06 seconds.
- A live read-only `Status` collection correctly identified LC-001, the clean
  protected rc.5 worktree, absent development worktree, two preserved retained
  worktrees, Python 3.11.2, and the authorized development store. It correctly
  blocked the initial uncommitted/no-upstream candidate.
- Clean/published `Preflight` at `e58129b3` exited 0. Evidence:
  `verification_reports/development-workflow/status/20260821T151655634251Z_e58129b345a0/status.json`.
  It reported only the expected absent-development-worktree and two retained
  worktree warnings.
- The canonical SHA-256 of the complete Pi section matched before and after
  publication/Preflight:
  `bfc6596e7b2ab6bfec037c8fcae7cebb3ed07d62106ee713bd8873dcccfe629a`.
  Production remained clean at `34841fe0`, no application process appeared,
  Python remained 3.11.2, and the LC-001 development store ID remained
  `be5f7305-9046-4d62-8f7a-4e493859fc80`.

## Slice 2 - Development worktree creation and synchronization

Status: `verified`

### Objective

Add an explicit `Sync` action that creates or reuses only
`/home/labcraft/LabCraft_printer-dev` and selects the exact pushed Windows
commit without modifying the production checkout.

### Required behavior

- Reuse Slice 1 preflight and require a clean, pushed Windows commit.
- Create the target with `git worktree add --detach` only when the path is
  absent and Git does not already register it.
- On reuse, require a clean registered worktree before selecting the requested
  detached commit.
- Fetch only through the shared Pi repository and verify the requested full
  hash exists before changing the development worktree.
- Capture production HEAD/status before synchronization and prove they are
  unchanged afterward.
- Keep reports outside both worktrees.
- Fail closed for stale registration, an unexpected existing path, dirty
  files, an active application, missing remote commit, or mismatched final
  HEAD.

### Exit criteria

- First creation and repeated synchronization are idempotent.
- Moving between two pushed development commits changes only the development
  worktree.
- Dirty, unpublished, missing, and ambiguous cases are automatically tested.
- Pi qualification proves the protected worktree, retained worktrees,
  machine data, and shared environment remain unchanged.

### Implementation record

Implemented and published in `4bef5790`. `Sync` reuses Slice 1 readiness, fetches the exact upstream
branch into shared Git metadata, creates or retargets only the clean detached
development worktree, and proves protected Pi invariants before reporting
success.

### Validation record

- `env\\Scripts\\python.exe -m pytest -q tests\\test_pi_development_workflow.py`:
  32 passed in 3.92 seconds.
- Per the operator's 2026-08-21 validation-policy update, the in-progress full
  suite was stopped and complete regression is deferred to final Slice 4
  validation.
- First-create evidence:
  `verification_reports/development-workflow/status/20260821T152545384794Z_4bef5790e5af/status.json`.
  It created `/home/labcraft/LabCraft_printer-dev` detached at exact commit
  `4bef5790e5af816b21dd47b657977ee464e2c677`.
- Idempotent reuse evidence:
  `verification_reports/development-workflow/status/20260821T152558118430Z_4bef5790e5af/status.json`.
  It reported `unchanged` at the same commit.
- Both successful Sync runs recorded equal pre/post protected invariant hash
  `53a406659b9fe422227289e2f6f4c1fd8397a7435176135cf8ec9fd451dd0fe7`.
- A non-mutating Sync attempt using existing unregistered `/tmp` failed closed
  with `development_worktree_unsafe`; subsequent intended-path Preflight passed
  in `20260821T152645686823Z_4bef5790e5af/status.json`.
- Production remained clean at `34841fe0`; both retained worktrees, Python
  3.11.2, no-process state, and development store ID
  `be5f7305-9046-4d62-8f7a-4e493859fc80` were preserved.

## Slice 3 - Shared runtime and development-data binding

Status: `verified`

### Objective

Validate and reuse the existing production virtual environment without
mutating it, and persist an explicit external development-store selection for
all later development launches.

### Required behavior

- Add `Configure` and `Validate` workflow actions, or equivalent explicit
  sub-actions, without changing `Status`/`Preflight` compatibility.
- Compare dependency declaration hashes between the protected production
  commit and selected development commit. Refuse shared-environment reuse when
  they differ.
- Run the shared interpreter's version check, `pip check`, and bounded imports
  without installing or updating anything.
- Store only workflow paths/identifiers in an atomic external configuration at
  `/home/labcraft/.config/LabCraft/development_workflow.json`.
- Validate `development_store.json`, the active pointer, machine identity,
  disjoint paths, and the existing development-store source evidence.
- Always invoke `tools/run_development_app.py` with the explicit validated
  `--machine-data-root`; never export a persistent shell variable or call the
  development `App.py` directly.
- Reject production data, checkout-local data, missing markers, multiple
  candidates, dependency mismatch, or shared-environment drift.

### Implementation

Call path:

```text
Windows run_pi_development.ps1 Configure|Validate
  -> pi_development_workflow.py local and Pi preflight
  -> exact detached development commit
  -> tracked dependency-manifest comparison
  -> shared production Python read-only checks
  -> development-store marker, active pointer, and identity checks
  -> atomic external workflow configuration
  -> postflight and protected-invariant comparison
```

1. Extend the wrapper and Python CLI with explicit `Configure` and `Validate`
   actions, workflow-config path, operator identity, and sanitized dry-run
   output.
2. Extend read-only Pi collection to inspect the external configuration and use
   its exact store path after configuration; never silently fall back when an
   existing configuration is invalid.
3. Require a clean detached development worktree at the exact clean/pushed
   Windows commit and no relevant application or hardware workflow process.
4. Compare the complete tracked root dependency-file inventory and SHA-256
   evidence between production and development before sharing the interpreter.
5. Run version, `pip check`, bounded imports, and installed-distribution
   fingerprints without invoking any install/update/remove operation.
6. Revalidate the store marker provenance, authorized active pointer, matching
   machine identity, UUIDs, hashes, and path separation at the write boundary.
7. Atomically create the external schema-v1 binding, refuse to overwrite a
   differing or invalid binding, and prove production/data/environment
   invariants in local JSON evidence.

Planned files:

- `tools/run_pi_development.ps1`
- `tools/pi_development_workflow.py`
- `tests/test_pi_development_workflow.py`
- this live document and `README.md`

### Exit criteria

- Same-dependency development commits reuse
  `/home/labcraft/LabCraft_printer/env/bin/python` read-only.
- Dependency changes fail with a clear instruction that a later dedicated
  environment workflow is required.
- Reopening the workflow selects the same explicit development store without
  discovery or fallback.
- Pi qualification proves no package, production data, or production checkout
  change.

### Implementation record

Implementation commit `733f9e77` exposed a Pi-only virtual-environment symlink
defect during qualification: resolving `env/bin/python` to `/usr/bin/python3.11`
lost the venv package context. The correction preserves the absolute lexical
venv path in `fd2fc5e4` while retaining resolved-path checks for code and data.
Commit `6756b5a0` adds direct content fingerprints for the complete production
source and development data trees, making data invariance direct. Configure and
Validate now bind the shared venv and one external LC-001 development store
without fallback or package mutation.

### Validation record

- `env\\Scripts\\python.exe -m pytest -q --basetemp verification_reports\\development-workflow\\pytest-temp\\slice3-tree-evidence-20260821-01 tests\\test_pi_development_workflow.py`:
  45 passed in 1.48 seconds.
- The complete default suite remains deferred to final Slice 4 validation per
  the operator's 2026-08-21 direction.
- Initial Configure evidence:
  `verification_reports/development-workflow/status/20260821T154234736074Z_733f9e77cb6e/status.json`.
  It failed before writing configuration because the venv interpreter symlink
  had been resolved to the system interpreter and PySide6 was unavailable.
- Read-only post-failure evidence:
  `20260821T154357969595Z_733f9e77cb6e/status.json`. It proved the external
  configuration remained absent, production remained clean at `34841fe0`, and
  the intended lexical venv path remained available.
- Corrected external-binding creation:
  `20260821T154500724544Z_fd2fc5e4bce4/status.json`. It recorded action
  `created`, matching protected pre/post hash
  `a1277ae068c88fbc4091e86dd40e9ac4296e3735ee7baf1ff2150b7a6fa439d7`,
  Python 3.11.2, `pip check` success, required imports, and equal before/after
  environment fingerprint
  `8821c025a91b16710c92c2224516be791553b08064e8ca9c34225db8ad4dab6a`
  across 311 distributions.
- Path-free `Validate` and idempotent `Configure` passed in
  `20260821T154513555804Z_fd2fc5e4bce4/status.json` and
  `20260821T154527950330Z_fd2fc5e4bce4/status.json`; selection source was
  `configured` without supplying a machine-data root, and the repeated
  Configure action was `unchanged`.
- Final exact-commit Sync and Validate evidence:
  `20260821T154811189188Z_6756b5a099d2/status.json` and
  `20260821T154823375283Z_6756b5a099d2/status.json`. Sync pre/post hash matched
  at `a224373b55fa736975e86e50e6b7801a6a31146c2bbf1461c3c98d680e4e86e0`;
  Validate pre/post hash matched at
  `8271bac9a60af0221253cbf7e697769a7fe0371299eca3ba613d05bef516df31`.
  The production tree remained 66 files at
  `7b168d3c442618c31f0f880b15a093a1f59b9c02deeb2ed025dc681ba933e3bf`
  and the development tree remained 58 files at
  `106baab78923f31026ad9c1c797e1f1ea9a3ffafd7cb384deec1ddc1169a35a6`.
- The external configuration is a mode-600 file owned by `labcraft`, SHA-256
  `35541800b8b15f5d38d3336f397e6996017e44b71c2c1b24e554a0b8ffddf9d7`.
  Production remained clean at `34841fe0`, development was clean/detached at
  `6756b5a0`, both retained worktrees were preserved, and no relevant process
  was running.

## Slice 4 - No-hardware development launch

Status: `verified`

### Objective

Provide the normal Windows-to-Pi development launch using the exact synced
commit, shared interpreter, explicit development data, and simulated machine.

### Required behavior

- Add `Launch` with no-hardware mode as the only supported Slice 4 launch.
- Re-run worktree, dependency, interpreter, data, and process preflight before
  every launch.
- Start the development `tools/run_development_app.py`, not `App.py` directly,
  and preserve the existing persistent development banner.
- Capture the local/Pi commit, production baseline, interpreter, store ID,
  process ID, session evidence path, logs, start/end time, and exit code.
- Provide reliable clean close/teardown behavior without terminating unrelated
  processes.
- Prove serial, cameras, GPIO, balance, firmware/DFU, updater, motion, and
  pressure factories remain blocked and that failure cannot fall back to real
  hardware.
- Do not add or expose an attended hardware switch in this slice.

### Implementation

Call path:

```text
Windows run_pi_development.ps1 Launch
  -> pi_development_workflow.py exact-commit and Slice 3 validation
  -> traced Pi launch supervisor
  -> shared production venv (lexical path, read-only packages)
  -> development worktree tools/run_development_app.py
  -> explicit development machine-data root and hardware-disabled environment
  -> development App.py / authorized bootstrap
  -> development_dependencies(..., hardware_enabled=False)
  -> SimulatedMachine / blocked peripheral factories / updater-disabled UI
  -> clean close, runtime receipt, trace proof, and protected postflight
```

1. Add `Launch` with `Visible|Offscreen` launch modes and bounded timeout/
   auto-close controls; expose no hardware-enable parameter.
2. Reuse Slice 3 validation and require the persisted binding, exact clean
   commits, valid dependency/runtime/store evidence, and no relevant process.
3. Isolate Qt data/config/cache under the development store, report the child
   process, and support development-only qualification auto-close.
4. Assert `SimulatedMachine`, hardware-disabled, and updater-disabled state
   before showing the UI; write structured runtime evidence linked to the
   development-session receipt.
5. Supervise the exact development launcher, preserving external logs, PIDs,
   timestamps, exit status, receipt hashes, and cleanup limited to its own
   process group.
6. Run offscreen qualification in a no-network Bubblewrap sandbox with private
   `/dev`, read-only host root, explicit writable development/session roots,
   and `strace`; trace visible launches without granting hardware mode.
7. Reject forbidden serial, GPIO, camera, I2C, USB/DFU, updater, motion, or
   pressure access and allow only declared development-session/runtime writes.
8. Run focused tests, exact-commit offscreen and visible Pi qualification, then
   the deferred complete default Python suite as the final Slices 1-4 gate.

Planned files:

- `tools/pi_development_workflow.py`
- `tools/run_pi_development.ps1`
- `tools/run_development_app.py`
- `FreeRTOS-interface/App.py`
- `FreeRTOS-interface/MachineDataDevelopment.py`
- `tests/test_pi_development_workflow.py`
- `tests/test_development_app_launcher.py`
- `tests/test_app_machine_data_bootstrap.py`
- `tests/test_machine_data_development.py`
- this live document and `README.md`

### Exit criteria

- The Pi displays the application from the exact development commit using the
  existing development store and simulated machine.
- A safe automated/offscreen smoke lane can launch and close without manual
  input; a visible Pi smoke confirms the banner and main window.
- Session evidence names the exact commit and development-store ID.
- Production HEAD/status, machine data, environment, and hardware-access proof
  remain invariant.

### Implementation record

Implemented by `c9ed2fda` with the eager-DFU-probe correction in `eb4d8fcd`.

- Added a Windows `Launch` action with visible and offscreen modes, bounded
  timeout/qualification auto-close controls, persisted-binding-only selection,
  and no hardware-enable option.
- Added a Pi launch supervisor that revalidates the exact commit/config/store,
  runs the development launcher with the shared interpreter, records external
  logs/PIDs/receipts, and limits timeout cleanup to its owned process group.
- The offscreen lane uses Bubblewrap (`--unshare-all`, private `/dev`, read-only
  host root) and both lanes use `strace` to reject physical-device/DFU access.
- The application records a runtime receipt only after proving
  `SimulatedMachine`, all seven blocked peripheral factories, no hardware
  authorization, and updater-disabled composition. Qt state is isolated under
  the development store.
- Local postflight includes the production checkout/source machine data,
  development checkout, retained worktrees, shared interpreter, persisted
  binding, and process state. Only declared development session/runtime files
  may change.

### Validation record

- Focused Windows validation passed before the Pi run (`70 passed in 2.72s`)
  and after the DFU-probe correction (`72 passed in 2.96s`) across
  `test_controller_static_guards.py`,
  `test_pi_development_workflow.py`, `test_development_app_launcher.py`,
  `test_machine_data_development.py`, and
  `test_app_machine_data_bootstrap.py`.
- First exact-commit offscreen attempt reached `SimulatedMachine`, created both
  receipts, auto-closed with exit 0, and preserved production/data/environment,
  but failed closed because the trace found an eager `dfu-util` executable
  availability probe. Root cause: `Controller` imported the DFU implementation
  at module load only to obtain an unused symbol. The eager import was removed
  in `eb4d8fcd`; a static behavior lock prevents its return.
- Corrected offscreen qualification passed with exit 0, no timeout, an empty
  forbidden-hardware match set, and Bubblewrap proving a no-network namespace,
  private `/dev`, and read-only host root. Pi report:
  `20260821T161121Z_7cc6f6af-9649-4f27-b848-69ea56dbc16b/launch.json`,
  SHA-256 `9e26a4587a53a92d4f09421e58582ace0af9c4ebd6399ef71dce53a955cc5f3d`.
- Visible Pi qualification passed with exit 0, no timeout, and an empty
  forbidden-hardware match set. Pi report:
  `20260821T161150Z_10f943b6-2bb5-4f6c-b233-9620bf6718a4/launch.json`,
  SHA-256 `15bd6a5863e223338f4ec9241704fd5e793d9044baeaedcd5849953c991dbfe3`.
- Both passing launches were bound to exact commit `eb4d8fcd`, store
  `be5f7305-9046-4d62-8f7a-4e493859fc80`, and `SimulatedMachine`. Production
  stayed clean at `34841fe0`; environment fingerprint stayed
  `8821c025a91b16710c92c2224516be791553b08064e8ca9c34225db8ad4dab6a`;
  production source machine-data stayed
  `95ec35376ea0e99da1cf5d3c852d57765451a529f153292fb0ef8d5b2fe1198a`.
  The local protected launch invariant matched before/after at
  `f539fe72518bf27bad662c5a52b03475e0639dbf92da7687c3d2faa64ffe3e38`.
  Only declared session/runtime/cache paths changed and no relevant process
  remained.
- The first final-suite invocation incorrectly placed `--basetemp` inside the
  repository, so 33 SIL tests correctly rejected overlapping session roots
  (`5,489 passed`, `156 skipped`). A representative failure passed under the OS
  temporary directory. The corrected single final gate then passed:
  `5,522 passed, 156 skipped` in `360.84s`.

## Slice 5 - Isolated development firmware HIL

Status: `verified`

Harden the existing Windows firmware HIL path so it uses the committed binary
from the exact development worktree, verifies Windows/Pi SHA-256 identity,
writes reports outside Git, defaults to SAFE, and never uploads or writes into
the production checkout. This is the first slice allowed to flash firmware and
uses the operator-authorized unattended SAFE-only lane, and requires a
known-good released binary for rollback.

### Call path

```text
Windows development-firmware wrapper
  -> exact clean/pushed feature commit and tracked artifact
  -> external-evidence SSH supervisor
  -> clean/detached Pi development worktree at the exact commit
  -> development flash_and_test.sh with exact SAFE-only arguments
  -> DFU BOOT/RESET and exact development firmware artifact
  -> tools/run_selftest.py --profile SAFE
  -> strict SAFE report/gated-actuation validator
  -> verified rc.5 tag/protected recovery artifact
  -> second DFU flash and SAFE validation
  -> released-firmware postcondition and protected invariance
```

### LAB-83 timing and offline crash retest

The Windows `roundtrip.json` contains the historical post-preflight start time and a
new `timing` object that starts at Python entry. Each phase has a start offset,
duration in milliseconds and call outcome. A returned call can contain a failed
test verdict. PowerShell also prints its elapsed time through Python exit, which
includes report writing. The Windows transaction ID links the Pi report to the
host inventory. Lock wait, operator input, build and sync occur outside these
timers. The pilot must measure them before reporting end-to-end savings.

Each Pi stage records its artifact digest, raw collector path and digest, runner
exit, strict SAFE verdict, validation time and total stage duration.
`phase-clock.tsv` contains Linux uptime markers for DFU (including its reset),
serial-port readiness and the collector (including teardown). Resolution is 10 ms.
An incomplete phase has no duration. Phase durations nest inside the parent
transaction. Adding host and Pi totals would count the same work twice.

The first unexpected in-test reset writes `safe-report.json.reset.json` immediately,
even if serial communication subsequently fails. A HELLO-associated startup
report stays separate. The final raw report records the time from observing the
reset through its checkpoint write. The worker saves `stage.json` before the
next flash. In a linked roundtrip the host reports `fault_to_corrected_safe_ms`
only for a passing corrected candidate when both monotonic timestamps came from
the same Pi boot. This interval includes time spent diagnosing, editing, building
and waiting between the two observations. Raw evidence stays on the Pi with
hashes and decoded crash details in the Windows report.

The current roundtrip can take `-RetestOf <failed Windows roundtrip.json>`. It
requires captured evidence of a mid-test crash, the same printer identity and
verified released-state digest, and a distinct corrected commit and artifact.
Every ordinary preflight and final restoration still applies. A checkpoint alone
supports diagnosis when the final collector report is missing.

The offline test drives the production stage runner and strict validator with
simulated transport. One in-memory SAFE grant admits the failed A and corrected B,
then the fixture restores the release once. It also exercises refusal on loss of
custody, unverified outputs, expiry, revocation and exhaustion of the recovery
budget. The [capability checks](../tools/hil_safe_pilot.py) remain offline.

### Pi session ownership, expiry and reconnect

The protected firmware wrapper now runs its work in a detached Pi process.
The [Pi owner](../tools/pi_hil_session.py) holds an exclusive SQLite file lock at
`/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/hil-control/machine.lock`.
The lock is independent of the request's port, state path, evidence directory and
checkout. The revised production app, updater and attended hardware launcher take
compatible shared locks. For the app the guard runs before Qt startup, MVC
construction and any serial connection. The separate SQLite journal persists
across SSH disconnects, owner death and Pi reboot.

The current fixed roundtrip admits one candidate and reserves one close operation.
Its 900 s ceiling includes a 400 s recovery reserve. Both use the Pi boot clock,
which includes suspend. The owner rejects a candidate whose bounded stage cannot
fit before the reserve. Close or expiry stops new candidate admission, permits an
already issued bounded stage to settle, then runs verified rollback while time
remains. If the hard deadline cannot accommodate rollback, the journal keeps the
machine blocked for separately authorized recovery. The proposed 45-minute pilot
has its own duration and scope. The roundtrip ceiling confers no bench authority.

Windows writes the transaction ID to its external report before sending a mutation.
The Pi records each request ID and its binding before flash. A completed duplicate
returns the stored result. An interrupted request stays unresolved. A status lookup
or repeated close signal cannot dispatch a flash. The Pi stores lock acquisition time,
boot ID, expiry, and the start and completion times of each issued stage.

| Observation on reconnect | Action |
| --- | --- |
| `unknown` | Check the original report and target. There is no receipt proving execution. |
| `open` or `closing` with a `started` request | Inspect the original session with `-StatusOf`. The journal describes the last durable state. A disconnected owner may still be running. |
| `closed` | Inspect the original test verdict, final role and `final_evidence_verified`. A preflight refusal can also close without issuing a flash. |
| `recovery-required` or an abandoned open request | Re-establish custody. An explicitly authorized `Restore-Released` with the same printer UUID, configuration and pinned release can reconcile it. An uncertain restore is never replayed by reconnect or close. |
| `reconciled` | A separate verified release recovery settled the outstanding session. Its original test verdict and request records remain available. |

Before publishing a verified close, the worker checks the release artifact, source
commit, flash receipt, strict SAFE evidence, installed role, target identity, protected
worktrees and process inventory. Content-addressed copies of the tagged release and
candidate live in the external transaction directory. Keep that directory and the
control journal with their firmware-state history. Revert the tooling only after
verified closure or explicit recovery.

The offline tests kill the transport process during a simulated flash, kill a
separate owner process during candidate and recovery requests, exercise idle
expiry, and count each candidate and release dispatch.

### App-to-MCU transport qualification

`app_mcu_transport_v1` exercises the production desktop Controller, Machine,
SerialReader and Qt event loop through the wired command UART. The runner uses
the marked development store and initializes only the peripherals needed for
this suite. Its first two cases share one candidate flash and one session.

| Case | Live action | Required evidence |
| --- | --- | --- |
| `app_reconnect_queued_wait` (LAB-20) | Connect to the idle MCU, observe empty and healthy status, disconnect cleanly, and reconnect. Queue a 10 ms WAIT in the HELLO acknowledgment callback. | Exactly one WAIT on the wire after the first complete healthy status and a matching MCU retirement. |
| `app_clear_confirmation` (LAB-19) | After WAIT retires, invoke the Controller's confirmed Clear Queue action. | One matching CLEAR acknowledgment, one app confirmation inside a single unpaused, zero-depth status with matching current and retired counters, and completion in the Controller. |

The report records whether a depth-less status actually arrived before the first
healthy frame or between CLEAR acknowledgment and confirmation. A false value
means that ordering has offline coverage only. A retained gantry fault is
exercised offline. On the printer it stops this idle-fixture suite and preserves
the fault evidence. No physical fault induction is required.

**Running the suite.** Start with the README preview. Publish the reviewed
untagged candidate to the development remote before requesting bench time.
Obtain one fresh attended grant for the exact candidate, both handshakes and
shutdowns, the WAIT, CLEAR, candidate and final SAFE checks, and released
restoration. The operator confirms that LC-001 is idle, depressurized and
motor-inhibited, shutdown and venting are safe, the envelope is clear and the
emergency stop is reachable. The Octopus must be the only STM32, on Pi USB
port 3-1 with BOOT/RESET and command UART wiring fixed. Use a fresh run UUID
and the actual UTC grant expiry (at most 45 minutes, with 10 reserved).

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --app-mcu-candidate $candidate --output-root $evidence --operator $operator --expires-utc $expiry --attended-confirmation "I authorize the attended app-to-MCU transport suite on idle LC-001" --execute
```

The Windows wrapper handles sync, validation, lock qualification, the Pi owner
and final status. The Pi binds a single-use child permit to the owner, exact
candidate, verified development firmware state and development store. The child
checks the lease on every UART write. Only the planned HELLO, GOODBYE,
10 ms WAIT and CLEAR frames are admitted in their respective phases.
The owner runs a collector-only SAFE check after the two cases to corroborate
build and MCU boot continuity, and restores the released image and normal access
at close. Inspect the original transaction on interruption using the documented
session status and recovery procedure.

**Evidence and future cases.** The standard qualification report includes both
named host checks. Its sibling `app-mcu.json` contains the ordered app events,
receive sequence numbers, source commit and firmware digest. The Windows
wrapper verifies the trace digest and re-evaluates the case assertions. The
Pi retains partial evidence on failure. To extend this suite, add a named
scenario and independent evidence check under `tools/qualification/`, register
the name in the manifest, and exercise it with a byte-level offline exchange in
`tests/test_app_mcu_suite.py`. Explicitly revise the session's allowed commands
and grant when a case introduces a new physical capability. The generic
qualification CLI can analyze saved results. Live execution uses the attended
wrapper above.

For app-to-MCU, passive Production, 2002 and 2104 sessions Windows flushes a heartbeat byte every 0.5 s on the same
SSH stream that delivered the worker. The Pi owner monitors that stream.
The bootstrap consumes exactly the announced source length, including when
the first heartbeat arrives in the same pipe read. Git, bench, DFU, SAFE and
app subprocesses receive EOF on standard input.
On EOF, invalid data, a read error or 3 s without an accepted read, the monitor requests
session closure. The owner retains custody for the release restore and SAFE
check. The Windows receipt records the number of heartbeat bytes flushed and
the longest local gap in `windows_attendance`. The Pi records bytes received
and maximum receive gap in `remote_roundtrip.attendance`, plus a loss reason,
UTC observation time and time since the last heartbeat when loss is detected.
Both receipts store a `gaps` list for intervals strictly over 1.5 s, with
duration, local elapsed time and monotonic observation time. Each Pi entry also
identifies the phase, bytes read and whether the read delivered a heartbeat or
detected loss. Compare elapsed intervals within each host. Their monotonic clocks
have different origins. A logged gap on a healthy read allows the session to continue.
The two counts cover different intervals. Use the original session's
`-StatusOf` journal to confirm closure and the recovery receipt to confirm the
installed release. Earlier receipts contain only the close flag.

In LC-001 transaction `9a591c14-b8a3-4046-8ecc-cf5a6255e331` the Production
image passed SAFE 30/30. The Pi remained on the same boot with 31.8 minutes
of work time available when it refused app admission. The journal recorded
a close request, followed by one verified `v1.3.1` restore and SAFE 30/30.
The old receipt cannot identify its trigger. On the original supervisor,
two ordinary test subprocesses each consumed seven live heartbeat bytes,
and a coalesced first heartbeat stayed in the bootstrap reader's buffer.
Offline regression tests exercise both cases and disconnect during candidate
verification. [Heartbeat tests](../tests/test_attended_pressure.py) Â· [Release recovery tests](../tests/test_app_mcu_suite.py)

#### Heartbeat margin on LC-001

The physical head-free session `5cb4c229-7357-44fd-a327-822b2f8d4aa7` passed
on December 4, 2026. Windows' longest flush interval was 0.515 s. The Pi logged
six receive gaps over 1.5 s in the candidate stage, five entirely within DFU.
The longest ended about 25.06 s into DFU, when the monitor read five bytes
after 2.857 s. The historical receipt measures neither SSH input availability
nor the time the monitor spent waiting to run.

The offline replay used the actual Windows sender, OpenSSH client and Pi
monitor function with a loopback SSH server and a socket pair in place of the
Pi's input descriptor. All three timestamps came from the same monotonic clock.
The unmodified and corrected supervisors each ran two 120-heartbeat controls,
one idle and one with a subprocess repeatedly writing 256 KiB of captured
output. Every control stayed below 0.517 s between monitor reads.
The table shows controlled delays. The final column describes the updated
supervisor. A separate process sampled input readiness during the replay.

| Injected condition | Interval at SSH receipt | Interval at monitor | Input evidence and verdict |
| --- | ---: | ---: | --- |
| Hold encrypted input in transit | 2.858 s | 2.858 s | Input still empty 2.827 s into the gap. Session continued. |
| Delay the monitor | At most 0.516 s | 2.858 s | Input already readable at least 2.284 s before the read. Session continued. |
| Hold input past deadline and delay the monitor | 3.353 s | 3.600 s | The original supervisor accepted the batch. The updated supervisor requested closure and credited zero late bytes. |

The three-second deadline runs from the preceding accepted read. The monitor
checks the time remaining before it waits and checks the clock again when a read
completes. If the OS suspends the monitor, it can request closure only once it
runs again. A separate offline session test delivered late bytes during candidate
verification and checked that the app suite was refused, release SAFE passed
30/30 and the bench lock was released.

For future attended sessions the waiting SSH parent samples the owner's input
descriptor every 100 ms without reading it. It returns its observations in the
Windows receipt under `remote_roundtrip.ssh_input_observation`. Join each gap
to `remote_roundtrip.attendance.gaps` by `observed_monotonic_s`. The following
fields use the Pi clock.

- `last_empty_after_previous_read_s` is the time after the last accepted read
  when the observer most recently saw an empty input. A value near the end of
  the gap points to late delivery to this descriptor.
- `readable_before_read_s` gives a lower bound on how long input was already
  readable before the owner's read. A large value on a valid read shows time
  the bytes spent waiting for the owner. On loss, readability can also mean EOF.
- `samples`, `max_poll_interval_s` and the observer's `error` describe
  coverage. Missing samples or a long interval can leave the cause unresolved.

The observer has no role in granting work or requesting closure. The Pi journal
remains the recovery record if the Windows connection disappears. Review these
fields during the next planned inhibited run before extending qualification
to powered operations. Offline replay evidence and fixture sources are under
`%LOCALAPPDATA%/LabCraft/qualification/production-head-free/heartbeat-margin-8bd6d2c7`.

### Passive Production checks

Use a fresh UUID and the exact pushed HEAD carrying the pinned 311,632-byte
Production, 319,376-byte M1B.2B Pressure, 323,808-byte revised M1B.3A PressureHome,
reviewed M1B.3B limit image, an M4.5C Pressure image (340,816, 341,264, 342,136,
343,904 or 344,080 bytes), the 342,888-byte HIL-6E Pressure v2 image or
the 343,616-byte HIL-6E.3d.2 Pressure v3 image. All paths check the complete
SHA-256 in `tools/hil_pilot_contract.py`. Rebuilding changes the stamp and requires
review of the new digest. The attended fixture requires both pressure sensors connected,
both outlets head-free, empty gripper, ambient pressure, motor power inhibited
throughout, safe shutdown and venting, clear envelope and reachable E-stop.
Keep the sole Octopus on witnessed Pi USB port `3-1` with fixed BOOT/RESET and
UART wiring. Under one 45-minute grant the timed command checks initial status,
sync, validation and writer exclusion, flashes the candidate once and checks its
build stamp and SAFE 30/30. The Pi then admits four fixed SAFE requests.

| Selector | Required observation |
| --- | --- |
| 1054 | One second of new samples on both channels, at least 49 per channel. |
| 2210 | Ten seconds at ambient, at least 490 samples per channel. Both pressure checks require a fresh final sample, maximum gap at most 20 ms and zero rejects or latched faults. The raw reading and span are recorded for each channel. |
| 2090 | TMC2208 initialization snapshot with the expected register settings, four successful writes at initialization and zero failures. This check reads the snapshot with motor power inhibited. |
| 1049 | Exactly one failed result named `unsupported_diagnostic` with `gate=production_selector`, the matching DONE counts and clean transport teardown. The raw collector exits 2. The qualification counts this explicit refusal as a pass. |

#### Shared Pressure v2 startup

HIL-6E.3b.1 uses the same initial plain SAFE for inhibited passive service,
standard open-air 2104, app regulator startup and sustained app dispensing.
[The profile](../tools/hil_pilot_contract.py) uses the action and pinned
Pressure v2 or v3 digest. Both preview paths show `candidate_waits_for_idle_status`.
Confirm it is true for these four actions. The timed preview also requires
`recorder_version: 2` for v2 or `recorder_version: 3` for v3, with
`cp2102_capture: true` in either case. No operator option,
recipe field or request flag overrides the selection. All four grants,
fixture conditions and command allowlists stay separate.

Only candidate-1 uses the wait. The supervisor clears inherited permits
and startup settings before preparing each collector. The collector reads
to frame boundaries, checks the matching HELLO acknowledgment and allows
one second for complete idle queue status. A matching normal boot report
may precede status. A position chunk alone cannot release START. Invalid
framing, unexpected traffic, busy or paused state, backlog after queue
status or expiry refuses START. Missing or inconsistent startup evidence
blocks the subsequent workload. Preserve the recovery reserve and require
verified restoration after flashing even on failure.

The original `passive_startup_status` host check and `passive_startup`
receipt field refer to the non-actuating initial SAFE in every eligible
campaign. The supervisor requires one matching check and binds the run ID,
ordered status payloads and wait duration to the SAFE validation and collector
report. Windows verifies this binding against the workload's prior SAFE run.
The timed runner saves the details in `timing.json`. App replay requires those details
to agree for both v2 and v3. Preserve old receipts with their original
verdicts. Never substitute the subsequent probe, witness or release SAFE.

Other builds, generic pilots, individual selectors, FULL, app connections,
same-image witnesses and release SAFE keep their previous behavior.
See the [audit and rollback](hil_6e3b1_audit.md) for the boundaries.

**History.** The original passive candidate on `21bc18a8` recorded a
22.858 ms print gap and 13.245 ms dispatch against 20 ms and 12 ms limits.
The accepted passive repeat on `f2e06f8d` used the host wait and measured
11.000 ms and 1.384 ms. On that revision 2104 still used the original
startup and measured 22.852 ms and 13.240 ms. Its active results were
accepted separately. Both startup flags remain open. No threshold changed.

#### Passive service sequence

Each check uses its own run ID. The Pi journals the single-use permit and checks
it before each HELLO and START. The suite stops at the first failed check.
A second, collector-only SAFE proves continuity of the candidate build and MCU
boot. The final ten minutes are reserved for verified `v1.3.1` restoration, release
SAFE 30/30 and return to normal host access. Windows replays the raw per-selector
reports and writes `production-service.json` alongside the qualification verdict.

```powershell
$run = [guid]::NewGuid().ToString()
$candidate = git rev-parse HEAD
$evidence = Join-Path $env:LOCALAPPDATA 'LabCraft\qualification\production-head-free'
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --production-service-candidate $candidate --output-root $evidence --dry-run
# Use the attending operator and the actual approved expiry for the live run.
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --run-id $run --production-service-candidate $candidate --output-root $evidence --operator $operator --expires-utc $expiry --attended-confirmation "I authorize the attended passive Production checks on idle LC-001" --execute
```

### Retained print limit recovery on LC-001

This attended procedure applies only to the M4.5C print limit during
regulation on the earlier diagnostic command 1, with zero completed commands.
It is independent of passive service and open-air 2104. Never treat a
successful SAFE check, a flash or a missing SRAM record as regulator recovery.
Do not power-cycle the controller to remove a fault.

1. Use the reviewed Pressure image pinned by `M45_RECOVERY_IMAGE`. Compare its
   linker map with the faulting image before publishing. Both must place the
   24-byte regulator record at `0x20018b74`. After publication authority,
   require clean matching HEAD and binary, Status, Sync, Validate and the
   LC-001 `Pilot-Lock-Status -BenchMode` trial on the exact pushed revision.
   Use the verified release v1.3.1, external store and external evidence.
2. Prepare the session locally with a new run ID. The dry run cannot flash
   or open a serial device. Supply the existing SSH key and a new external
   evidence directory for the live campaign.

   ```powershell
   $run = [guid]::NewGuid().ToString()
   $recovery = @{
     Action = 'Attended-Regulators'
     AttendedRegulatorsId = $run
     PiHost = '192.168.0.78'
     ReleasedTag = 'v1.3.1'
     CandidateCommit = (git rev-parse HEAD)
     BenchMode = $true
     PilotMachineUuid = '29e9ecec-9fed-48e4-be7d-69d8e40bdea7'
   }
   .\tools\run_pi_development_firmware.ps1 @recovery -DryRun
   ```

3. Require separate attended authority for one recovery, up to 45 minutes
   including the 10-minute restoration reserve. Start with motor power
   inhibited. Keep both sensors connected, outlets head-free and vented to
   ambient, switches released, gripper empty, both syringes and workspace
   clear, app and serial viewers closed and E-stop within reach. Require the
   same sole STM32 on USB 3-1, fixed wiring, safe shutdown, reset and
   venting even with drives powered. Remain present through final status.
4. The operator opens the following confirmation console on the Pi using
   the new run ID. It reads only the current session's prompts. It cannot
   grant a firmware session.

   ```bash
   /home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
   ```

   On Windows use the operator name, actual authorized UTC expiry and
   fresh `ATTENDED_REGULATORS` confirmation for this session only.

   ```powershell
   .\tools\run_pi_development_firmware.ps1 @recovery -SshIdentityFile $key -OutputRoot $evidence -Operator $operator -PilotExpiresUtc $expiry -AttendedConfirmation $confirmation -Execute
   ```

5. The owner verifies the candidate, strict SAFE and live build before
   opening the app's restricted UART session. With motor power still
   inhibited confirm **Clear Queue** only at the first prompt. The app
   requires the specified old fault, empty work counters and paused status.
   It checks the clear acknowledgment and matching status receipt. Only
   at the second prompt, if safe, enable the regulator drives, keep clear
   and confirm **Rehome Regulators**. Each prompt expires after 120 seconds
   or sooner at the reserve. No manual switch presses. Decline if unsure.
6. Require both references, stable ambient pressure and the matching
   recovery result. Check the two operator receipts and the four UART writes
   (HELLO, CLEAR, RECOVER_REGULATORS, GOODBYE), matching shutdown and
   a second 30/30 SAFE on the same MCU boot. There is no target, dispensing,
   XYZ motion, retry or resume. Revocation stops further bench commands.
   An already accepted home has its own controller timeout. The owner
   allows 33 seconds on failure before attempting release restoration.
7. Inspect the external `roundtrip.json`, `attended_regulators` result,
   app events, firmware evidence and final read-only Status. Require
   verified release plus SAFE, unchanged protected state, restored bench
   access and no related processes. If the fault is absent, different,
   or recovery is unverified, stop and investigate. If restoration is
   unverified, leave both applications closed and preserve all evidence.
   A successful recovery still requires new passive and powered grants.

### Pressure performance capture

HIL-6E.3d.2 pins the [first-rejection recorder](hil_6e3d1_rejections.md)
as `HIL6E_V3_IMAGE` with SHA-256
`243197a4cbf303c88d5d31838c65ea4828a4053cac856cde8686acc5780ad71e`
and live build stamp `Dec 20 2026 01:08:49`. Keep the exact image on the
bench child. Any rebuild requires separate review. The integration branch
retains Production. A pin confers no authority to run a campaign.

For this investigation first qualify v3 under motor inhibition. Verify
all six sessions, both ports, zero starts and zero rejections. Check the
5 µs update, 25 µs critical body and 5 ms scan screens, free stack and
heap. This only measures exercised paths. Review the prior startup and
restoration and the v3 passive results before any separately granted
sustained repeat. Preserve the failed v2 archive even if a repeat passes.
No powered diagnostic or automatic retry is implied by a passive grant.

The [earlier HIL-6E bench child](hil_6e_verification.md) uses the [HIL-6D recorder](hil_6d_timing.md).
Check the dry run for `cp2102_capture` and `recorder_version`. The exact
`HIL6E_RECORDER_IMAGE` selects version 2. The five older Pressure images
(`M45_PRESSURE_IMAGE`, `M45_EXPORT_IMAGE`, `M45_STARTUP_IMAGE`,
`M45_RECOVERY_IMAGE` and `M45_RECORDER_IMAGE`) select version 1.
These pins enable automatic USART1 observation for the timed passive
and standard open-air 2104 procedures. A different v2 build requires
separate review. No grant, command frame, SAFE inventory or restoration
step changes.

Keep the single CP2102 (USB `10c4:ea60`) connected to the Pi and close
all serial viewers. For the [inhibited pair](#inhibited-pair-on-lc-001),
use its integrated lock trial and two Pi-owned readers. The separate SSH
inventory and reader below apply to the standalone pressure campaigns.
Before requesting attendance, use the normal status, sync, validate and bench
lock trial. With the same host and key, `pressure_performance_log.command(host, key)`
builds the read-only SSH inventory command. It checks the USB identity, device
node, read access and `fuser` results without opening a port. No manual switch
exercise is needed. Include debug observation in each attended grant.

After the repeated lock trial, a separate unprivileged SSH reader must open
the unique CP2102 for input at 115200 8N1 and signal readiness before the
firmware wrapper runs. It sends nothing to the controller. It restores the
terminal settings and closes on stdin EOF or expiry. The reader cannot command
the main UART, grant a permit or delay the wrapper's automatic release recovery.
Allow 1.1 seconds for each post-shutdown export before the next session. The
2104 selector probe also requires a correlated orderly shutdown on this image.

Review `pressure-performance.log` in the external timed run directory alongside
`timing.json`, the original qualification receipts and final status. The passive
sequence has six summaries (initial SAFE, four selectors and same-image SAFE).
Open-air runs have initial SAFE and a probe and workload summary per train.
The release does not export these summaries. Check the run IDs, generations,
zero flags, task inventory and histogram totals. A missing or partial report
leaves performance unqualified even when the underlying service checks pass.
Preserve partial logs and `debug-reader.stderr`. The latter retains selected
regulator, pressure, homing and stepper messages with the `LC-DIAG` prefix,
including when a failed session cannot be replayed. Review port, phase and
reason together with any pressure evidence before considering another grant.
Missing log lines cannot exclude a fault. Confirm released firmware,
SAFE and normal access before any further work. Do not automatically retry.

With either recorder image, the first timing summary must still be generation
1 with zero flags even if the collector repeats its initial HELLO. In the
original SAFE report, `hello_ack.details.retries_sent` counts **all** HELLO
sends, including the first. Record that count if the handshake repeats.
Keep the existing six passive or three single-train summaries and require
the three powered export observations. This image grants no additional
recovery actions. An earlier interrupted report remains a failed run.

The startup image also requires the three export observations. On a setup
stop check the `[PReg] setup` line in `debug-reader.stderr` against the
[regulator fault fields](../firmware/docs/repo_map.md#pressure-sensing-and-regulation-including-valve-behavior).
The wait channel alone cannot identify the faulting regulator.

For v2, preserve all numbered summary rows, including the empty peak
summary on each non-dispensing session. After restoration, the timed
runner checks the live build stamp, both channels, export progress and
every train against its 20 pulse records. Inspect `screening` in
`timing.json` for the short spans and resource review. The app cases use
`hil` instead and cross-check status counts against the two received
chunks. Missing or inconsistent evidence fails the run. A review holds
sign-off and requires investigation. Neither outcome authorizes a retry.
Follow the [comparison procedure](hil_6e_verification.md#bench-sequence)
before interpreting any long-train maxima.

The export comparison uses the same pressure targets, timers, selector, UART
frames and attendance requirements. Only the standard Pressure build sends
trace chunks at the cooperative result priority and stops export on a failed
send. After each FULL 2104 workload, compare the three cumulative debug
snapshots in `timing.json` under `performance.sessions[].export`. They cover
confirmed idle, immediately before trace transmission and immediately after.
The first interval includes result transmission. The second includes sample
and event export. Check the final summary as well for changes during shutdown.
The snapshot pairs give accepted sample interval counts, maximum intervals in
microseconds and rejection counts for print then refuel. The watchdog supplies
its maximum loop gap in milliseconds, multiplexer select failures, read
failures, bus recoveries and the last failed read's HAL error mask. Its
diagnostic window starts at self-test entry. The other counters start at HELLO.
Compare deltas within each series. The observer checks completeness and order.
Review delays, errors and missing progress separately before any further run.

### LC-001 bench mode

Use an exact pushed development commit for the Windows supervisor and detached
Pi development checkout. Run Status, Sync and Validate before reserving the Pi.
The dedicated Linux group `labcraft-hil` has no login members. The HIL owner
retains UID `labcraft` for external evidence and explicitly selects this group.
The installed operator account retains its existing administrator privileges.
The isolation covers ordinary launches and device opens.

Provision once on the authorized LC-001 host. Create the system group, install
the reviewed bytes of `tools/lc001_bench.py` from that exact commit as root-owned
`/usr/local/libexec/labcraft-lc001-bench.py` mode 0644, verify its SHA-256
against the Git blob, then run
`sudo /usr/bin/python3 -I -B /usr/local/libexec/labcraft-lc001-bench.py provision`.
This installs conditional udev rules and a boot service for outstanding reservations.
The helper checks the Pi's OS machine ID on every administrative call.

The [HIL-8D.2b GPIO investigation](hil_8d2b_gpio_cleanup.md) changed the
helper's refusal diagnostics. An older installed helper blocks the new
revision. Update only with separate authorization on an idle, released
machine and repeat the lock trial. On a refused exit, preserve the original
journal report. Compare `bench_exit_owner_pid` with the bounded PID list
in `bench_exit_error`. The list and device labels are independent. A later
clear scan cannot authorize access or erase the original refusal.

`Pilot-Lock-Status -BenchMode` takes the normal exclusive HIL lock for a
host-only entry and exit trial. It verifies the existing v1.3.1 release evidence,
checks device holders and saves kernel access metadata in a root-owned snapshot.
A read-only overlay preserves the protected checkout's bytes. Its two writer
directories allow traversal by the dedicated group. Ordinary app, updater and
DFU processes cannot read their entry files. Device ownership and ACL checks
cover the wired UART, BOOT/RESET chip and Pi GPIO memory nodes. The legacy GPIO
export controls are restricted during custody. The STM32 ROM rule follows USB
re-enumeration. The GPIO chip and ROM device use a dedicated seat with no active
login so a queued desktop ACL operation cannot grant access. Before each download the worker also checks the actual usbfs
device against its sysfs identity, group, permissions and ACL.

`Safe-Pilot -BenchMode` acquires this custody under the existing session lease,
rechecks it before each stage and restores ordinary access after the pinned
release and strict SAFE evidence verify. Entry, individual checks and exit have
separate elapsed times. Reconnecting uses the original transaction receipt.
Unresolved recovery leaves the reservation in place. After a disconnect query
the original report first. A reboot invalidates the previous firmware grant
and the boot service reapplies outstanding host restrictions.

For an interrupted host-only trial, read the reservation UUID from the
root-owned `/var/lib/labcraft-lc001-bench/active` record. Under the exclusive
HIL lock, the operator can run the same helper with `leave <reservation-uuid>`.
It verifies the exact release image, flash log and SAFE evidence and checks
the journal before restoring the captured ACLs and removing its own mounts.
An unsettled firmware operation needs attended release recovery before normal
access can resume. For the LC-001 descriptor `STM32FxSTM32` on port `3-1`,
`Restore-Released -BenchMode -RecoveryOf` requires the attending operator to
confirm the only STM32 target, unchanged USB cable, inhibited motor power and
depressurized machine. It accepts the original interrupted pilot on the same
boot only when its first permit was consumed and no download was admitted.
The pushed recovery controller uses the original clean, detached Pi revision
and pinned release. It verifies the actual ROM node, reads back the exact image
length and compares all bytes to v1.3.1 before permitting a single release
download. USB port, descriptor and device number must agree across readback.
The normal strict SAFE validation, UART build stamp and durable receipt precede
journal reconciliation and bench exit. To retire the idle policy, disable the installed service,
remove its matching unit, udev rules and helper, reload systemd and udev, and
retire the unused group. The protected checkout uses its original installation
throughout the operation.

### Attended LC-001 pressure freshness diagnostic

Use the exact pushed LAB-18 revision, an external evidence directory, an absolute SSH identity path and a fresh run UUID. Dry-run checks local provenance. Execute under an attended grant binding that UUID, candidate and absolute UTC expiry, with ten minutes reserved for recovery.

```powershell
$candidate = git rev-parse HEAD
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pressure-candidate $candidate --pi-host $piHost --run-id $runId --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pressure-candidate $candidate --pi-host $piHost --run-id $runId --operator $operator --ssh-identity-file $key --expires-utc $expiresUtc --output-root $evidenceRoot --execute
```

The command checks Status, Sync, Validate and installed writer exclusion. It takes LC-001 bench custody, flashes the candidate once and verifies plain SAFE 30/30 and live build identity. A separate UART collector runs selector 1049 with both regulators idle, motor power inhibited and the printer depressurized. It checks the same MCU boot and image and consumes zero flash permits.

Five measurement rows follow the build and boot witnesses. Rows 1050â€“1051 require an unacknowledged receive on each port, unchanged last-good tick, zero count-only pulse starts after failure, completed bus recovery and a new reading. Rows 1052â€“1053 measure silent-channel expiry, independent and paired admission, and recovery. Row 1054 measures both ports over one second of normal acquisition against the 20 ms limit. Electrical valve edges, a stuck bus and concurrent-load timing require separate evidence.

The owner closes by restoring v1.3.1, verifying strict SAFE 30/30 and returning normal host access. The Pi records `pressure-freshness/pressure-report.json`; the Windows roundtrip receipt includes the raw report and its digest. A failed diagnostic remains a failed session even when recovery succeeds. Reconcile an interruption with the existing session lookup/close and recovery procedure. Use the `pressure_freshness_v1` qualification manifest to normalize the raw report offline. LAB-11 covers per-port sample age and freshness-related pulse delays under representative load.

### Attended operator Home on LC-001

This is a one-attempt comparison with the Y coarse Home timeout on `bbea3002`.
The operator uses the visible development app. No script initiates motion.
No Water head, experiment, pressure target, pickup, printing, automatic retry
or D04 qualification credit is part of this session.

**Before requesting attendance**

* The local implementation is closed with `HOME_PARENT = None`. Review the
  source and obtain permission before publishing a bench branch or accessing
  LC-001. Stage only the prior Pressure v5 binary from `bbea3002` (358264 bytes,
  SHA-256 `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a`).
  The reviewed child changes only the Home parent pin to that stage. Both
  ends check the lineage, unchanged app and firmware sources from `2e30cb53`,
  exact case, fixture, image and recovery release. General development
  activation remains blocked for this image. Keep the local Production
  artifact separate.
* Require an unloaded, stationary machine with motor power inhibited, safe Z
  support on loss of torque, gripper empty and clear of the rack, no plate,
  clear XYZ travel, both syringes free, both sensors connected and outlets
  head-free and at ambient. Leave shared TMC2208, UART, BOOT/RESET and debug
  wiring fixed. The Octopus must be the sole STM32 on Pi USB 3-1. Leave
  controller logic on and the Pi desktop available. Close apps and serial
  viewers. Keep the E-stop within reach and remain present through recovery.
* After permission, use the normal development binding on the Pi. Run Status,
  Sync and Validate for the exact pushed detached head and external LC-001
  store. Verify released v1.3.1 plus SAFE, no competing process or pending
  rack transfer, and normal access. Run the non-actuating
  `Pilot-Lock-Status -BenchMode` check including CP2102 inventory and verified
  return of access. The lock check temporarily reserves the bench. Verify
  the development app uses /dev/ttyAMA0 and its debug reader can use the
  CP2102. Stop on any mismatch. Do not change the machine configuration.
* Preview from the clean bench worktree with a new UUID, SSH identity and
  absolute external evidence directory. This must refuse on the unpinned source.

  ```powershell
  $id = [guid]::NewGuid().ToString()
  .\tools\run_pi_development_hardware.ps1 -Action Operator-Home -PiHost 192.168.0.78 -SshIdentityFile $key -HomeSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
  ```

**One approved run**

1. Record the operator, physical readiness and fresh grant for this commit
   and session. Allow up to 45 minutes including the final 10 reserved for
   recovery. This includes the temporary flash, resets, read-only watchdog
   option verification, SAFE tests, one operator Home, venting and restoration.
   The exact grant is `I authorize one attended operator Home of XYZ and both regulators on unloaded LC-001 with Pressure v5 and a read-only watchdog option check`.
2. Before execution start the attended terminal with the session UUID as in
   [operator print](#attended-production-operator-print). Keep it visible
   alongside the Pi desktop. Replace `-DryRun` in the preview with
   `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`
   using the approved absolute UTC expiry. Keep Windows connected. The Pi
   owns the session and checks a live heartbeat. Use only one submission.
3. After candidate SAFE, confirm the unloaded fixture at the first live prompt
   with power still inhibited. Each live prompt allows 120 seconds. Wait for
   the **LC-001 operator Home only** window. Follow the normal power procedure
   on the agreed cue. Use **Connect** once. Wait for **Ready for Enable Motors**,
   press **Enable Motors** once, wait for **Ready for Home Motors**, then press
   **Home Motors** once. These are normal app buttons on the Movement tab.
   Watch the actual Z, X/Y and regulator movements, especially whether Y starts,
   reaches the switch and backs off. Do not touch a switch. Stop on unexpected
   behavior using the machine's established emergency procedure. Never wait
   for a software timeout to intervene.
4. When motion is over, note the app result and any sound, pause or intervention.
   Use normal disconnect and close. On a refusal or timeout do not reconnect,
   jog, repeat Home or start another workflow. Before confirming restoration,
   verify window closed, axes stationary, Z safe, gripper clear, machine vented
   and physical motor power inhibited. Decline if uncertain. A missing or
   negative recovery answer keeps the bench reserved.
5. Require released v1.3.1 readback, SAFE 30/30, released state, final
   read-only Status, no related processes and normal access. On link loss
   consult the original session receipt. Never repeat the submission.
   If recovery is held, leave both apps closed. After independent inspection
   use only separately approved release recovery against the original
   `roundtrip.json` (`Restore-Released`, bench mode, v1.3.1, `-RecoveryOf`,
   fresh expiry and the exact `HOME_RECOVERY` confirmation). Never edit state.

**Evidence and decision**

Keep the Windows report, Pi session, SAFE reports, app log, and
`operator-home/home.jsonl` with the physical observation. Check exactly one
Enable, Home Z, Home XY and Home both regulators in that order, four accepted
queue acknowledgments, app completion, fresh idle counters through 4, XYZ
500 each, P/R 250 each in controller units, inactive regulation near ambient,
a live debug reader and matched shutdown ACK and DONE. Review debug lines
for timeouts and limit behavior. Missing evidence or unexpected motion stops
the comparison. Report physical Y movement independently of the controller
result. A successful run shows this combination can home once. It cannot
assign a cause to the earlier failure or establish repeatability.

Offline rollback is to retain the evidence and revert the tooling commit
with its matching Production binary. No live admission is included.

### Attended Production operator print

Water96 uses one visible app on LC-001 and [a single-stock import](../tools/qualification/Water96.csv). The operator controls all motion and printing. The dedicated branch pairs the app tree from `9934e9d9` with Production Debug SHA-256 `1746e95783dc0524fe86809f3e5ce677471d81209fa6e2dd5c11e8f6f4795050`. Only the timestamp differs from that candidate image. The detached Pi owner retains the bench reservation from candidate readback through verified release restoration. The separate four-well D04 automation and Pressure diagnostics stay out of this run.

1. Run Status, Sync and Validate on the exact pushed commit with the dedicated `/home/labcraft/.config/LabCraft/operator-print-fe439433.json` binding. Run the following host-only check with the printer idle, then repeat Status. Require verified release evidence, no competing processes, matching source, development store and fixture, and restored bench access. Stop on any refusal.

   ```powershell
   $binding = "/home/labcraft/.config/LabCraft/operator-print-fe439433.json"
   .\tools\run_pi_development_firmware.ps1 -Action Pilot-Lock-Status -BenchMode -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig $binding -ReleasedTag v1.3.1 -OutputRoot $evidence
   ```
2. Preview the session with the following command. Set `$id` to a fresh UUID, `$key` to the SSH identity and `$evidence` to an absolute external Windows directory. Use the same UUID for the operator terminal and the single submission.

   ```powershell
   .\tools\run_pi_development_hardware.ps1 -Action Operator-Print -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -PrintSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
   ```

3. Obtain one attended grant for up to 45 minutes, reserving the final 10 for recovery. Start with the gripper empty, machine vented, motor power inhibited, E-stop in reach, Z supported and travel clear. Keep the sole Octopus on USB port 3-1 with fixed BOOT/RESET and UART. Open the operator terminal with the command below. Replace `-DryRun` in the preview with `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`. Use absolute UTC expiry, the attending operator's identity and fresh confirmation `I authorize one attended Water96 session on LC-001 with Production firmware, Home, slot 1 pickup, imager calibration, printing with Pause and Resume, head return and released restoration`.

   ```sh
   /home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
   ```

4. After candidate SAFE, answer the fixture prompt in the Pi terminal. Each prompt has a 120-second deadline. Keep the terminal available for recovery. Use the visible app to connect and Home with the gripper empty. Observe actual Y travel, switch response and backoff. Stop before pickup on any anomaly. Never retry a failed Home within this session.
5. Create a new experiment on **shallow-384_well_plate** and import `/home/labcraft/LabCraft_printer-dev/tools/qualification/Water96.csv`. Set printed and final volume to **90 nL**, tolerance **0 nL**, Water maximum stock to **1 x**, droplet mode, one replicate and one stock. Calculate and apply. Check that only Water is assigned and that rows A–P, columns 1–6 are occupied. The 9 nL design default gives ten drops per well. Stop if the design requires another stock or unexpected wells.
6. Pick up Water from slot 1, verify grip and run **Calibrate Printer Head** with the imager. Apply the measurement to this experiment. Check the updated counts and available fluid before Print Array. Pause once during the run, observe the hold and deliberately Resume. Verify completion, park, inspect deposition and return the head. Leave time to vent, support Z, inhibit motor power and close the app within the working interval.
7. Confirm safe restoration in the terminal only after the app is closed, the head is unloaded, motion has stopped, the machine is vented, power is inhibited and reset is safe. Any uncertain handoff requires inspection. Preserve the hold and follow attended recovery if clearance is unavailable. Require verified `v1.3.1` restoration, strict SAFE 30/30, bench exit and final Status with zero related processes.
8. Review the operator's observations separately from the software result. The Pi checks one new completed experiment, its applied measurement, the exact credits against the calibrated plan and a clean checkpoint. The external session contains the app log and `operator-print/water-events.json` with passive controller receipts, Home, pause, gripper and array transitions. Compare the observed receipt totals with the saved counts. A missing event, truncated trace, conflicting receipt, fault or uncertain deposition remains open for review. A clean exit alone cannot qualify physical delivery.

The app receives a one-use authorization bound to the local owner, child PID, development store and verified firmware. Its launch and bootstrap use the same process ID. A regular desktop launch, updater and standalone DFU remain excluded. A Windows disconnect only interrupts observation. On explicit close or expiry the owner stops its app group and requires physical clearance before a recovery reset. If clearance expires or is declined, retain custody and the original receipt. A fresh release-only recovery grant must confirm unloading, venting, standstill, safe Z and motor inhibit. Retrieve the original receipt using `-StatusOf`.

### Attended Production motion 2019

This session runs one head-free Production motion envelope on LC-001. It checks reverse and diagonal XY travel (2012, 2013), long Z travel (2015) and homing from asserted switches (2016). The physical scope includes XYZ homing and motion, firmware flashing, and normal shutdown and venting. Remove every head, plate and fixture, empty the gripper and depressurize. Verify clear full XYZ travel, a square gantry, working limit switches, an independent motor-power inhibit and a safe means of supporting Z before removing power. Start with motor power inhibited. The operator attends throughout with the E-stop in reach. Keep the sole Octopus on Pi port `3-1` and its BOOT/RESET and UART wiring fixed.

Preview the untagged candidate locally. Supply the full commit and a new session UUID.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --envelope-candidate <full-commit> --run-id <session-uuid> --dry-run
```

After publishing the exact commit and obtaining one fresh 45-minute grant, use the same arguments with `--execute --operator <operator> --expires-utc <expiry> --ssh-identity-file <key> --output-root <external-directory> --attended-confirmation <confirmation>` in place of `--dry-run`. The grant text is `I authorize one attended Production 2019 on inhibited LC-001`. Reserve the last ten minutes for recovery. Windows starts sync and lock verification, then submits the grant once. The Pi flashes the candidate and runs strict SAFE. After sync, open a second, interactive Pi terminal as the ordinary `labcraft` user. Use the same UUID as the Windows command. This terminal displays the physical prompts and needs no device access.

```sh
/home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
```

At each prompt, type `Y` to confirm or `N` to decline, then press Enter. The terminal also accepts `yes` and `no` in either case. Empty or unrecognized replies let you try again within the original deadline. Each prompt discards any input queued before it appeared.

1. At the fixture prompt, check the empty envelope and verify Z is safe if holding torque drops anywhere during the run. Normal GOODBYE can disable motors before the recovery prompt. Enable motor power for travel before confirming. The runner checks the candidate's non-actuating capability probe and admits one FULL start.
2. Before long Z travel, verify Z is up and the path at X=43,000 and Y=13,000 is clear through Z=80,000 steps. Confirm within 60 seconds to authorize that leg. The collector binds the reply to the session, MCU run and stage. The MCU must acknowledge before any long-Z result counts.
3. At the recovery prompt, physically verify standstill, support Z, inhibit motor power and confirm reset is safe. Confirm only once those conditions hold. Fixture and recovery prompts each allow up to 120 seconds, subject to the session deadline. The Pi checks exclusive access again, restores the pinned `v1.3.1` bytes, verifies strict SAFE 30/30 and returns normal access.

The Pi owns 2019 through release recovery. An already authorized move continues if Windows sleeps or SSH disconnects. The MCU requires Pi renewal within 1.5 seconds and cancels motion on loss of renewals even if it cannot receive an abort frame. The operator remains at the machine with the E-stop in reach. An explicit session close revokes further work. A passing motion result requires MCU standstill evidence.

Windows automatically reconnects to read the original journal after SSH loss. Reopen an interrupted operator terminal with the same command and UUID above. A pending prompt keeps its original deadline and requires a fresh answer. If the entire Windows command exited, use the original Windows receipt to retrieve the result, including after grant expiry:

```powershell
.\tools\run_pi_development_firmware.ps1 -PiHost 192.168.0.51 -SshIdentityFile $key -StatusOf $roundtripReport
```

This lookup displays current state. Once the Pi seals its report, the lookup also saves `observed-roundtrip.json` beside the original receipt. Its `retrieved` status records evidence collection. The timed command supplies the separate Windows postflight and qualification verdict. An `awaiting-pi-result` Windows receipt can be checked again later with `-StatusOf`. Reconnection never submits another candidate or motion command.

The physical recovery check also applies after failure or loss of telemetry. When that check expires or is declined, the Pi retains bench exclusion and records recovery-required. Under a fresh attended release-only grant, use `Restore-Released` with `-BenchMode -Execute -RecoveryOf <roundtrip-report> -ReleasedTag v1.3.1 -PilotExpiresUtc <fresh-expiry>` and confirmation `I confirm LC-001 is stationary with Z supported and motor power inhibited for release-only recovery`. Supply the original report containing the Pi verdict, or the collected `observed-roundtrip.json`. Readback must match the previously admitted candidate before a download. Preserve the original transaction if target identity, process cleanup or prior download status is uncertain. [Offline qualification and artifact](../firmware/docs/audit/lc001_production_candidate.md)

### LAB-94 head-free motion 2002

Preview the exact untagged candidate with `env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --motion-candidate <full-commit> --run-id <new-uuid> --dry-run`. The attended command uses the same arguments with `--execute --operator <operator> --expires-utc <expiry> --ssh-identity-file <key> --output-root <external-directory> --attended-confirmation <confirmation>`. The fixture-specific confirmation is `I authorize one attended head-free 2002 on LC-001`. Allow 45 minutes from approval, including ten minutes for recovery.

Use the dedicated LC-001 Octopus on the witnessed USB port 3-1 with fixed BOOT/RESET and UART wiring. The operator attends with motor power available, the gripper empty, no heads fitted, pressure at ambient, a square gantry, working limits, unobstructed XYZ homing travel, safe venting and the emergency stop within reach. The single-use command verifies the installed bench lock, flashes the candidate, requires its strict SAFE 30/30 and a non-actuating build/boot probe, and admits one FULL run. Its MCU lease must renew during homing. Loss of attendance, a reset, timeout or failed motion check ends the attempt. The owner restores the exact v1.3.1 release, verifies SAFE 30/30 and returns normal host access.

The selected test homes Z for clearance, then X and Y individually. Each coarse seek retains the configured guard and is additionally limited to the fixture envelope plus 3,000 controller units (Z 25,000, X 45,000, Y 35,000), with 20 seconds per home. From the verified (100,100) home backoff, three bounded coordinated XY commands target (400,400), (100,100) and (200,200). Only the second terminal interrupt suppresses its own event-group post. The production waiter must publish the rejected completion exactly once. The test checks exact endpoints and edges, low STEP outputs, released timer ownership, one terminal callback per move and the existing 3,500-cycle ceiling. The per-leg masks and terminal cycle counts travel in result 2002. A host replay rejects missing or out-of-order path evidence. The test exercises the effects of a rejected post. Its result measures neither the frequency of real queue saturation nor the timing distribution of the broader 2100 suite.

### Attended app pressure checks

Use one of the following offline previews at a time. They require a clean
bench child carrying the [exact v3 image](#pressure-performance-capture),
the [HIL-6E version 2 image](hil_6e_verification.md#candidate)
or the historical `M45_RECORDER_IMAGE` from `5db695e5`
(SHA-256 `e54b60458ae62bbdff3816c35f026f1ac8fb9113b7f25ab9d8e4ae0d87d91de9`).
Keep Production on the integration branch. Both cases run the app Controller,
model, queue, serial reader and Qt loop through the isolated app-to-MCU
session. The host supplies the button actions. No camera, balance, gantry,
experiment or manual switch operation is part of either case.

```powershell
$candidate = git rev-parse HEAD
$piHost = '192.168.0.78'
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --startup-candidate $candidate --pi-host $piHost --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --sustained-candidate $candidate --pi-host $piHost --run-id ([guid]::NewGuid().ToString()) --dry-run
```

Each preview includes `hil_pressure` with the expanded command parameters,
stage deadlines, case and check revisions, and a plan digest. Startup must
have 11 stages and 15 commands. Sustained must have 6 stages and 10 commands.
Use the [Python pressure catalog](../tools/qualification/hil/cases.py) for
these two actions only. The controller frame allowlist remains independent.
The permit contains the plan identity, never a script or user-defined steps.
The Pi re-expands the plan on the exact detached checkout before a flash
and the collector compares it again before opening the command UART.
An optimized Python interpreter cannot run these checks.

[HIL-8B session simulation](../tools/qualification/hil/README.md#two-test-sessions-in-simulation)
uses an isolated synthetic owner, fresh application processes and a simulated
reset. Its plan and journal cannot authorize the printer or serve as a
qualification record. Keep the Pi, timed wrapper, reset guard and attended
confirmation rules below unchanged. A live reset needs a separately reviewed
capability, verified physical clearance and a measured reset signature.

The [HIL-8C offline review](hil_8c_session_review.md) checked cancellation
between the recorded claim and the simulated reset. It leaves the current
live workflow in place. Never combine separate pressure grants, manually
reset inside the lease or skip release restoration to mimic the simulator.
On lost contact stop further admissions, preserve the original transaction
and reconcile its status. Continue only the approved recovery path.
Unverified restoration blocks both applications.

[HIL-8E.2](hil_8e2_simulation.md) exercises C03 and C04 with simulated
peers only. The review image is reserved against standalone use on both
hosts. No timed pilot, app permit or development action can redeem the
simulation. Retain separate powered campaigns pending verified post-vent
evidence, time bounds and explicit review of the shared fixture.

[HIL-8F](../tools/qualification/hil/README.md#c03-and-c04-with-pressure-v4)
rehearses both app cases using the C01/C02 v4 build identity. The
[C02 review](hil_8e7g_c02.md#lc-001-result) closes the venting investigation.
The [owner decision](hil_8e7g_c02.md#c02-qualification-decision)
satisfies the C02 prerequisite only for the exact reviewed v4 image.
Preserve the failed journal and absent receipt. [HIL-8G](../tools/qualification/hil/README.md#standalone-pressure-v4-simulation)
supports separate offline app rehearsals. Keep the [qualification order](hil_8e1_powered_session.md#qualification-order).
Plan a separate installation and verified release restoration for each
app, with C03 reviewed before C04. The [HIL-8H workflow](#standalone-pressure-v4-apps-on-lc-001)
requires its own bench pin and separate grant. Automatic powered reset stays closed.

[HIL-8E.3a](hil_8e3a_qualification.md) rehearses C01 and C02 offline.
Its synthetic evidence cannot grant a session or select an image. Before
a powered C02, require a separately reviewed C01 pass and verified release
restoration on the same candidate, then fresh preflight and attendance.

The [inhibited pair](#inhibited-pair-on-lc-001) has a separate image,
procedure and grant. Never supply `InhibitedPairState` to a standalone
campaign. The following powered grants remain separate.

Before requesting **each** grant, check status, sync and validate the
published revision, run the bench lock trial and the
[debug adapter inventory](#pressure-performance-capture). Verify passive
qualification and restoration for the same image. Confirm LC-001, sole
Octopus on USB 3-1, unchanged wiring, both sensors, CP2102, empty gripper,
no heads or reagent, clear space and both syringes free to home. Begin at
ambient, extent switches released. Close apps and serial viewers. The
operator enables both regulator drives only after preflight, stays clear
with E-stop in reach and attends through automatic restoration. Reset and
venting must be safe with drives powered.

1. **Startup and vacuum.** Confirm the dry refuel path supports −1 psi
   and safe venting. An ordinary open-air confirmation is insufficient.
   Require `I authorize one attended regulator startup and dry refuel vacuum to -1 psi on LC-001`.
   Home both regulators. Enable both before targets, check position
   estimates, command print 1.0 psi then refuel 0.5 psi, stop, preset
   print 0.75 psi while stopped and restart. Enter vacuum once. This homes
   refuel, moves it vented to position 20,000 at 5,000 steps/s and targets
   −1 psi. Command ambient, exit vacuum with the normal syringe reset and
   verify return to +0.5 psi. No dispensing. This checks one app transition.
   The separate factory tests 2220 and 2221 characterize 20 cycles.
2. **Sustained dispensing.** Review startup and restoration first.
   Confirm both outlets unobstructed and open to air. Require
   `I authorize one attended 200-pair open-air dispense at 20 Hz on LC-001`.
   Home once, preset print/refuel 1.0/0.5 psi and enable. Verify widths of
   1,300/3,000 µs. Send one command for 200 alternating pairs at requested
   20 Hz. No staging, forced reset or automatic retry. Check progress,
   completion, 200 starts per valve and a minimum 25 ms between starts.
   The 30 s host deadline includes final status confirmation.

Use the same execution options as [2104](#lab-18-attended-open-air-2104)
with the selected candidate switch and a fresh UUID, operator, exact
confirmation and expiry up to 45 minutes including the 10-minute recovery
reserve. The pilot uses the normal app command path. **The 30 s timeout
is enforced by the host.** The controller receives a fixed count and
does not run the 2104 lease on an app command. On timeout the runner requests
GOODBYE to cancel and vent if authorized and connected. A lost connection
can leave a command running until completion or reset. Use the E-stop
immediately for unexpected motion, pressure or failure to stop. Do not
rely on a remote cancellation to stop the machine.

Review `timing.json`, the app report in the original roundtrip receipt,
`pressure-performance.log` and `debug-reader.stderr`. Require candidate SAFE,
the app handshake, ordered commands with acknowledgments and matching status,
orderly shutdown, a same-boot SAFE witness, three intact timing summaries,
verified released SAFE and final status. The app command uses a 1,000-step
home backoff with a 250-step endpoint. Position reports sample controller
estimates. Timer spacing and completed pair counts cannot establish fluid
delivery. Review sampling gaps, latency, memory and any unexpected resets
before proceeding. Use the existing session reconciliation and recovery
procedure on failure. Never replay an interrupted workload.

After verified restoration, the Windows timed wrapper joins the Pi app
evidence to the three recorder summaries. It runs the same Python assertions
as offline replay. The `hil` entry in `timing.json` records the plan and check
identity, app and recorder digests, stage observations and timing flags.
The app report retains its own verdict. A measurement or assertion failure
fails the campaign. A screening excursion returns exit code 2 with status
`review`. Keep the original record and resolve the finding before another
grant. Earlier captures without HIL identities remain readable offline only.
Reanalysis reads saved files and never reissues commands.

If the recorder rejects a sample before assessment, the campaign fails
even when the app completed all commands. The timed report can then lack
both `performance` and `hil`. For a complete capture with rejected samples,
`pressure_rejection` records the log digest, affected generations, counts
and maximum accepted sample gaps in port order. Replay validates the raw
log and reports the failure. An older failed report without a saved digest
cannot bind the recorder bytes and cannot become a pass. See the
[v3 diagnostics](hil_6e3d1_rejections.md). An archived v3 rejection requires
the saved digest and matching first-rejection record for replay.

[Pressure v4](hil_8e7e_recorder.md) adds shutdown context on the
independent logger. The preview build remains offline. The final v4
image remains bound to the historical app prerequisites. The decoder
checks image identity, numbered rows and observation times through CLOSED.

### Pressure v5 preparation

[HIL-9F](hil_9f_candidate.md) reserves the exact HIL-9E diagnostic
image in the contract used by the Windows supervisor and Pi worker.
[HIL-9G](hil_9g_c01.md), [HIL-9I](hil_9i_c02.md), [HIL-9K](hil_9k_c03.md),
[HIL-9M](hil_9m_c04.md) and [HIL-9O](hil_9o_d12.md) use one v5 decoder for
C01–C04 and D12 with exclusive pins. Keep all pins empty on integration.
The generic pilot, normal round trip, recovery release and inhibited pair
cannot use this image.
The [offline case reader](../tools/qualification/hil/README.md#pressure-v5-qualification-replay)
cannot grant admission.

### C01 on LC-001

The C01 scope permits two read-only watchdog samples, one conditional
installation of the exact reviewed [Pressure v5 build](hil_9g_c01.md), one passive suite
and v1.3.1 restoration. No intervening application reset, retry, second
suite, powered work or app launch is included. The pin starts empty.
A C01 pin cannot admit C02. An earlier paired run cannot qualify this build.

1. Review the [offline previews](../README.md#multi-candidate-safe-pilot).
   Require the exact digest and build stamp. Confirm a single untagged
   image-only commit over the reviewed integration. Only after owner
   approval may a bench-only child set `C01_PARENT` to that full stage ID
   in `tools/hil_pilot_contract.py`. Change only that line. Review the
   committed diff and repeat all previews. Only C01 may show admission.
2. After separate publication and checkout approval, publish only the
   reviewed bench branch. Reserve exclusive use of the development checkout.
   Run Status, Sync and Validate on the exact revision, then the
   [bench lock trial](#lc-001-bench-mode). Verify the released state,
   protected checkout, machine and external store, and the sole CP2102
   in `inhibited_observer` at that exact revision. A trial with the pin
   empty can check host readiness. Repeat on the approved revision.
   A failed trial or unresolved holder stops the campaign.
3. Obtain a fresh operator name and the following exact confirmation
   from the person attending through release restoration. Keep motor
   power inhibited throughout, both pressure sensors and the CP2102
   connected, sole Octopus on USB 3-1 and unchanged BOOT, RESET and UART
   wiring. Confirm clear travel, ambient pressure, released switches,
   head-free outlets, empty gripper, no reagent and safe reset and venting.
   Close Chromium, apps, updaters and viewers. Stay clear with the E-stop
   in reach and use it for unexpected operation.

   `I authorize a read-only watchdog option check and one passive C01 Production suite with motor power inhibited on LC-001`
4. Use the timed runner with `--c01-candidate` at the approved HEAD,
   the confirmed Pi host and SSH identity, a fresh run UUID, external
   evidence directory, explicit operator, confirmation, UTC expiry and
   `--execute`. The 45-minute maximum includes ten minutes for recovery.
   The owner needs at least 960 seconds of work time remaining before
   installation. The runner repeats preflight, passes the original
   released-state digest as `C01State` and checks final Status even on
   failure. Never substitute an old state, standalone service ID,
   `InhibitedPairState` or separate reader.
5. Require two matching software-start samples on the verified controller,
   pin startup, idle SAFE 30/30, 1054, 2210, 2090, the exact 1049 refusal,
   same-boot SAFE 30/30 and six complete v5 generations with zero starts.
   Match each HELLO and boot to the UART evidence. Require an EXIT
   summary with count zero, no regulator arm decisions, a matching status and observer
   inventory, 12 shutdown visits per generation, a complete reader drain
   and no rejections. Review the raw checks, timing, stacks, heap, reader
   log and diagnostics against the [assessment criteria](hil_8e7f_c01.md).
   A timing review blocks advancement. A failed check remains failed
   after successful restoration.
6. Follow the [original transaction recovery procedure](#pi-session-ownership-expiry-and-reconnect)
   for any interruption. An option refusal can require a release download.
   Lost target identity or uncertain worker cleanup blocks automatic writes.
   With no download request, require unchanged release, zero transitions,
   an empty request journal, restored access and independent Status.
   Otherwise require exact release readback, a later boot, SAFE 30/30, protected
   state, normal access and no remaining process. For C01 qualification
   require unchanged retained history through the final candidate SAFE.
   Compare the restored v1.3.1 boot to that witness using the
   [release startup checks](hil_8e5a_restoration.md). Require either a
   single pin boot with unchanged history or the fully corroborated
   two-boot software recovery. A counter increase alone is insufficient.
   Keep the original `roundtrip.json`, `timing.json`,
   Pi `c01.json` and journal. Unverified recovery blocks both applications.

### C02 on LC-001

[HIL-9I](hil_9i_c02.md) uses the [ten-pair sequence](hil_8e6_c02.md)
on the exact Pressure v5 image from HIL-9H. Preserve the original v4
[journal and review](hil_8e7g_c02.md#c02-qualification-decision).

1. Review C01 transaction `9c2beff2-4d58-450c-8a7e-6490db9ce8fd` and its
   verified v1.3.1 restoration at revision 772. Check both
   [offline previews](../README.md#multi-candidate-safe-pilot) on the clean,
   untagged image-only stage. Match the C02 prerequisite to the complete
   [reviewed record](hil_9i_c02.md#reviewed-c01). Both must be closed. Only
   after explicit approval of this stage may a bench-only child set
   `C02_PARENT` to the full stage ID in `tools/hil_pilot_contract.py`.
   Require exactly that one-line change, both passive pins empty and
   only C02 admitted. Leave the integration branch closed.
2. Obtain publication and shared checkout approval. Publish only that
   bench branch. Run Status, Sync, Validate and the
   [bench lock trial](#lc-001-bench-mode) on the approved revision.
   Verify the sole CP2102, protected checkout, store, released state
   and normal access after the trial. An intervening session, Pi reboot
   or changed C01 state stops this route. Never edit the journal.
3. Obtain a fresh operator name and the exact grant below. Confirm the
   sole Octopus on USB 3-1, unchanged BOOT, RESET and UART wiring, both
   sensors and CP2102 connected, both outlets unobstructed and open to
   air, no heads or reagent, gripper empty, pressure ambient, switches
   released, both syringes free to home and safe venting and reset.
   Close Chromium, apps, updaters and viewers. Enable both regulator
   drives only when safe after preflight. Remain present through
   restoration. Stay clear with the E-stop in reach. A lost link may
   leave motion or pressure active. Use the E-stop immediately for
   unexpected operation or failure to stop.

   `I authorize a read-only watchdog option check and one attended open-air C02 at 20 Hz on LC-001`
4. Use the timed runner with `--c02-candidate` at the approved HEAD,
   the confirmed Pi host and SSH identity, a new UUID, external output
   directory, operator, confirmation, UTC expiry and `--execute`.
   The 45-minute maximum includes ten minutes reserved for recovery.
   Allow at least 960 seconds of work time before installation. The
   grant covers two read-only watchdog samples, a conditional Pressure
   v5 install, idle SAFE, one 2149 SAFE probe and one 2149 FULL with
   both homes and ten dry print/refuel pairs at requested 20 Hz,
   1.0/0.5 psi and 1300/3000 µs. It includes debug capture and automatic
   v1.3.1 restoration with SAFE checks. Even an option refusal may
   require release recovery. No application reset, retry or app launch.
5. Inspect the [evidence checks](hil_8e6_c02.md#shared-lifecycle-and-powered-boundary),
   operator observations and final independent Status. Retain
   `timing.json`, `roundtrip.json`, the Pi's `c02.json`, raw item
   reports, recorder log, `debug-reader.stderr` and journal. The
   [C02 diagnostic check](hil_8e7a_diagnostics.md) expects both released
   home reports followed by regulator starts on ports 1 and 0. Treat
   missing, extra or malformed lines as a failure. Preserve the raw files.
   Check three v5 generations and all 36 visits using the
   [shutdown checks](hil_8e7g_c02.md#assessing-the-run). All three EXIT
   summaries must match the candidate boot and have count zero. Only
   FULL should show regulator arm decisions and dispense starts.
   Record a single verified [shutdown venting spike](hil_8e7g_c02.md#c02-shutdown-venting-note)
   in the C02 receipt under `details.vent_spike`. Retain its actual gap.
   All other rejections still fail. Independent timing flags still block a pass.
   Hold for owner review before advancing. On interruption follow the
   [original transaction procedure](#pi-session-ownership-expiry-and-reconnect).
   Unverified restoration blocks both applications.

### Four-well rehearsal boundary

[HIL-9T](hil_9t_four_wells.md) checks synthetic four-well commands,
checkpoints, Pause/Resume, queued status, history and v5 resource evidence.
Keep D04, F03 and F04 outside the live wrappers. Simulated D05 observations
cannot qualify a real task lifetime or a powered array.
[HIL-9U](hil_9u_array_fixture.md) records the proposed loaded water
fixture. [HIL-9W](hil_9w_array_integration.md) integrates both application
fixes and exercises the command and route checks in Windows simulations
only. That rehearsal starts with the head already assigned to the gripper.
[HIL-9X](hil_9x_rack_array.md) exercises pickup from position 1, printing,
park and return in Windows simulation. [HIL-9Y](hil_9y_rack_integration.md)
integrates the rack correction and verifies interruption handling offline.
[HIL-9Z](hil_9z_water_round_trip.md) rehearses the loaded Water route
on a shallow 384-well plate with history traffic and synthetic D05 scans.
Keep motion blocked and stop for Conary if clearance is uncertain. See
[Review Rack](rack_transfer_recovery.md). No Pi action or hardware
admission has been added. Verify the saved development binding, physical
orientation, clearances and loaded recovery before powered work.

[HIL-10A](hil_10a_water_geometry.md) verified the saved development
geometry read-only against the existing published checkout. The Windows
simulation checks each rounded motion endpoint and all four handoffs.
Refresh the binding and keep physical checks open. Rehearse the full
startup, shutdown and recovery sequence offline before considering a
single attended D04 session with D05 observations.

[HIL-10B](hil_10b_water_session.md) exercises one simulated owner and
one continuous app connection. The first Open precedes the confirmation
prompt. Require confirmed withdrawal and clearance before reset. A
missing shutdown reply fails the run even when the app reports a
disconnect. Physical operation and installed recovery remain outside
this Windows rehearsal.

[HIL-10C](hil_10c_attended_water.md) adds only a local
`--d04-candidate <HEAD> --dry-run` preview to the timed pilot.
The Windows mock uses the same attended work table and permission
checks as the Pi. It requires a verified return and a completed service
receipt before simulated restoration. A dry-session close cannot decide
whether a loaded head is clear. Leave D04 out of the live request schema,
the powered registry and the Pi launcher pending a reviewed recovery path.

[HIL-10D.1](hil_10d1_loaded_stop.md) adds a persistent rack hold to
the Windows rehearsal. A worker interruption can leave a head in the
gripper even after an application transfer completed. A matching release
alone cannot authorize recovery. An unresolved hold blocks another owner,
DFU and verified close. Stop for Conary if clearance is uncertain. Preserve
the original journal. No manual clearing or physical recovery is provided
by this milestone.

[HIL-10D.2](hil_10d2_rack_integration.md) binds the local D04 preview
to application source `0c3fad46`, including the HIL updater and R1.1.
Keep the v5 firmware and D03 evidence checks intact. A verified Home in
the application, even followed by a confirmed return, cannot settle an
unfinished HIL service. Do not start another session or issue a normal
disconnect to resolve an uncertain grip. Live D04 remains disabled.

[HIL-10E](hil_10e_water_application.md) rehearses the application UART
and an interrupted close with a disposable Windows journal. The app must
stop writing and its reader must exit before a simulated inspection.
The original owner records each interruption before requesting a decision.
Only an affirmative response bound to that stop, operator, session and
release allows a single simulated release restoration. Keep the failed
result and all rack and well evidence. Missing contact, an unresolved
grip, loss of the owner or incomplete restoration leaves recovery blocked.
There is no live prompt or manual journal release. Keep D04 outside the
Pi launcher and use the trained operator procedure for a physical stop.

[HIL-10F](hil_10f_development_water.md) exercises the saved-target
authorizer and persistent rack marker with a disposable development
store on Windows. A simulated session owner checks the worker and
recording before closing. Losing the worker at first Open leaves the
journal and rack hold for recovery. The simulated operator responses
cannot admit a Pi run. Rehearse with hardware disabled on an isolated
Pi copy before considering physical admission.

### HIL-10G Water rehearsal

[Water mode](hil_10g_pi_water.md) adds an offscreen simulation to the
no-hardware Launch wrapper. It reuses validation and the checkout,
environment and process checks. The private development copy must match
the complete selected inventory. The original store permits no changes,
including session files. The Pi supervisor saves separate
`labcraft.water_rehearsal` version 1 evidence with the normal replay
and a required simulated worker loss. Scripted decisions cannot approve
hardware. No firmware-state transition or actual recovery occurs.

### HIL-10H operator preparation

The [Water run sheet](hil_10h_water_run_sheet.md) specifies the
experiment-only nominal record and the four checkpoints. Water mode
accepts an optional named `-WaterReviewer` on the local Wayland desktop.
The name is bound to the simulated review and its evidence. It supplies
no attended authority. Stop, timeout, stale contact and uncertain
withdrawal leave the failed simulated session blocked. The separate
worker-loss control remains scripted. Physical D04 stays closed.

### HIL-10K application review

The [offline Resume review](hil_10k_water_resume.md) binds the D04 source
check to the application at `4853f71f`. Keep the two fresh reports for the
same completed dispense, including queue depth and both regulator activity
fields. The earlier Pi rehearsal is a historical control. The Water launcher
remains simulation only.

### HIL-10L connection and interruption

The [Windows connection rehearsal](hil_10l_water_connection.md) uses one
guarded fake UART. In the opt-in named stop simulation, the original
worker may retire its claim as `stopped` and send the fingerprint of
`d04_stop_v1` to the owner. Only a verified stop can advance to
`interrupted` and a fresh inspection for release-only recovery. The
print remains failed. A crash, missing evidence or uncertain clearance
keeps the hold. The installed helper, Pi Water launcher and D04 hardware
admission are unchanged. Never use a rehearsal receipt on LC-001.

### HIL-10M monitored Water adapter

The [offline integration](hil_10m_monitored_water.md) uses the existing
session owner, one candidate, a single D04 worker with concurrent D05
observations, and the owner's final close. A verified inspection can
allow release recovery after a deliberate stop. Uncertain clearance
keeps restoration blocked. A bad recording with a verified return
prevents print credit and still permits release recovery. Physical
admission remains closed. The Pi launcher and helper are unchanged.

### HIL-10N Water launcher and feedback rehearsal

Use the [HIL-10N procedure](hil_10n_water_launcher.md) for the v2 Water
rehearsal. It replays the four wells and five history phases, then verifies
a separate interruption. The simulation requires no installed helper update.
Physical admission stays closed.

### HIL-10O Water preflight

The [Water stage review](hil_10o_water_stage.md) applies to an unpinned
v5 stage over the reviewed application. The existing host-only lock trial
requires matching source and helper evidence, the last D03 report on this
boot, an idle reserved UART, the debug inventory and verified exit with the
D03 released state. The helper now requires a readable session journal and
resolved rack holds before returning normal access. Preserve any outstanding
hold. The rehearsal and physical admission are still separate.

### HIL-10P Water pilot

Follow the [single-session procedure](hil_10p_water_pilot.md) for the
separate Water parent and grant, Pi observations, Windows evidence and
stop rules. Keep the integration pin empty. An approved bench child must
preserve the entire staged tree except for that one pin. The D03 dry grant
cannot authorize Water. D05 runs during D04 without another installation.

At startup and after an interrupted transfer, validate the release tag
in the plan and its resolved commit in the recovery journal against the
same pinned v1.3.1 artifact. The lock trial and entry verify the
[reviewed Water history](hil_10p_water_pilot.md#after-the-hil-10r-refusal)
from D03 through both recoveries. Preserve the three failed attempts
and spent IDs. Confirm setup and attendance in the same chat grant after
preflight. Watch the Pi immediately for first Open, pickup and return.
The display and application workers must exit before releasing the
protected checkout. Verify returned access with the usual lock checks.

### Dry regulator rehearsal boundary

The [HIL-9A profiles](../tools/qualification/hil/README.md#dry-regulator-rehearsals)
are Windows simulations only. Their synthetic traces, including the shared
D01+D02 connection, cannot serve as Pi evidence, prerequisites or authority.
The installed helper and recorder image are unchanged.

[HIL-9C](../tools/qualification/hil/README.md#d03-vacuum-recovery-replay)
adds a Windows-only D03 revision. The synthetic EXIT record belongs to
the offline capture. Pressure v4 does not provide this record. The monitored
D03 action below requires Pressure v5 and cannot be appended to D12 or
credited from C03.

### Combined D01 and D02 on LC-001

[HIL-9O](hil_9o_d12.md) moves the HIL-9B dry session D12 to v5. Admission on
integration stays closed. D01 verifies syringe motion and D02 uses its final
home as the reference for positive pressure. They share a grant, one
candidate installation, one application connection, one recorder and one
restoration. There is no inter-test board reset, second attempt, dispense,
vacuum or automatic next session.

| Step | Required evidence before continuing |
| --- | --- |
| Review | Before pinning, confirm that both complete dry paths, sensors, travel and venting allow a 4.5 psi setpoint with transient margin. Hold if ratings or stop limits are unknown. Record both stop limits. [HIL-9P](hil_9o_d12.md#hil-9p-setpoints) uses onboard readings and visual motion and venting checks for functional evidence only. Retain exclusions in the [matrix](m9_qualification_matrix.csv). |
| Stage | For local review use the unchanged [Pressure v5 build](hil_9f_candidate.md) over clean integration with unchanged firmware and app sources. On a separate untagged bench branch change only the binary. Run the [five local previews](../README.md#multi-candidate-safe-pilot) and the inhibited pair before pinning. They must all refuse execution. Only after approval of that exact parent may a one-line bench child set `D12_PARENT`. Check the other pins remain empty. |
| Preflight | With separate permission to publish only the bench branch and use the shared development checkout, follow the [standalone checks](#standalone-pressure-v4-apps-on-lc-001) for Status, read-only predecessor, Sync, Validate and the host-only lock and CP2102 trial. Keep the drives inhibited. Check normal access was restored. |
| Attend | Obtain a fresh operator name, physical confirmation and the exact D12 grant below. Use the timed runner with `--d12-candidate` at the approved tip, unique session ID, external evidence folder, confirmed Pi connection, operator, confirmation, expiry and `--execute`. The PowerShell action is `Attended-D12`. |
| Install | Verify the original C04 journal and released state again under the bench lock. Require attendance and at least 1,220 seconds of work budget before installation. Read the watchdog option twice. A refusal can still require release recovery. Require verified installation and idle SAFE before any application work. |
| D01 | Home both to 250. Reset print to 500 with refuel fixed at 250. Reset refuel to 500 with print fixed at 500. Home both to 250 again. Confirm ambient and regulation off. A syringe reset is a queued absolute move. |
| D02 | Enable both without motion. Hold 1.0/0.5 psi for at least 15 s after settling. For print and then refuel, exercise 0.30, working, +0.01 trim, undo, 2, 4.5, 2 and working psi. Pause once during the upward refuel correction to 2 psi. Require the same pending sequence and three stationary paired observations with both drives inactive before Resume. Return each port to ambient and disable both. |
| Close | Confirm normal GOODBYE, the same-boot SAFE witness, drained debug capture and independent replay. Require v1.3.1 restoration, SAFE 30/30, normal device access, unchanged protected state and final independent Status. Retain the original journal, `timing.json`, `roundtrip.json`, `d12.json`, app events, diagnostics and operator observations. Resolve timing flags by review. No rejected pressure samples are accepted. |

**Physical check.** Confirm one Octopus on USB 3-1, unchanged BOOT, RESET
and UART wiring, sensors and CP2102 connected, released switches, ambient
pressure, empty gripper, no heads or reagent and clear travel for both
syringes. Confirm the approved dry path on each port, including safe
venting and reset with the drives powered. Close Chromium, apps, updaters
and viewers. Enable both regulator drives only when safe after preflight.
Stay clear through restoration with the E-stop in reach. A lost link can
leave commands running. Use the E-stop immediately for unexpected operation
or failure to stop.

The operator sentence for a future run is
`I authorize a read-only watchdog option check and one attended dry D01 and D02 session with setpoints up to 4.5 psi on LC-001`.

The session limit is 45 minutes including ten minutes reserved for recovery.
The 26 stages budget 375 seconds inside a 450-second worker. Allow 380
more seconds for the witness and collection and 390 for installation.
The exclusive reader limit is 1,260 seconds. A missed Pause window stops
the sequence. On interruption use the [original transaction](#pi-session-ownership-expiry-and-reconnect).
Unverified restoration blocks application use.

**C04 prerequisite.** The owner accepted functional evidence from v5 C04
`29aba26c-a0ea-4213-b6f4-8eba7a4f30e6` at `7dfdb112`. All 200 pairs
completed. Keep the failed journal, receipt, 88.501 and 87.945 ms status
gaps and deferred review. No separate post-run observation was recorded.
[D12_PRIOR](hil_9o_d12.md#reviewed-predecessor) binds that exact run and
restoration. Require it as the immediate closed predecessor on the same Pi
boot. A reboot, later session or changed state requires review.

The [D12 evidence notes](../tools/qualification/hil/README.md#monitored-d01-and-d02)
describe the limits of serial observations. D03 remains separate.

### D03 dry vacuum hold on LC-001

[HIL-9Q](hil_9q_d03.md) uses the same reviewed v5 image and single-app
workflow with one Recovery dialog session. The integration pin stays empty.

1. Verify the exact closed D12 review, receipt, unchanged released state
   and current Pi boot. A later session, reboot or mismatch requires review.
   Require owner approval of the binary-only parent before setting
   `D03_PARENT` in a one-line child on the dedicated bench branch.
   Keep every other pin empty. Check C01–C04, D12, D03 and inhibited-pair
   previews before and after pinning. Only the pinned D03 may admit.
2. With publication and shared checkout permission, use the same inhibited
   preflight as D12. Verify the immediate predecessor read-only, run Status,
   Sync, Validate and the host lock and CP2102 trial. Confirm normal access.
3. Confirm a fresh operator, the physical check above and the
   [dry fixture limits](hil_9q_d03.md#fixture-and-pressure-limits).
   Observe both syringes and venting. Stay through restoration. The
   operator sentence for one run is
   `I authorize a read-only watchdog option check and one attended D03 dry refuel vacuum hold at -1 psi for 60 seconds on LC-001`.
4. Use the timed runner with `--d03-candidate` on the approved tip,
   confirmed Pi connection, unique session ID, external evidence,
   operator, fresh confirmation, expiry and `--execute`. The corresponding
   PowerShell action is `Attended-D03`. The 45 minutes include ten minutes
   reserved for recovery. Verify the predecessor again under lock, two
   read-only watchdog samples, conditional installation, entry SAFE, D03,
   same-boot SAFE witness and debug drain. A refusal can require release
   recovery. Do not repeat, reset between stages or substitute another case.
5. Require v1.3.1 restoration, SAFE 30/30, restored access, unchanged
   protected state and independent Status. Retain the journal, timings,
   app UART and diagnostic bytes, v5 capture, D03 replay, release evidence
   and operator observations. Preserve timing flags for owner review.

<a id="standalone-pressure-v4-apps-on-lc-001"></a>

### Standalone Pressure apps on LC-001

[HIL-9K](hil_9k_c03.md) and [HIL-9M](hil_9m_c04.md) use the same
v5 candidate for C03 and C04. Each requires its own predecessor review.

HIL-8H reuses the monitored installation, watchdog check and verified
release from C01 and C02. The operator grant must match one action. Keep
the regulator drives inhibited for setup and preflight. The two app cases
require separate installations and restorations. The paired simulator
cannot admit a machine run.

| Case | Timed choice | Required predecessor | Only permitted work |
| --- | --- | --- | --- |
| C03 | `--c03-candidate` | [Owner-reviewed v5 C02](hil_9k_c03.md#c02-decision) | Home both, exercise independent targets, stop and restart, enter dry refuel vacuum once, return to ambient and +0.5 psi, then stop. Zero dispense starts. |
| C04 | `--c04-candidate` | [Owner-reviewed v5 C03](hil_9m_c04.md#c03-decision) | Home both, preset 1.0/0.5 psi, enable, set 1,300/3,000 µs and request 200 dry pairs at 20 Hz once. |

1. Start from a clean integration commit with all pins empty. Stage only
   the [reviewed v5 image](hil_9f_candidate.md) on a separate untagged
   bench branch. Check the [five previews](../README.md#multi-candidate-safe-pilot)
   and the inhibited pair locally. All must refuse execution.
   Keep the v5 predecessor records `C03_PRIOR`, `C04_PRIOR` and
   `D12_PRIOR` separate from historic v4 records. After explicit approval
   of the exact stage only, set its full commit ID in `C03_PARENT` or
   `C04_PARENT` as the only changed line on a bench-only child.
2. With separate publication and checkout approval, push only the bench
   branch. Check Status, the immediate predecessor in the read-only Pi
   journal, Sync, Validate and the [bench lock trial](#lc-001-bench-mode).
   Verify normal access after the trial and the same CP2102 and released
   state. The owner rechecks the last closed session under lock. A Pi
   reboot, another session or any changed predecessor requires review.
   For C03, preserve the v5 C02 failed journal, complete review receipt
   and both owner-accepted timing flags. Require the exact report and
   reconstructed receipt in [the decision record](hil_9k_c03.md#c02-decision).
   The historical v4 C02 exception with an absent receipt cannot qualify.
   For C04, require the [exact C03 failure](hil_9m_c04.md#c03-decision)
   with no receipt, the verified app evidence and restored baseline.
3. Obtain a fresh operator name and the exact grant for that case only.
   Confirm sole Octopus on USB 3-1, unchanged wiring, both sensors and
   CP2102 connected, no heads or reagent, gripper empty, ambient pressure,
   released switches, clear travel, both syringes free to home and safe
   reset and venting. C03 requires a dry path safe for -1 psi. C04 requires
   both outlets unobstructed and open to air. Close Chromium, apps,
   updaters and viewers. Enable both regulator drives only when safe.
   Stay clear and present through restoration. Keep the E-stop in reach.
   A lost link can leave a command running beyond the host deadline.
   Use the E-stop immediately for unexpected operation or failure to stop.

   - C03 · `I authorize a read-only watchdog option check and one attended C03 startup and dry refuel vacuum to -1 psi on LC-001`
   - C04 · `I authorize a read-only watchdog option check and one attended 200-pair open-air C04 at 20 Hz on LC-001`

4. Use the timed runner with the matching choice, approved HEAD, confirmed
   Pi host and SSH identity, fresh UUID, external evidence directory,
   operator, exact confirmation, UTC expiry and `--execute`. The 45-minute
   maximum includes ten minutes reserved for recovery. The owner requires
   1,110 seconds of work budget before installation. One exclusive reader
   covers the idle SAFE, the app and same-boot SAFE witness. Two read-only
   watchdog samples precede the candidate download. A refused option
   check can still require release recovery. No application reset, retry,
   second item or automatic progression is available.
5. Check restoration to v1.3.1, release SAFE 30/30, restored access,
   unchanged protected state and independent final Status. Keep the
   original journal, `timing.json`, `roundtrip.json`, `c03.json` or
   `c04.json`, app events, witness, recorder and diagnostics. Record the
   operator's observations. Review the [app checks](../tools/qualification/hil/README.md#standalone-pressure-v4-simulation)
   and any timing flags. Every rejected app sample fails. For C03 require
   the [complete monitored EXIT](hil_9k_c03.md#evidence-for-a-later-attended-run).
   For C04 check [all 400 completions](hil_9m_c04.md#c04-scope) and the
   three empty EXIT summaries. On interruption use the [original transaction](#pi-session-ownership-expiry-and-reconnect).
   Unverified restoration blocks application use.

#### C03 review for C04

See the [current v5 decision](hil_9m_c04.md#c03-decision). The following
record applies only to the earlier v4 campaign.

On 21 December 2026, Conary attended LC-001 session
`f9d6187b-47bf-4ce4-8649-67cf1365c1f0` on bench commit
`809675beceaa2df88ee0080c34e8d23c84f9fbaa`. All 15 commands and 11
checks passed. The final three readings at the −1 psi vacuum setting
were −0.880, −0.908 and −0.922 psi, within the existing 120-count
observation limit. Both channels recorded zero rejected samples and
zero dispense starts. The independent replay matched the journal
receipt and all eight original Pi files. No timing flags remained.

The Pi closed the session after restoring v1.3.1 at revision 764.
Release SAFE passed 30/30 and normal access returned. Conary reported
normal sound and no intervention and requested C04. This satisfies
the C03 prerequisite only for the same Pressure v4 image. The
[review record](../tools/hil_pilot_contract.py) binds the session,
commit, image, grant, journal, released state and replay. C04 still
requires its own image-only stage, owner-approved pin, preflight and
attended grant.

### Inhibited pair on LC-001

The [HIL-8D.2 bench review](hil_8d1_inhibited_pair.md#hil-8d2-bench-review)
covers one installation, two passive service suites, one intervening
application reset and one verified v1.3.1 restoration. This engineering
demonstration earns no C01 or M9D credit. Keep the powered workflows
separate. Never use a manual reset or a second launch to continue.

The [v2 startup policy](hil_8d1_inhibited_pair.md#hil-8d2c-startup-and-watchdog-checks)
supersedes the first trial's software restart expectation. Use only a newly
reviewed candidate and matching helper. Follow the
[HIL-8D.2e verification plan](hil_8d1_inhibited_pair.md#hil-8d2e-candidate-and-guarded-verification).
A host lock trial cannot confirm the board's watchdog option. The
[v3 plan](hil_8d1_inhibited_pair.md#hil-8d2f-read-only-watchdog-check)
requires two matching read-only F446 option uploads before the first
download. A failed check stops candidate work and can still require
release restoration. Loss of target identity blocks automated writes.
Both startups must report a pin reset without recovery. All four candidate
SAFE reports must show 4/4
live, armed, zero current status and zero new sticky events. Preserve
`baseline_evidence` with the original state and SAFE bytes. Windows
rechecks both against preflight. Any unexplained change from that recorded
history stops the test. Release restoration still uses the v1.3.1 checks.

1. Use the [local preview](../README.md#multi-candidate-safe-pilot) on
   the clean reviewed bench commit. Require `admitted: true`, the exact
   Pressure v3 digest and stamp in the review, its reviewed parent and
   the fixed order. A blank parent means admission remains closed.
2. Only with publication and Pi preflight authorization, publish that
   exact bench branch, obtain exclusive use of the development checkout,
   run Status, Sync, Validate and [the lock trial](#lc-001-bench-mode)
   from that checkout. On the pair image the lock trial automatically
   includes the [observer preflight](hil_8d1_inhibited_pair.md#hil-8d2a-observer-preflight).
   Require exit code zero, `inhibited_observer.commit` equal to the bench
   HEAD, one `inhibited_observer.adapter` and verified exit on the original
   release. A missing proof, warning or holder stops the trial. Inspect
   both the error and the exit receipt. Do not open a port to diagnose it.
   Verify the approved machine, release and external data binding before
   requesting the fresh attended grant. A separately approved rehearsal
   can also run this trial with the image staged and admission closed.
   Repeat on the final admitted commit before any attended session.
3. Require the operator's name and this exact confirmation for one run.
   `I authorize a read-only watchdog option check, two passive Production suites and one application reset with motor power inhibited on LC-001`.
   Confirm both motors stay inhibited through restoration, the sole Octopus
   remains on USB 3-1 with unchanged BOOT, RESET and UART, both sensors and
   CP2102 connected, outlets head-free, no reagent, gripper empty, switches
   released, pressure ambient and venting and reset safe. Keep apps, updaters
   and serial viewers closed, the area clear and the E-stop in reach.
   Stay at the printer and use the E-stop for unexpected operation.
4. Use the timed runner with `--inhibited-pair-candidate` and the full
   bench HEAD, a new UUID and external evidence root. Supply the confirmed
   Pi host, SSH identity, fresh operator and confirmation, UTC expiry and
   `--execute`. The 45-minute maximum includes ten minutes for recovery.
   The runner repeats preflight and passes the released-state digest as
   `InhibitedPairState`. The owner manages both readers and the single
   reset. Never start a parallel reader or supply a standalone service ID.
5. A watchdog skip, missing or extra boot, wrong cause, pressure excursion,
   lost contact or conflicting evidence stops further work. Follow the
   [session recovery procedure](#pi-session-ownership-expiry-and-reconnect)
   with the **original** transaction. For a stop before any flash request,
   check the empty journal request list, zero transitions, matching
   `unchanged_release_sha256`, bench exit and independent release status.
   The session failed and earned no SAFE result. Once a request exists,
   require verified release restoration, SAFE 30/30, normal permissions,
   unchanged protected state, no remaining
   processes and final independent status. Unresolved recovery blocks both
   applications. Retain both raw logs and reset reports, the journal,
   `roundtrip.json` and `timing.json` for review. Assess actual elapsed time
   and setup overhead separately. A restored failure still fails.

### LAB-18 attended open-air 2104

The ordinary timed pilot requires the `timer_2104=1` image marker and live probe before an open-air run. [PressureHome](#reduced-threshold-automatic-home) uses a mutually exclusive marker and grant. Earlier reports without timer evidence remain historical. Keep their original verdicts. A new candidate needs a separate review of its passive image pin before use.

Each successful start sets the next paired deadline. At 20 Hz, print and refuel starts must be at least 25,000 µs apart. Refuel preparation may start 2 ms early. The final eligibility check still requires fresh pressure, both timers idle and the full interval elapsed. A pressure wait can lengthen the train. The firmware checks the stopped one-shot and update flag, including the final pulse. The existing pressure recovery trigger remains independent of that completion check. In queued traces, `pulse_end` marks observation of completed timer operation. It cannot establish electrical edge time, physical valve motion or liquid volume.

Each queued result includes the wrapping TIM5 timestamp `start_us` and the timer completion observation `done`. The reader checks all 20 completions and 19 intervals and compares elapsed time on the two clocks. It reports `min_start_gap_us` and `completed_timers`. A full idle capture can retain raw trace frames with a failed spacing verdict. Inspect the original collector report and log. A failed train admits no repeat. A valve timer failure inhibits dispatch and resume. Clear cancels queued work and requires settled tasks and idle timers before it releases the latch. Do not replay interrupted work automatically.

The open-air version of test 2104 uses the existing interleaved production dispense queue. The pressure-regulator home routine references the print and refuel syringes and checks both home outcomes. Targets are 1.0 psi print and 0.5 psi refuel. The train requests ten alternating cycles at 20 Hz, with print and refuel pulse widths of 1,300 and 3,000 microseconds. A head-free outlet vents to atmosphere on each pulse. Fresh pressure below the target band can legitimately delay subsequent pulses.

The optional FULL firmware selector 2149 enters these operations directly. It records initial pressure settling on each channel, readiness before and after the refuel quiet delay, and the MCU timer-start tick at each pulse. The initial pilot allows up to 15 seconds for each setpoint, 15 seconds for readiness at each pulse and 90 seconds for the complete train. Each wait ends as soon as the regulator is ready. These are provisional limits for the head-free fixture. Record which limit fired if the train cannot complete. The 20 ms sample age rule applies at every start. The historical slip and pressure-recovery counts remain diagnostic observations on this fixture. On exit, the MCU cancels incomplete dispensing, pauses regulation and checks for closed regulator valves and an idle printer. The normal GOODBYE shutdown vents, disables the motors and closes the regulator valves.

Inspect a collected JSON report on Windows with `env\Scripts\python.exe tools\pressure_cadence_report.py <report.json>`. It checks the ordered result inventory, handshake, 20 successful alternating starts, per-start age and wait accounting. It reports lateness against both the current scheduled pulse and the original 25 ms spacing, so rebasing the scheduler after a slow recovery cannot hide accumulated delay. Times with fresh but unready pressure, times with a stale sample as the only observed blocker and times with overlapping or unknown conditions have distinct totals. A wholly healthy train can report zero freshness waits. Timer-start timestamps describe MCU command timing. Droplet delivery requires a separate physical measurement.

The separate `Attended-2104` entry point defaults to one train on LC-001. At entry the attending operator confirms both pressure sensors are connected, no head is fitted, the unobstructed outlets can vent safely, pressure starts at ambient, the regulator drives can home, the gripper is empty, the envelope is clear and the emergency stop is within reach. The fixed Octopus, Pi USB port 3-1, BOOT/RESET and UART connections must stay in place. Reset and vent must be safe throughout. Grant at most 45 minutes and reserve the last ten for recovery.

Prepare an untagged bench-only child of the reviewed Windows revision with only `firmware/artifacts/LabCraft_firmware.bin` changed to the verified Pressure output from that source. Compare the committed blob to the build and retain both hashes externally. Keep Production on the integration branch. Preview locally before publishing the candidate. A tagged release, an ignored file and a working-tree edit cannot substitute for a candidate. The passive and open-air grants remain separate.

Dry-run the exact untagged build with the existing Windows command:

```powershell
$candidate = git rev-parse HEAD
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --pi-host $piHost --run-id $runId --dry-run
```

For example, preview four trains on Ethernet entirely offline with

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --pressure-trains 4 --pi-host 192.168.0.78 --run-id $runId --dry-run
```

For an approved session, replace `--dry-run` with `--execute --operator $operator --expires-utc $expiresUtc --ssh-identity-file $key --output-root $evidenceRoot --attended-confirmation $confirmation`. Use the operator's current confirmation for this fixture. For one train the accepted text is `I authorize one attended open-air 2104 on LC-001`. For 2–10 trains, supply `--pressure-trains N` (wrapper `-PressureTrains N`) and replace N in `I authorize N attended open-air 2104 trains on one image on LC-001` with the exact count. The grant covers one image and workload. Changes of candidate, fixture or count require a new grant. Take expiry from the grant time. The command runs status, isolated sync and validation, writer exclusion, one candidate flash and strict SAFE, then repeats the probe, FULL train and verification. It finishes with verified v1.3.1 restoration, SAFE and final status. The v1.3.4 tag carries the same firmware bytes. Check installed identity and recovery evidence independently before activation.

The Pi consumes a fresh SQLite permit before each FULL START. Every SAFE probe must first return the expected 2104 trace capability, build stamp and retained MCU boot count. Repeats also require the live Pressure capability. The MCU emits build and boot again and waits for the first run-specific RESUME before homing. The Pi renews permission on correlated progress frames while the grant is active. A 1.5-second MCU deadline stops admission at the timer and cancels the diagnostic if renewals cease. The Windows command sends a heartbeat on the existing SSH connection. EOF or three seconds without a heartbeat requests closure. The Pi owner survives the client to perform recovery. A reset, fault, incomplete trace, failed shutdown or insufficient time ends the series. A failed train keeps its failed verdict after successful restoration.

After idle, the Pi validates the trace export before permitting another train. Windows replays it and checks hashes and unique run IDs. Both regulators operate on every train. Pressure records one detailed channel at a time, starting with refuel and alternating with print. Each train rehomes both syringes. Home results include controller start, seek and backoff steps, release time and endpoint. The report includes elapsed milliseconds to software movement and to rises of one and five raw sensor counts during initial settling. A value of `-1` means unavailable. Those counts are observations for comparison with idle noise. Pulse positions and vent GPIO state describe commands. They cannot prove mechanical motion or delivery. These trains do not stage a syringe near its limit or qualify automatic homing during dispensing.

Use the original roundtrip receipt with `-StatusOf` or `-CloseOf` for reconciliation or revocation. An emergency stop takes priority over software close. Raw probe, pressure results and any crash checkpoint are under the external Pi session's `attended-2104` directory. The Windows report includes the timing analysis and final released-state proof. The initial session qualifies only this fixture and workload. [Session capability design](hil_development_cycle_audit.md)

#### Reduced-threshold automatic home

M1B.3A uses a bench-only child carrying the exact PressureHome build pinned as `REDUCED_HOME_IMAGE`. Use the normal preflight, writer exclusion, release recovery and attended fixture rules above. Start with the separate passive service check on this candidate with motor power inhibited. Review restoration and status before enabling the two regulator drives. Keep both outlets empty and unobstructed. Never fit a head or move a syringe by hand for this test.

Preview each stage offline from the clean bench revision with a unique run ID.

```powershell
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --production-service-candidate $candidate --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --reduced-home --pressure-trains 1 --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --reduced-home --pressure-trains 2 --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run
```

For attendance and recovery, use the same execution options and time bounds as the ordinary pilot. The wrapper forwards `-ReducedHome`. The open-air grants are distinct.

1. `I authorize one attended reduced-threshold refuel home during 2104 on LC-001`
2. After reviewing the first trace, operator observations and released-state proof, obtain a new grant. `I authorize two attended reduced-threshold 2104 trains, refuel then print, on LC-001`

The exact image, SAFE probe and FULL admission must agree on the mode. The live marker is `home_2104=1` with `pr_qual=1`, `trace_2104=1` and the channel bound to that train's permit (`h_port=1` refuel, then `0` print). A reboot or incorrect order blocks continuation. The ordinary timer-only grant cannot run this build. No automatic retries.

Each train uses the normal two reference homes, pressure targets, widths and ten alternating pairs. During setup and before the automatic trip, controller positions are limited to 12,750 print and 7,400 refuel. The selected first pulse must be inside 11,000–12,200 print or 5,800–6,800 refuel. The diagnostic observes one early crossing 120 steps above that position after two to eight completed pairs. It checks that both selected limit inputs and the vent are inactive before invoking the existing step-limit path. The normal home routine owns the return stroke. There is no write to the 100,000-step limit, real position counter or switch inputs. A missing crossing stops the trial before pair nine. The queued train has a 12-second deadline. This limit is specific to the bench workload.

Only after the refuel trigger, the revised PressureHome build allows print to reach 13,150 steps for the remainder of that trial. Refuel stays capped at 7,400. When testing a print home the print cap remains 12,750. The summary reports the resulting print limit as `pcap`. The offline reader uses the original bounds before the trip and for historical captures without this field. See [the first hardware observations](tmc2208_production_reliability_plan.md#1b3a--early-step-limit-home).

The first seven pulse results carry the automatic home observations as `h_*` metrics. The offline reader reports completed pairs, milliseconds from trip to closure and closure to fresh readiness, delay to the next selected start, and whether the partner resumed first. Both starts are forbidden until the home closes the vent. The unaffected print channel can then run on its own readiness while refuel recovers. Require a fresh selected sample after closure within the default target band and before its next start. The detailed recorder samples every other control iteration outside the blocking home. Require a pressure drop in the recovery interval, ten matching start/end event pairs on that channel, the full timer evidence on both channels and idle teardown. Treat truncated or ambiguous records as failures. On any failure stop, retain evidence, restore the released image and require SAFE 30/30 and final status. Do not proceed to full stroke or switch qualification.

**Failure evidence.** The controller latches the first guard observation while the trial is active. In a failed 2104 summary, `why` identifies the cause, `ch` is the affected port (0 print, 1 refuel), and `pos` and `cap` are controller steps. `at` is the wrapping HAL tick in milliseconds. `age`, `valid` and `live` describe the sample age in milliseconds, validity and session authority. Only interpret the age with a valid sensor. `started` and `done` are timer counts at the fault. `was` is the pre-failure phase (1 train, 2 homing, 3 recovering, 4 ready). The last timer may finish between this observation and idle teardown. Its completion cannot erase the fault.

Once the printer, valves and regulators are idle, a frozen recording can be exported with a failed verdict while authorization and safety checks remain valid. Abort, lost authority, unsafe teardown or unavailable data can prevent export. Windows preserves the raw report inside the roundtrip receipt and records the failed train separately in `failed-pressure-2104.json` under the session root. `timing.json` records the path and digest or the extraction error. The diagnostic file distinguishes a captured trace, a recorder at capacity, an absent trace and unusable chunks. The original failure remains authoritative. Do not treat these observations as a passing train or automatically repeat the trial.

### Staged automatic home

LAB-119 is an attended LC-001 **bench-only** test. The two single-channel images each require their own inhibited service check and powered grant. Use refuel first. Review that result and restored status before starting print. Each image must match its pinned SHA-256 in `tools/hil_pilot_contract.py`. The app stays closed, the gripper empty, the work area clear and the E-stop accessible. Keep both outlets head-free and unobstructed, both pressure sensors connected, both syringes free to home and the shared TMC2208 wiring unchanged. Keep the same sole Octopus on USB 3-1. Follow the [attended workflow](#lab-18-attended-open-air-2104) for operator, identity, expiry, heartbeat, recovery and evidence.

Preview locally from the corresponding clean bench branch. Set `$port` to match its image. These commands do not access the Pi.

```powershell
$port = 'refuel'
$candidate = git rev-parse HEAD
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run --production-service-candidate $candidate
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.78 --run-id ([guid]::NewGuid().ToString()) --dry-run --open-air-candidate $candidate --staged-home $port
```

1. With motor power inhibited throughout, run the approved passive suite. Leave both extent switches released. No manual switch access or timed prompt is needed. Check sample timing (1054), pressure at ambient (2210), TMC2208 initialization (2090) and rejection of 1049. Keep power inhibited through release restoration.
2. Review the passive result, verified release and final status. The Pi requires the immediately preceding session to have closed on the same boot with all four passive checks passed on the same machine, commit and image, and verified restoration. With a separate attended grant, enable both regulator drives using the normal procedure. Keep hands clear throughout. Both extent inputs must be released before either initial home. Never manually operate the switches during a powered trial.
3. The existing 2149 SAFE probe and FULL admission both require the matching `limit_2104` and `l_port` markers. Home both regulators. Keep the other regulator idle. Vent the selected channel for at least 250 ms at ambient pressure. Move from the home backoff position 100 to **absolute** position 70,000 at a requested 5,000 steps/s. Require a completed direct move with matching step counts, no contact and a stationary low STEP output within the 25-second move budget. Close the vent and allow at most 15 s for 100 ms of stable pressure. The revised print image requires the target ramp to finish and fresh readings within 2,468–2,556 counts (about 1.0 ±0.05 psi). An ordinary excursion restarts only the 100 ms interval. Refuel requires normal readiness within 2,067–2,083 counts. Early contact, stale or rejected pressure, and unsafe pressure stop the test. Stay below position 95,000 through the first pulse start.
4. Pulse only the selected outlet at a requested 20 Hz. Print uses 1.0 psi, 2,500 µs and a maximum of 1,300 starts. Refuel uses 0.5 psi, 3,000 µs and a maximum of 1,000 starts. Both have an 80 s train limit. The three required starts after recovery count toward both bounds, so at most 1,297 print or 997 refuel pulses can complete before the home in a passing run. Stop on lost progress, stale or unsafe pressure, loss of authority, failed timer, wrong input or ambiguity. Inhibit further STEP toggles on contact or at position 100,000. Require one matching natural automatic home, a pause and vent, switch release, a return to 100 within 12 s, fresh pressure recovery within 10 s and three completed continuation pulses. Never extend travel to force a switch.
5. The 2104 summary counts timer starts and completions. `after` counts completed pulses before the home. `origin` is 1 for the normal step limit and 2 for confirmed switch contact. Results 2150–2152 record the three subsequent starts plus setup, trigger and recovery data. Only the initial print `settled` observation uses ±44 counts. Every print timer start and the post-home `sample` require normal readiness within 2,508–2,516 counts. The pressure trace starts at the trip. The regulator cannot sample during its blocking home. Both readers verify the pressure drop following closure and the three resumed pairs of start/end events. Inspect the raw receipt on failure. A failed or ambiguous record cannot qualify either trigger. Controller position is an estimate. The tests do not measure physical displacement or ejected volume.
6. Stop on failure. After every session require exact release restoration, SAFE 30/30 and an independent final status. Follow the recovery procedure above if any of these is missing. Never merge either bench artifact into a release.

### Multi-candidate SAFE pilot

The [Windows wrapper and session commands](../README.md#multi-candidate-safe-pilot)
bind the target UUID, absolute expiry, operator, two commit/image pairs and tagged
release. Each candidate comes from an immutable ancestor of the pushed supervisor
revision with the reviewed SAFE handlers. Both candidates and the release must
have distinct embedded build stamps. The Pi pins the supervisor's DFU helper,
HIL shell, collector, validator, state code and images outside both checkouts.

Before requesting a physical grant, use `Pilot-Lock-Status` against the deployed
checkout. Each result includes its installed and reviewed SHA-256. The pilot
repeats that check under its exclusive lock before changing firmware state or
opening GPIO. LC-001 can also qualify the reversible host policy below. The synced
development checkout and the protected deployment have independent revisions.
Production app startup and the updater share the lock for their lifetimes.
The repository's automatic DFU, manual DFU and reset entry points take the
same lock. The owner issues one single-use permit per request, bound to
the exact staged image. It records the permit's digest before starting DFU.

On the first candidate, the wired board's BOOT/RESET sequence must produce a
single STM32 ROM device. Each download selects its serial, physical USB port,
DFU-mode VID/PID (`-d ,0483:df11`) and flash address.
See the [dfu-util device and serial selectors](https://dfu-util.sourceforge.net/dfu-util.1.html).
A restore can recover a board still in ROM at the
previously witnessed serial and port. After each download, strict SAFE 30/30,
correlated host teardown and UART result 1006 (`fw_build_info`) must agree with
the image before the worker records an installed role. The build stamp
distinguishes the approved images. Git and SHA-256 identify their full bytes.

On LC-001, the ROM reports the shared descriptor `STM32FxSTM32`. The
`Safe-Pilot -BenchMode` grant binds the LC-001 machine UUID, the attended
Octopus on Pi port `3-1`, its wired BOOT/RESET and UART, and release `v1.3.1`.
The operator keeps this fixture and cabling under observation. A physically
substituted, identically programmed board on the same wiring cannot be
distinguished by this descriptor or by matching firmware bytes.

Candidate entry requires an empty STM32 ROM inventory before the wired reset.
The worker then checks that exactly one ROM appears with the recorded port,
bus, descriptor, revision and restricted usbfs access. It reads flash starting
at `0x08000000` for the full length of the expected installed image.
The expected predecessors for A, B, A and restoration are the release, A, B
and A respectively. A crash after downloading A still permits this check.
Both the read and the write select the DFU VID/PID, port, serial and USB
device number. The worker rechecks the enumeration after readback and
revalidates the live permit immediately before download. Device numbers can
change at the next deliberate reset. A target refusal or ambiguous transfer is
recorded in the Pi journal and prevents an automatic write to a replacement,
including during closure. The stage receipt records the predecessor SHA-256
and device number. The stage log records bytes read and elapsed milliseconds.
During the earlier release-only recovery, 367,968 bytes matched v1.3.1 in
6.45 seconds. The physical pilot will measure the cost on each candidate.

The normal order is A, B, A, release. A captured in-test reset on the first A
may proceed to B if the crash checkpoint matches the run, the controller is
still identified, the physical setup remains inhibited and the worker has
verified process cleanup. The owner then restores the release and preserves
the failed A verdict. Identity loss, missing evidence or expiry ends candidate
admission. A verified target and sufficient remaining authority are required
for recovery. Otherwise the journal leaves the printer in recovery-required.

Use the per-stage DFU, collector and validation timings, lock acquisition time,
and `preflight.pilot_preparation_ms` to account for pilot overhead. The Windows
report also records the observed crash-to-corrected-SAFE interval for an eligible
retest. Record operator time, approval, first setup and sync separately for
LAB-84. The first pilot exercises the optimized leg. The matched legacy controls
and owner review are part of the later benchmark.

### LAB-84 matched legacy comparison

The optimized reference on LC-001 is session
`46a905c8-38b6-47ce-9a41-5c514cfa0f01` at supervisor `d2537f03`.
It used A `0d6cf2b6`, B `6daeddb7`, A, and release `v1.3.1`. Four
downloads passed strict SAFE 30/30. The wrapper measured 259.788 s. The
first and final host status receipts were 325.114 s apart. The three
candidate stages took 63.600, 63.607 and 63.804 s. The four wired
identity/readback checks together took 26.174 s.

The [comparison command](../README.md#lab-84-matched-legacy-comparison)
runs the legacy restoration cadence on the same protected host, wired
fixture, artifacts and SAFE inventory. Each of the three roundtrips starts
from verified release and gives up custody after restoring release. The
current host exclusion and generic-ROM readback apply in both arms, including
the two additional legacy restorations. This controls for the fixture change
since the historical unguarded timing records. The Pi verifies the archived
optimized receipt and checks the inputs against it before bench entry.

One campaign UUID and UTC deadline cover the six planned firmware downloads.
Each leg has its own deterministic receipt, permits one candidate and closes
on the release. The next leg requires the preceding successful closure on the
same Pi boot, matching grant and exact released-state hash. Revocation on any
existing leg also blocks subsequent legs. The last ten minutes remain
reserved for recovery. Failed or ambiguous identity checks retain the
existing attended recovery procedure.

After SAFE passes on the final A, the separate timed retest uses the pinned
UART collector with plain SAFE under uninterrupted custody. It opens no DFU
permit and issues no BOOT/RESET command. Acceptance requires matching
artifact and evidence hashes, fresh correlated HELLO/GOODBYE and run ID, the
same MCU boot count in result 1041, the same build stamp in 1006, all 30
SAFE results, and an unchanged Pi boot, state and permit ledger. A failed
retest keeps its failed verdict through release restoration.

Record all three roundtrip durations, median/worst, time to first verdict,
per-stage DFU/readback and collector times, bench timings, and both gross
elapsed time and elapsed time after subtracting the Pi's `retest_excluded_ms`.
Use identical first-to-final status receipt boundaries for the primary
comparison, plus wrapper-to-wrapper timings. Relative improvement is
`1 - optimized / legacy`. The 25% target needs at least 433.486 s of
matched legacy elapsed at the status boundary, or 346.384 s at the wrapper
boundary. Retain orchestration gaps, count physical confirmations and record
setup, approval and operator-active time separately when observable. The
optimized status interval omits time before the first receipt, and its
operator-active time was unmeasured. Report those limits with any speedup.
Use the original receipts for timing. A replay measures receipt retrieval.

#### Measured LC-001 result, 3 December 2026

The optimized session saved **97.33 s (23.04%)** on the primary interval.
It missed the proposed 25% target by 8.28 s of optimized elapsed time. The
wrapper saved **135.75 s (34.32%)**. Both arms used one readiness grant.

| Measurement | Legacy three roundtrips | Optimized session |
| --- | ---: | ---: |
| First to final status receipt, comparison time | 422.44 s | 325.11 s |
| Firmware wrapper, comparison time | 395.53 s | 259.79 s |
| Elapsed outside the wrapper | 26.91 s | 65.33 s |
| First status receipt to first candidate verdict | 92.02 s | 119.11 s |
| Candidate SAFE stage, median / worst | 63.52 / 63.53 s | 63.61 / 63.80 s |
| Firmware downloads / verified restorations | 6 / 3 | 4 / 1 |

The legacy A, B and A roundtrips took **131.67, 131.90 and 131.66 s**
respectively (median 131.67 s, worst 131.90 s). The gross legacy status and
wrapper intervals were 424.16 and 397.25 s. The separately timed UART retest
accounted for 1.712 s. The optimized run spent 38.42 s longer outside the
wrapper. The first status-to-Validate receipt interval alone accounted for
27.37 s optimized and 9.35 s legacy. These intervals include time between
commands. Operator-active seconds and cold first-use setup cannot be
reconstructed from either set of receipts. Both runs reused built artifacts.
Using the observed mean candidate and roundtrip times with each arm's
remaining elapsed time held fixed gives an estimated break-even at two
candidates for this returning, configured bench. Only the three-candidate
case was measured.

The retest of A produced a fresh run ID (1039656598 after 1039654889),
the same MCU boot count (22) and the same UART build stamp. It passed strict
SAFE 30/30, completed the host handshake and used zero firmware downloads.
All six flash stages also passed the same 30 checks and matched their pinned
predecessors. The three journals closed. LC-001 ended production-ready on
`v1.3.1`, state revision 225, with normal access and zero related processes.
The tested comparison supervisor was `80f73144` and the campaign UUID was
`e225d936-b3f9-40b8-9230-dc28840e62ab`. The raw evidence, timing breakdown
and owner review are in [LAB-84](https://linear.app/labcraft-workspace/issue/LAB-84/validate-optimized-hil-loop-against-baseline-coverage-and-timing).

#### Timed Windows rerun

Use the [single Windows command](../README.md#single-command-timed-rerun-on-lc-001)
on the same returning LC-001 fixture with the original prebuilt A and B.
The primary interval runs between the first and final Windows Status receipt
timestamps. The recorded net legacy interval is 422.443922851 s and a 25%
reduction requires at most 316.83294213825 s. The secondary interval uses the
firmware wrapper's own stopwatch against 395.533151851 s. The separate
UART-only retest was already subtracted from both legacy figures.

The command records elapsed time and start offset for every wrapper, including
PowerShell startup and evidence collection. It also records its own elapsed
time from argument handling through comparison and the primary interval's time
outside the firmware wrapper. The command timer includes local image checks
before the first Status receipt. Grant preparation and operator-active time
are separate. A passing hardware run can miss the timing target.

The wrappers retain their existing preflight, lock trial, wired predecessor
readback, live build check, strict SAFE 30/30 and released restoration checks.
The matched verdict requires four ordered downloads, complete host handshakes,
equal protected invariants, normal access and an independent final released
Status. A failed prerequisite stops the pilot. After a successful initial
Status the runner attempts final Status even if a later phase fails. Windows
claims the evidence directory once, and the Pi rejects a reused timed pilot ID
even when launched from another evidence directory. Inspect the original
receipt after a disconnect. Keep failed timing evidence for diagnosis.

#### Single-command result on LC-001, 3 December 2026

One attended A â†’ B â†’ A run with supervisor `c0afcd97` took **272.56 s**
between Status receipts, saving **149.88 s (35.48%)** against the recorded
legacy run. This met the 25% target. All four downloads, including the closing
restoration, passed the same strict SAFE 30/30 inventory and host handshake.

| Timing boundary | Legacy | Previous optimized pilot | Single command |
| --- | ---: | ---: | ---: |
| First to final Status receipt | 422.44 s | 325.11 s | 272.56 s |
| Firmware wrapper | 395.53 s | 259.79 s | 259.52 s |
| Time outside the firmware wrapper within the Status interval | 26.91 s | 65.33 s | 13.04 s |
| First Status receipt to first candidate verdict | 92.02 s | 119.11 s | 78.08 s |

The complete Windows command took 274.74 s. It spent 1.93 s on initial
Status, 3.88 s on Sync, 5.54 s on Validate, 1.63 s on the lock trial,
259.73 s on the SAFE pilot including PowerShell startup, and 1.76 s on
final Status. Of the 52.56 s saved against the previous optimized pilot,
52.29 s came from time outside the firmware wrapper.

The three candidate stages took 63.53, 63.55 and 63.72 s (median 63.55 s,
worst 63.72 s). Release restoration took 63.34 s. The four verified predecessor
readbacks totaled 26.18 s. The session used one physical readiness grant and
closed on production-ready `v1.3.1`, state revision 233, with normal access
and zero related processes. These timings cover one returning, configured bench
run with prebuilt images. First-use setup, build time and operator-active time
were outside this measurement. The raw evidence and verifier for session
`77c6c04f-a6d3-44ea-a898-f51018f29ab3` are in
[LAB-84](https://linear.app/labcraft-workspace/issue/LAB-84/validate-optimized-hil-loop-against-baseline-coverage-and-timing).

### Concrete implementation plan

1. Add a strict SAFE contract/report validator that requires profile `SAFE`, a
   passing non-aborted report, the known non-actuating result inventory, and
   `profile=SAFE`, `executed=0`, `gate=safe_only` plus zero actuation metrics
   for every motion/pressure/valve/pulse/FULL gate.
2. Add a Windows-to-Pi firmware supervisor and PowerShell wrapper that expose
   only the autonomous round-trip action and write all session inputs, logs,
   reports, and receipts beneath external development-workflow roots.
3. Require a clean/pushed Windows commit, clean/detached exact Pi development
   commit, tracked byte-identical Windows/Pi development artifact, and a
   release tag/manifest/protected-checkout recovery artifact with matching
   SHA-256 before the first flash.
4. Reuse the Slice 1-4 production/data/environment/process inventory and fail
   closed on dirty worktrees, ambiguous bindings, package drift, or a running
   app/updater/DFU/HIL process.
5. Invoke only the exact development `flash_and_test.sh` with `--profile SAFE`,
   no selector/benchmark/FULL flags, explicit artifact/report/log/DFU paths,
   and bounded timeouts; validate its structured report.
6. Once a development flash starts, always attempt the prevalidated released
   artifact restore and require a second valid SAFE report before returning
   success or moving to another slice.
7. Add focused success, provenance/hash/refusal, mislabeled-actuation,
   development-failure, restore-failure, process, and invariance tests; update
   operator documentation and set the legacy general HIL wrapper default to
   SAFE.
8. Run focused tests and required firmware checks/build, commit/push/sync the
   exact feature revision, then perform the autonomous LC-001 development SAFE
   and released-restore SAFE qualification with sealed evidence.

Planned files:

- `tools/firmware_safe_hil.py`
- `tools/pi_development_firmware.py`
- `tools/run_pi_development_firmware.ps1`
- `firmware/scripts/run_fw_hil_windows.ps1`
- `tests/test_firmware_safe_hil.py`
- `tests/test_pi_development_firmware.py`
- `README.md`
- this live document

### Implementation record

- Added `tools/firmware_safe_hil.py`, a dependency-free validator for both the
  committed source contract and the exact plain-SAFE report inventory. It
  rejects FULL, selectors/extra IDs, missing terminal rows, failed/aborted
  runs, any executed FULL gate, any nonzero actuation metric, and an armed or
  faulted flash path.
- Added `tools/pi_development_firmware.py` and the PowerShell wrapper. They bind
  the Windows artifact to exact HEAD, the recovery artifact to the rc.5 tag,
  release manifest, and protected-checkout bytes, then supervise only a fixed
  development SAFE -> released restore SAFE sequence with external evidence.
- The remote supervisor rechecks clean exact worktrees, the persisted workflow
  binding, interpreter, serial port, `dfu-util`, artifact bytes, release
  provenance, and conflicting processes immediately before flashing. Once the
  development stage starts, released restoration runs from `finally` even when
  development flash/SAFE fails.
- Changed the legacy general HIL wrapper default from FULL to SAFE and
  documented why it remains unsuitable for the isolated autonomous lane.
- Added focused behavior-lock tests for the SAFE inventory, gate/flash metrics,
  release provenance, external paths, fixed remote command, mandatory restore,
  wrapper dry-run, and legacy default.

### Validation record

- Read-only baseline:
  `verification_reports/development-workflow/status/20260821T172150640478Z_e74a4d19c7d1/status.json`.
- Development, protected-checkout, and rc.5-tag artifacts are currently
  byte-identical at SHA-256
  `eda070ce734d5167f0795faf30df461c8a07341e09ca698de9d850315b0d5884`.
- Source inspection proves default SAFE selects profile value `0`; firmware
  treats only value `1` as FULL. SAFE reports the eleven FULL actuation rows as
  `executed=0` with zero motion/pressure/valve/pulse/abort metrics.
- Focused Slice 5 tests: 19 passed. The first combined rerun reached 18 passes
  before Windows denied pytest's shared temporary root; the exact rerun with a
  unique explicit test-data directory passed 19/19.
- Existing workflow plus SAFE-contract regression gate: 64 passed.
- Required firmware checks: 461/461 host tests passed; Debug headless build
  completed with zero errors and copied the same-build artifact to the tracked
  artifact path. The sandboxed first attempt was blocked by Visual Studio
  FileTracker access; the identical approved unsandboxed command passed.
- The rebuilt development artifact SHA-256 is
  `f8aa5080f387b8abb982e8afda156550295d0992b8e2ac919dd7b101da207842`;
  the independently bound rc.5 recovery artifact remains
  `eda070ce734d5167f0795faf30df461c8a07341e09ca698de9d850315b0d5884`.
- Exact commit/push/sync and autonomous Pi development SAFE -> released SAFE
  qualification initially ran from `3719838c`. Both flash commands exited zero
  and both reports passed 30/30, but the new validator rejected both because it
  required late flash metrics beyond the protocol's bounded metrics payload.
  The supervisor therefore conservatively reported `recovery-required` at
  `verification_reports/development-workflow/firmware/20260821T173630117947Z_85732caa-0bcc-4a03-b1a0-700268826daf/roundtrip.json`.
- The sealed development and released reports both state
  `skipped_no_flash_task=1`, `cycles_started=0`, `cycles_timeout=0`, and zero
  transmitted flash/output counters. The corrected validator accepts that
  direct no-task/zero-dispatch contract; if a flash task exists it still
  requires the later explicit session/output-disarmed fields and fails closed
  when bounded evidence omits them. Both sealed reports now validate, proving
  the failed transaction ended on the exact rc.5 artifact with passing SAFE,
  unchanged protected invariants, and no related process.
- Corrective focused tests: 20 passed. A clean exact-commit rerun passed from
  `816e0e70` at
  `verification_reports/development-workflow/firmware/20260821T174039746624Z_6f17c466-125f-4057-b1bb-50837e3f2c03/roundtrip.json`.
  Development artifact `f8aa...` and rc.5 artifact `eda0...` each flashed with
  exit 0 and passed the exact 30-result SAFE inventory using the
  no-flash-task/zero-dispatch contract. The final role is released, no related
  process remains, and pre/post protected invariant SHA-256 values are equal at
  `52611856026f53872a86b5159bf5d21f09922a37527644a9dcb34f965b33e80b`.

## Slice 6 - Attended hardware development launch

Status: `implementation_complete` (successful hardware launch remains attended/deferred)

Add an explicit attended hardware launch that requires operator identity,
exact hardware confirmation, a clear motion envelope, and firmware evidence
matching the development commit when firmware changed. Real hardware may be
used, but configuration/history remain in the development store and updater
and in-app DFU remain blocked.

### Call path

```text
Windows hardware-development wrapper
  -> exact clean/pushed feature commit and tracked firmware artifact
  -> external-evidence Pi policy supervisor
  -> clean/detached exact development worktree + persisted store binding
  -> durable firmware-state reader and commit/artifact compatibility policy
  -> exact attended + clear-envelope authorization receipt
  -> shared production interpreter (read only)
  -> tools/run_development_app.py --enable-hardware
  -> App.py development bootstrap
  -> MachineDataDevelopment authorization/state recheck
  -> ApplicationComposition.development_dependencies(hardware_enabled=True)
  -> real Machine/serial/camera factories with updater/DFU still blocked
  -> View connection request -> Controller.connect_machine
  -> Machine_FreeRTOS.connect_board -> firmware protocol session
```

Autonomous Slice 6 qualification stops before the authorization-receipt and
successful launch steps. It does not connect the board or call any firmware
handler.

### Concrete implementation plan

1. Add a strict read-only firmware-state schema/compatibility reader. If the
   development and released artifacts differ, only exact development role,
   commit, artifact, flash transaction, and SAFE evidence may authorize launch;
   unknown/recovery-required/stale/corrupt state blocks.
2. Add a short-lived external hardware-authorization receipt bound to operator,
   exact commit, development store/root, firmware-state file/hash, artifact,
   and hashes of both exact confirmation phrases.
3. Harden `run_development_app.py` and `MachineDataDevelopment` so hardware mode
   requires and independently revalidates that receipt, the clear-envelope
   confirmation, and current firmware-state bytes; no-hardware behavior remains
   unchanged and updater access remains false.
4. Add a Windows/Pi hardware-development supervisor and PowerShell wrapper for
   `preflight`, `cancel`, and `launch`; reuse exact commit/store/environment/
   process/protected-invariant checks and expose no fallback data/code paths.
5. For launch, create evidence externally, use the shared interpreter, supervise
   only the owned process group with a bounded timeout, record normal/canceled/
   failed cleanup, and compare protected postflight before success.
6. Add focused tests for missing/expired/tampered authorization, missing clear
   envelope, stale/unknown/recovery firmware, released/development compatibility,
   mismatched commit/artifact/store/operator, cancellation, no-hardware misuse,
   process conflict, timeout ownership, updater/DFU blocking, and invariance.
7. Commit/push/sync the exact Slice 6 revision and qualify dry-run, preflight,
   missing-confirmation, stale/mismatched state, cancellation, and no-hardware
   rejection paths on the Pi without starting the hardware-enabled app.
8. Mark Slice 6 `implementation_complete`; defer its one successful visible
   hardware-enabled launch to the final attended campaign after Slice 7 can
   durably set and restore firmware state.

Planned files:

- `tools/firmware_state.py`
- `FreeRTOS-interface/DevelopmentHardwareAuthorization.py`
- `FreeRTOS-interface/MachineDataDevelopment.py`
- `tools/run_development_app.py`
- `tools/pi_development_hardware.py`
- `tools/run_pi_development_hardware.ps1`
- `tests/test_firmware_state.py`
- `tests/test_development_hardware_authorization.py`
- `tests/test_machine_data_development.py`
- `tests/test_development_app_launcher.py`
- `tests/test_pi_development_hardware.py`
- `README.md`
- this live document

### Implementation record

- Added the strict schema-v1 firmware-state reader and hardware-compatibility
  policy. It never infers installed firmware from Git and blocks unknown,
  recovery-required, wrong-machine, stale-commit, or mismatched-artifact state.
  Released state is accepted only when development/released bytes are
  identical; different firmware requires exact development role and commit.
- Added a five-minute external authorization receipt bound to operator, commit,
  store ID/root, current firmware-state path/hash, development/released artifact
  hashes, and both confirmation hashes. App bootstrap rehashes the firmware
  state immediately before composing hardware-capable dependencies.
- Hardened the development launcher and environment parser. Hardware mode now
  requires exact attended and clear-envelope confirmations, exact commit, and
  external authorization; supplying hardware inputs in no-hardware mode is
  rejected. Session evidence records the authorization ID and updater access
  remains disabled.
- Added the Windows/Pi `preflight`, `cancel`, and explicit `launch --execute`
  supervisor. It reuses exact checkout/store/environment/process checks,
  rehashes both Pi artifacts, writes only external evidence, owns only its
  launched process group, and checks protected postflight.
- Added focused schema, compatibility, expiry/tamper, launcher, composition,
  wrapper, and supervisor construction/refusal tests.

### Validation record

- Slice 5 final released-state evidence is the starting firmware precondition.
- Successful hardware-enabled application launch is explicitly deferred.
- Focused Slice 6 automated gate: 37 passed.
- Published `1eedc1e8` plus refusal-order correction `45453212`, then synced the
  Pi development worktree exactly. Missing durable state blocked with invariant
  SHA-256 unchanged at
  `6727b64ac7c267a903737b8ccf19d7bff4d85b21f569cf58be92600456f8ffc8`;
  cancellation recorded without launch; the hardware supervisor rejected
  no-hardware mode; missing confirmation failed before SSH. Stale/mismatched
  Pi cases initially awaited the real state file from Slice 7. Successful
  launch is the only attended behavior and remains deferred.
- Published the final in-memory-only qualification fixture in `bdd86711`. On
  the Pi, normal released-state, stale-development-commit, and mismatched-
  development-artifact preflights all failed closed with blocker
  `firmware_state_incompatible`. The synthetic cases did not write firmware
  state and recorded fixture `in_memory_only_exact_development_state`.
  Evidence:
  `20260821T181227392458Z_c9184ff7-268f-40bf-b3a2-6320eaa6910e`,
  `20260821T181243621030Z_40ca1259-6f7a-4eae-9fe5-64845f2c902d`, and
  `20260821T181254536207Z_255824ba-8005-4179-a009-01d2af313bd3` beneath
  `verification_reports/development-workflow/hardware/`. Every pre/post
  invariant matched at
  `0a59813b8422f6f391a8b379b694d90da6660d8515bb59c80f821ff56d1c2387`;
  durable firmware remained released at revision 6 and no related process
  remained.
- The first attended launch attempt passed development activation SAFE and
  hardware preflight, but the application exited before constructing a window
  because the remote attended supervisor omitted the active Pi desktop
  environment. Qt attempted the `xcb` path and aborted with exit 250. The
  launch protected invariant matched at `3850e0ec...`, no process remained,
  and the exact rc.5 restore plus SAFE immediately passed. Evidence:
  `firmware/20260821T185611847516Z_0b83c96e-f836-4968-8029-09d6c0ccad57`,
  `hardware/20260821T185744849890Z_6fe70292-9bad-419e-ab8a-a16cf35ef2ec`,
  `hardware/20260821T185800392879Z_2f8e719b-ab3a-4e39-8c3b-685554d54929`,
  and
  `firmware/20260821T185814144037Z_37b2f7d3-5732-4f92-9187-fd48b6097c82`
  beneath `verification_reports/development-workflow/`.
- Corrected the attended supervisor to discover the same active Wayland/X11
  desktop as the already-qualified visible no-hardware launcher, sanitize
  inherited display variables, and pass the exact environment only to its
  owned process. The Pi has `/run/user/1000/wayland-0` and X11 socket `X0`.
  Focused supervisor/launcher/authorization gate: 18 passed.
- Published and synced correction `ebd61ce7`, reactivated the exact development
  artifact, passed strict SAFE 30/30, and passed exact firmware/commit/store
  hardware preflight. The corrected main window opened with the development
  banner; the attending operator observed no movement or other device activity
  and did not connect or start a workflow. It then closed normally with exit 0,
  `normal_exit` cleanup, matching protected invariants, and no remaining
  process. Evidence:
  `firmware/20260821T190144094263Z_d9af0293-e168-461e-8447-3d53e0e9f1f8`,
  `hardware/20260821T190249051107Z_e6ca59ff-e3a0-49ca-b4fc-c15585b9ef42`,
  and `hardware/20260821T190303887159Z_015a1df9-b736-4ea6-9e0d-34db91939fc5`
  beneath `verification_reports/development-workflow/`.
- Immediate exact rc.5 restore passed strict SAFE 30/30 with matching protected
  invariants. Final read-only status proves clean production and development
  worktrees, development detached at `ebd61ce7`, durable released revision 14,
  `production_ready=true`, and zero processes. The only warning remains the two
  intentionally retained worktrees. Evidence:
  `firmware/20260821T191855405435Z_122910d5-f81a-407e-bec5-a7ed8ed66491`
  and `status/20260821T192001290778Z_ebd61ce7a133` beneath
  `verification_reports/development-workflow/`.

## Slice 7 - Firmware state and production restoration

Status: `verified`

Record when development firmware is active, prevent the workflow from
declaring production readiness in that state, and add a released-firmware
restore action that verifies the release artifact, flashes it, runs its SAFE
self-test, and clears the development marker only after success. A future
released production startup guard will consume this state.

### Call path

```text
Windows development-firmware wrapper
  -> exact local/Pi artifact + recovery provenance preflight
  -> external atomic firmware state = recovery-required
  -> Pi flash_and_test.sh -> DFU BOOT/RESET -> exact artifact
  -> tools/run_selftest.py --profile SAFE
  -> strict SAFE validator
  -> external atomic firmware state = development or released
  -> transition/restoration receipt
  -> hardware-development compatibility reader
  -> production-readiness guard

Exact restoration:
development/unknown/recovery state
  -> rc.5 tag + manifest + protected-checkout byte proof
  -> recovery-required state
  -> exact released flash -> strict SAFE
  -> released state and restoration receipt
```

### Concrete implementation plan

1. Expand `firmware_state.py` from the Slice 6 reader into an atomic,
   compare-before-write transition store with explicit allowed transitions,
   monotonic revision, machine identity, roles, artifact/source/transaction,
   operator/timestamps, flash/SAFE references, and prior released binding.
2. Require recovery-required state before any flash; allow development/released
   only after exact artifact bytes, successful flash evidence, and a strict SAFE
   report are present. Any exception after flash begins leaves or rewrites
   recovery-required and never claims readiness.
3. Integrate state transitions into the firmware supervisor for autonomous
   roundtrip, exact released restoration, attended development activation, and
   released SAFE verification. Keep activation behind final attended execution;
   autonomous qualification always restores before returning.
4. Add atomic external transition/restoration receipts and bind local/Pi reports
   to pre/post state SHA-256, revisions, transaction IDs, and SAFE evidence.
5. Make hardware preflight consume current durable state and make status expose
   production readiness only for verified released state; development, unknown,
   absent/corrupt, and recovery-required states block production readiness.
6. Add focused corruption, interruption, stale compare/write, wrong artifact,
   failed flash, failed SAFE, restore failure, idempotent retry, development
   activation construction, and successful restoration tests.
7. Commit/push/sync the exact Slice 7 revision; run autonomous development flash
   -> SAFE -> development state -> released restore -> SAFE -> released state,
   then run exact restore retry and Slice 6 stale/mismatched-state Pi refusals.
8. Verify the final state is released, artifacts/reports/receipts match,
   protected invariants and shared packages are unchanged, and no related
   process remains; mark Slice 7 verified.

Expected files:

- `tools/firmware_state.py`
- `tools/pi_development_firmware.py`
- `tools/run_pi_development_firmware.ps1`
- `tools/pi_development_hardware.py`
- `tools/pi_development_workflow.py`
- `tests/test_firmware_state.py`
- `tests/test_pi_development_firmware.py`
- `tests/test_pi_development_hardware.py`
- `tests/test_pi_development_workflow.py`
- `README.md`
- this live document

### Implementation record

- Expanded the Slice 6 state reader with atomic compare-before-write
  transitions, monotonic revision, strict transition graph, exact artifact and
  evidence rehashing, prior released binding, and external per-transition
  receipts. Direct released -> development and stale/wrong-byte writes fail.
- Integrated `roundtrip`, `restore-released`, and attended-only
  `activate-development` actions into the firmware supervisor. Every stage
  records recovery-required before flashing and records its verified role only
  after exit-zero flash plus strict SAFE; roundtrip reloads actual state before
  its mandatory restore even if development state publication fails.
- Added firmware state to read-only Pi inventory with explicit
  `production_ready` true only for released role. Hardware preflight consumes
  the full strict reader and remains bound to current state bytes.
- Documented daily roundtrip, idempotent exact restore, attended activation,
  and recovery-required handling.

### Validation record

- Starting installed role is independently proven released by the final Slice 5
  rc.5 flash plus strict SAFE evidence, but no durable state file exists yet.
- Focused Slice 7/state/firmware/hardware/workflow gate: 111 passed.
- Required firmware gate: 461/461 host tests passed; Debug headless build
  completed with zero errors and refreshed the tracked same-source artifact.
  Its exact SHA-256 is
  `bd64f3399f8b0a4b008f1eacc6006dfa633355218a8f989e9ad598744d78d5e0`.
- Published implementation commit `e30673a0`. The autonomous Pi roundtrip
  recorded absent -> recovery-required -> development -> recovery-required ->
  released, flashing and passing the exact 30-result SAFE inventory for both
  development artifact `bd64...` and rc.5 artifact `eda0...`. The protected
  invariant was identical before/after at
  `52fc63580bab2dc490ca0de7ac1cc656a8f9065896e39e5a683bd51ad8820607`.
  Evidence:
  `verification_reports/development-workflow/firmware/20260821T180607902269Z_3a7aed67-ead4-4102-a265-3cc2fb8b24d9/roundtrip.json`.
- The exact released-restore retry passed from released revision 4 through
  recovery-required revision 5 to released revision 6. Rc.5 SAFE again passed
  30/30, the protected invariant remained `52fc...`, and no related process
  remained. Evidence:
  `verification_reports/development-workflow/firmware/20260821T180822402434Z_265b8645-b7c1-4ded-9d57-bc57e1c067b9/roundtrip.json`.
- The final state is valid `released`, revision 6, state SHA-256
  `3b3c2e6aa11a1565e8f6d4f8f1f3e91a5b2de5bdeeb19f911fb2344bbc513f16`.
  A read-only sync to `bdd86711` confirmed `production_ready=true`, clean
  detached development code, unchanged clean production code, valid external
  data/configuration, and zero related processes. Evidence:
  `verification_reports/development-workflow/status/20260821T181210303231Z_bdd867115eb8/status.json`.

## Final non-attended validation and attended handoff

Status: `complete`

### Completed gates

- The complete default Python suite passed from the final Slice 5-7 code using
  unique OS temporary directory
  `C:/Users/conar/AppData/Local/Temp/labcraft-s57-final-8a1085ba80a54acdb39fab8ca194064c`:
  `5,569 passed, 156 skipped` in `364.24s`.
- The required final firmware gate associated with Slice 7 passed 461/461 host
  tests and a Debug headless build with zero errors. The committed artifact is
  byte-identical to HEAD and has SHA-256
  `bd64f3399f8b0a4b008f1eacc6006dfa633355218a8f989e9ad598744d78d5e0`.
- A separate released-only restore and SAFE qualification already provides the
  final no-development-flash SAFE check: rc.5 passed the exact 30-result SAFE
  inventory, recorded released revision 6, preserved protected invariants, and
  left no related process. Its evidence is the Slice 7 idempotent-restore
  report above.
- Final read-only postflight passed at exact commit `7e158d8f`. Production is
  clean at rc.5 commit `34841fe0`; development is clean/detached at the exact
  pushed commit; production/development data tree hashes remain respectively
  `7b168d3c...` and `6ef0c57b...`; configuration and shared Python are valid;
  firmware is released revision 6 with `production_ready=true`; and zero
  related processes remain. The only warning is the two intentionally retained
  worktrees. Evidence:
  `verification_reports/development-workflow/status/20260821T182225180334Z_7e158d8f4e45/status.json`.

### Exact final attended campaign

Physical prerequisites before the campaign:

- The production and development applications, updater, DFU, and HIL tools are
  closed.
- Motor power is inhibited, the entire motion envelope is clear, and the
  emergency stop is immediately reachable.
- The operator remains at the Pi for activation, launch, close, and released
  restoration.
- This campaign authorizes only a successful hardware-enabled main-window
  construction. Do not connect, home, jog, move, pressurize, pump, actuate a
  valve, dispense, open a camera/balance workflow, or start an experiment.

In a Windows PowerShell terminal at the repository root, set the exact
confirmation once:

```powershell
$confirmation = 'I CONFIRM MOTOR POWER IS INHIBITED, THE MOTION ENVELOPE IS CLEAR, THE EMERGENCY STOP IS IMMEDIATELY REACHABLE, AND I AM ATTENDING THE PI'
```

1. Activate and SAFE-verify the exact development firmware. This intentionally
   leaves durable role `development` only for the attended session:

   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\run_pi_development_firmware.ps1 `
     -Action Activate-Development `
     -PiHost 192.168.0.33 `
     -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
     -ReleasedTag v1.3.0-rc.8 `
     -Operator Conary-Codex `
     -AttendedConfirmation $confirmation `
     -Execute
   ```

2. Require a clean read-only hardware preflight. Do not continue unless it
   reports ready for the exact development commit/artifact:

   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\run_pi_development_hardware.ps1 `
     -Action Preflight `
     -PiHost 192.168.0.33 `
     -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
     -Operator Conary-Codex
   ```

3. Launch the attended hardware-capable development window:

   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\run_pi_development_hardware.ps1 `
     -Action Launch `
     -PiHost 192.168.0.33 `
     -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
     -Operator Conary-Codex `
     -AttendedConfirmation $confirmation `
     -LaunchTimeoutSeconds 1800 `
     -Execute
   ```

4. The minimal successful check is only that the main window appears, clearly
   identifies the development/hardware-capable session, and continues to show
   updater/rollback/DFU protection. Do not press Connect or start a hardware
   workflow. Close the main window normally and require the wrapper to report a
   normal exit and matching protected postflight.
5. Immediately restore and SAFE-verify exact rc.7 firmware:

   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\run_pi_development_firmware.ps1 `
     -Action Restore-Released `
     -PiHost 192.168.0.33 `
     -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
     -ReleasedTag v1.3.0-rc.8 `
     -Operator Conary-Codex
   ```

6. Run the final read-only status command and require released firmware,
   `production_ready=true`, clean worktrees, valid isolated stores/config, the
   unchanged shared interpreter, and zero related processes:

   ```powershell
   powershell -ExecutionPolicy Bypass -File tools\run_pi_development.ps1 `
     -Action Status `
     -PiHost 192.168.0.33 `
     -SshIdentityFile verification_reports\pi_sil_codex_network_ed25519 `
     -Operator Conary-Codex
   ```

Abort/recovery rule: if activation, preflight, launch, or postflight fails,
do not retry the app and do not edit firmware-state JSON. Run the exact
`Restore-Released` command immediately. If it cannot reach released plus
strict SAFE, stop, preserve all firmware/hardware/status reports, and request
attended recovery. Seal the activation/SAFE state transition, hardware
preflight, authorization/launch/cleanup, released restore/SAFE transition, and
final status evidence from both Windows and the corresponding Pi external
session paths.

## Slice 8 - End-to-end qualification and runbook

Status: `planned`

Run the complete failure/success matrix on Windows and LC-001, seal evidence,
and document daily no-hardware development, firmware HIL, attended hardware
testing, failure recovery, and released-firmware restoration.

## Related exact-tag upgrade rehearsal

Legacy-to-current migration rehearsal is a separate bootstrap-only lane, not a
development-worktree launch. Use `tools/run_pi_upgrade_rehearsal.ps1` and the
[exact-tag rehearsal runbook](machine_data_rc7_upgrade_rehearsal_plan.md). It
uses standalone disposable clones and fresh external roots while treating both
established worktrees, both established stores, the shared environment, and
firmware state as immutable controls. Never roll either established worktree
back to a legacy tag for this purpose.

## Decision log

| Date | Decision | Rationale |
| --- | --- | --- |
| 2026-08-21 | Keep production and development code in separate linked Pi worktrees. | Each worktree has independent files, index, and HEAD while sharing Git history; experimental commits never replace the protected checkout. |
| 2026-08-21 | Use detached exact commits on the Pi development worktree. | Qualification remains bound to an immutable commit even if the Windows branch later advances. |
| 2026-08-21 | Reuse the production virtual environment read-only when dependency declarations match. | Avoids repeated Pi environment creation while preventing development package changes from altering production. |
| 2026-08-21 | Keep machine data outside all worktrees and pass the development root explicitly. | Worktree switching cannot select or seed machine-specific configuration. |
| 2026-08-21 | Make no-hardware the only launch through Slice 4. | Worktree/runtime/data orchestration can be qualified before any physical capability is introduced. |
| 2026-08-21 | Keep firmware flashing separate from the development app launcher. | The installed STM32 image is global machine state and requires an attended HIL and rollback path. |
| 2026-08-21 | Permit unattended firmware flashing only for exact development/released artifacts followed by the non-actuating SAFE profile and mandatory released restore. | The operator explicitly authorized DFU/BOOT/RESET/serial SAFE access while continuing to prohibit FULL, motion, pressure, camera, and balance activity. |
| 2026-08-21 | Run focused tests for each remaining slice and defer the next complete default suite to final Slice 4 validation. | Avoid repeated six-minute full-suite runs while preserving one final broad regression gate. |
| 2026-08-21 | Hash the complete production and development machine-data trees during workflow collection. | The current stores are only 4.3 MB/66 files and 3.2 MB/58 files, so direct content evidence is inexpensive and stronger than relying on creation-time marker provenance. |

## Findings log

| Date | Finding | Impact |
| --- | --- | --- |
| 2026-08-21 | Existing development-store and launcher code already provide verified cloning, explicit root selection, no-hardware defaults, hardware confirmation, and session evidence. | Slices 1-4 should orchestrate these controls rather than replace them. |
| 2026-08-21 | Existing PowerShell SSH workflows already provide strict mode, shell literal handling, identity support, BatchMode, dry-run support, and fake-SSH tests. | Reuse their conventions and test patterns. |
| 2026-08-21 | The existing firmware HIL wrapper defaults to `/home/labcraft/LabCraft_printer` and uploads tracked files there. | It must not be used for development until Slice 5 isolates it from production. |
| 2026-08-21 | Direct `.ps1` execution is disabled by the current Windows execution policy. | Documentation and qualification use `powershell -ExecutionPolicy Bypass -File`, matching existing repository workflows. |
| 2026-08-21 | `Path.resolve()` turns the Pi venv's `env/bin/python` symlink into `/usr/bin/python3.11`; invoking that resolved target bypasses the venv. | Preserve the absolute lexical interpreter path for execution and configuration, while resolving repository/data paths for separation checks. |
| 2026-08-21 | No-hardware startup still imported `dfu_update.py`, whose module-level executable discovery probed `dfu-util`. | Remove the unused eager import; the trace now proves neither DFU executable discovery nor physical-device access occurs during development startup. |
| 2026-08-21 | SIL tests reject pytest session roots located beneath the repository. | Final full-suite runs must use a unique OS temporary directory, not an in-repository `--basetemp`. |

## Change log

| Date | Change |
| --- | --- |
| 2026-08-21 | Created the live eight-slice workflow, concrete Slice 1 plan, Slices 2-4 implementation contract, and continuous Goal prompt. |
| 2026-08-24 | Added the separately routed exact-tag updater/bootstrap rehearsal; it never repurposes the protected or development worktree and retains every run root. |
| 2026-08-21 | Began Slice 1 implementation on `feature/pi-development-workflow`. |
| 2026-08-21 | Completed Slice 1 implementation and automated validation; clean/pushed Pi invariance qualification remains. |
| 2026-08-21 | Published `e58129b3` and marked Slice 1 verified after clean/pushed Preflight and exact Pi-state invariance passed. |
| 2026-08-21 | Began Slice 2 exact-commit development-worktree synchronization implementation. |
| 2026-08-21 | Completed Slice 2 implementation and focused validation; deferred the full suite to final Slice 4 per operator direction. |
| 2026-08-21 | Published `4bef5790` and marked Slice 2 verified after Pi create/reuse/refusal and protected-invariance gates passed. |
| 2026-08-21 | Began Slice 3 shared-runtime and external development-data binding; focused validation passed and Pi qualification remains. |
| 2026-08-21 | Slice 3 Pi Configure failed safely before writing configuration, revealing and correcting venv-symlink resolution; focused correction tests passed. |
| 2026-08-21 | Verified Slice 3 after corrected create, path-free validation, idempotent reuse, shared-environment fingerprinting, and direct production/development data-tree invariance passed on LC-001. |
| 2026-08-21 | Began Slice 4 no-hardware development launch implementation with offscreen sandbox/trace proof and a visible traced smoke lane. |
| 2026-08-21 | Published `c9ed2fda`, found and corrected the fail-closed eager DFU probe in `eb4d8fcd`, then passed focused, offscreen, visible, protected-invariance, and corrected full-suite gates; marked Slice 4 verified. |
| 2026-08-21 | Began Slice 5 isolated SAFE-only development-firmware round-trip implementation after confirming exact artifact and SAFE non-actuation contracts. |
| 2026-08-21 | Verified Slice 5 after corrective commit `816e0e70` passed exact development SAFE, mandatory rc.5 restore SAFE, and protected-invariance gates. |
| 2026-08-21 | Completed Slice 6 implementation in `1eedc1e8`/`45453212`; published `bdd86711` and passed cancellation, no-hardware, missing-state, released-state, stale-commit, and mismatched-artifact refusal qualifications. The successful launch remains attended. |
| 2026-08-21 | Published Slice 7 implementation `e30673a0`, passed required firmware checks, exact development/released SAFE roundtrip, durable transition evidence, and idempotent released restore; final installed role is released revision 6. |
| 2026-08-21 | Passed the final complete Python suite (`5,569 passed`, `156 skipped`), verified the tracked built firmware artifact, sealed the final released-state postflight, and prepared the exact attended campaign without executing it. |
| 2026-08-21 | First attended launch failed before window construction because its SSH supervisor omitted the Pi desktop environment; rc.5 was immediately restored and SAFE-verified, then the minimal Wayland/X11 environment correction passed 18 focused tests. |
| 2026-08-21 | Published `ebd61ce7`; exact activation SAFE, hardware preflight, corrected attended visible launch/normal close, immediate rc.5 restore SAFE, and final released-state postflight all passed without observed device activity. |

## Goal prompt for Slices 1-4

Copy the complete prompt below into a new request when ready to begin. It
explicitly authorizes continuous progress through Slices 1-4; no additional
prompt is required between slices.

```text
Create and pursue a goal to plan, implement, test, commit, and qualify Slices
1 through 4 of docs/pi_development_workflow_plan.md sequentially. Continue
autonomously from one verified slice to the next without waiting for another
prompt. Use the live document as the authoritative contract and update its
status, implementation commit, validation commands/results, findings,
decisions, and change log as work progresses.

For each slice:

1. Reinspect the relevant code and current Windows/Pi state, restate the call
   path, create a decision-complete implementation plan of no more than eight
   steps, and list the exact files before editing.
2. Implement the smallest safe slice with behavior-lock and failure-path tests.
3. Run focused tests for each slice and the complete default Python suite once
   at final Slice 4 validation. Diagnose and fix in-scope failures instead of
   stopping at the first failure.
4. Run the slice's specified qualification on LC-001 over SSH, prove all
   production invariants, and preserve the resulting evidence.
5. Update the live document and create one dedicated descriptive commit for
   that slice only.
6. Push only the dedicated feature branch when the Pi needs the new exact
   commit. Never push main, stable, or a release tag. Continue immediately to
   the next slice after the commit and required qualification pass.

Start from the current clean Windows repository. Create and use a dedicated
feature branch named feature/pi-development-workflow unless an equivalent
dedicated branch is already active. You are authorized to commit each slice
and push that feature branch to origin so the Pi can fetch its exact commits.

Use LC-001 at labcraft@192.168.0.33 with the Windows identity file
verification_reports\pi_sil_codex_network_ed25519. You are authorized to
perform the following bounded Pi changes required by Slices 1-4:

- Create and register /home/labcraft/LabCraft_printer-dev as a linked,
  detached development worktree.
- Fetch and select exact pushed feature-branch commits only in that worktree.
- Create the external development-workflow configuration required by Slice 3.
- Reuse /home/labcraft/LabCraft_printer/env/bin/python strictly read-only.
- Validate and use the existing development machine-data store at
  /home/labcraft/.local/share/LabCraft/LabCraft Printer/development/main-65ba38df-machine-data.
- Launch and close the Slice 4 development application only in its no-hardware
  simulated mode.
- Write ignored/local development reports, logs, and session evidence in the
  locations defined by the live plan.

The following boundaries are mandatory throughout this goal:

- Do not move, switch, reset, clean, update, or write into the protected
  /home/labcraft/LabCraft_printer worktree.
- Do not remove or repurpose any existing retained worktree.
- Do not install, remove, or update packages in the shared virtual environment.
- Do not read or write production machine data through the development app,
  and do not copy development changes back into production data.
- Do not access serial, cameras, GPIO, balance, firmware/DFU, updater, motion,
  pressure, or any other physical-hardware factory. Slices 1-4 are strictly
  no-hardware.
- Do not flash firmware, change the device protocol, change release metadata,
  create or move tags, publish a release, or push main/stable.
- Do not use destructive Git or filesystem recovery. If a worktree is dirty or
  a target path is ambiguous, fail closed and investigate without deleting or
  resetting user data.
- Do not treat a Git checkout as changing installed STM32 firmware.

Before and after every Pi mutation or launch, capture and compare the protected
production HEAD/status, registered worktrees, production and development
machine-data evidence, shared-environment evidence, and relevant processes.
Slice 4 must include automated hardware-access proof plus a no-hardware Pi
launch/close qualification. No motor-power or attended hardware authorization
is granted by this goal.

Provide concise commentary updates during long-running work. Ask for user input
only if progress requires authority outside the boundaries above, a genuinely
destructive action, physical hardware access, firmware flashing, a release
operation, credentials that are unavailable, or an ambiguity that cannot be
resolved safely from the repository and Pi. Test failures, implementation
difficulty, and the transition between slices are not reasons to pause.

Complete the goal only after Slices 1, 2, 3, and 4 are each marked verified in
the live document, each has its own commit, all required Windows and Pi gates
pass, the protected production checkout/data/environment remain invariant, and
the final handoff reports commits, tests, Pi evidence, risks, and rollback.
```
