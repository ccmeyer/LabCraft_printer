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

For app-to-MCU, passive Production, 2002 and legacy 2104 sessions Windows flushes a heartbeat byte every 0.5 s on the same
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

Use a fresh UUID and the exact pushed HEAD carrying the measured 311,632-byte
Production image. The attended fixture requires both pressure sensors connected,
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

### Attended socket 6 unloaded motor

The [socket 6 pilot guide](../firmware/docs/socket6_tmc2209_pilot.md) covers the quarter-turn selector, three-speed SG_RESULT sweep and the separately granted hands-clear DIAG stop test. The stop test uses selector 2740 and an image dedicated to the paired control and sensitive runs. Its live receipt requires the starting UART write counter, the count after establishing neutral thresholds with the bridge disabled, and the final count after restoring the bench settings. The Pi verifies both differences modulo 256. Each uses the motor power ON and OFF prompts and verified release restoration. For the installed Y fixture, `-Socket6YSweep` selects 2750 and binds its own image, grant, capability and operator prompt. Exercise J29/PG9 with motor power off before accepting the prompt. The dense-foam campaign admits one 2,000-edge outward command from a 10 mm gap to a 12 mm relaxed foam sheet against the far end. The previous 10 mm control provides the verified direction and travel scale. The single pull captures 17 timed SG_RESULT windows, including pre-contact and late-compression readings. With `-Socket6YSweep -Socket6YStartInContact`, the dedicated grant and terminal instead require Y already in contact with the secured pad supported by the fixed frame stop. The firmware bytes and 2,000-edge command are identical. The fixture can experience load for the entire command, nominally 1.021 seconds, with a 1.120-second timer bound from the first STEP edge. The 600 ms guard covers only the final 1,100 edges. This run has zero initial gap and no free-travel baseline. The MCU limits edges and elapsed time independently of UART and StallGuard. The Pi retains available records on cutoff and distinguishes observed motor stall from carriage-only loss and continued compression. Keep motor power isolated after release recovery until the original Y connection is restored. The unloaded sweep report retains the eight raw readings at each speed. The Pi retains the machine lock and results across an observer disconnect.

The `Attended-Socket6 -Socket6YRepeat` campaign uses the tested 2750 threshold-search image. The Windows terminal confirms the free-space mark before pull 1 and the padded mark before pull 6. On free controls, **F** records a smooth full move, **E** an early stop, and **U** an unexpected or uncertain outcome. A pad-only letter reopens the question on the same deadline without consuming the observation. The Pi reports counts by threshold and fixture in `remote_roundtrip.socket6_y_threshold_search.counts`. Completion means the observations were collected. [Fixed sequence, operator controls and interpretation](../firmware/docs/socket6_tmc2209_pilot.md#repeatability-between-sgthrs-16-and-24)

The separate `-Socket6YFree` grant binds one candidate and one non-replayable FULL start to the centered free-space fixture. The Windows operator confirms J29 and clear travel, then verifies return to the mark. The independent power-off recovery confirmation also applies after a fault or declined observation. Look under `remote_roundtrip.socket6_y_free` for the per-leg results and first failed leg, and under `stages` for released SAFE. [Motion sequence and stop evidence](../firmware/docs/socket6_tmc2209_pilot.md#sgthrs-20-during-normal-y-motion)

### Attended Production operator print

Use the operator print campaign on LC-001 to qualify normal head calibration and one full array with the Production image whose SHA-256 begins with `d39162bb`. Windows starts the session through `tools/run_pi_development_hardware.ps1`. The detached Pi owner retains the bench reservation from candidate readback through verified release restoration.

1. Sync and validate the exact pushed app commit using the separate `/home/labcraft/.config/LabCraft/operator-print-fe439433.json` binding. This selects the development copy of LC-001’s confirmed released geometry. Run `Pilot-Lock-Status -BenchMode` before requesting the grant.
2. Preview the session with the following command. Set `$id` to a fresh UUID, `$key` to the SSH identity and `$evidence` to an absolute external Windows directory. Use the same UUID for the operator terminal and the single submission.

   ```powershell
   .\tools\run_pi_development_hardware.ps1 -Action Operator-Print -PiHost 192.168.0.51 -SshIdentityFile $key -WorkflowConfig /home/labcraft/.config/LabCraft/operator-print-fe439433.json -PrintSessionId $id -ReleasedTag v1.3.1 -OutputRoot $evidence -DryRun
   ```

3. Obtain one attended grant for up to 45 minutes, reserving the final 10 for recovery. Start unloaded, vented and inhibited with the E-stop in reach and a safe Z position. Keep the sole Octopus on USB port 3-1 with fixed BOOT/RESET and UART. Open the operator terminal with the command below. Replace `-DryRun` in the preview with `-Execute -ExpiresUtc $expiry -Operator $operator -AttendedConfirmation $confirmation`. Use absolute UTC expiry and the fresh confirmation `I authorize one attended printer head calibration and full array on LC-001`.

   ```sh
   /home/labcraft/LabCraft_printer/env/bin/python -B /home/labcraft/LabCraft_printer-dev/tools/service_motion.py <session-uuid>
   ```

4. Following candidate SAFE, answer the fixture prompt. In the visible hardware-enabled app, connect and home, create the familiar array, load the familiar head and fluid, run **Calibrate Printer Head**, apply it to this experiment and print the array. Inspect the physical result. Allow time to stop, park, unload, vent, support Z as needed, inhibit motor power and close the app before the working portion expires.
5. The Pi records the app exit, newly completed execution plan, applied calibration and artifact hashes. A clean app exit alone cannot qualify the print. Check the physical result with the operator separately. Once the window closes, the operator confirms that the head is unloaded, motion has stopped, the machine is vented, power is inhibited and reset is safe. The Pi verifies custody, restores `v1.3.1`, checks SAFE and releases the reservation.

The app receives a one-use authorization bound to the local owner, child PID, development store and verified firmware. Its launch and bootstrap use the same process ID. A regular desktop launch, updater and standalone DFU remain excluded. A Windows disconnect only interrupts observation. On explicit close or expiry the owner stops its app group and requires physical clearance before a recovery reset. If clearance expires or is declined, retain custody and the original receipt. A fresh release-only recovery grant must confirm unloading, venting, standstill, safe Z and motor inhibit. Retrieve the original receipt using `-StatusOf`.

### Six-driver qualification on LC-001

> The following procedure describes the pinned qualification branch through `6ae9437e`. The [consolidation branch](../firmware/docs/six_driver_consolidation.md#consolidated-builds) defaults to Native2209 Production for offline verification. Its tracked binary is an application image. Keep the existing candidate hashes and receipts intact until the new runner and artifacts are separately qualified.

Use the [six isolated native UARTs](../firmware/docs/lc001_gantry_stallguard_wiring.md#six-independent-tmc2209-uarts). This is an opt-in HIL image. Production stays on its existing release hardware path. The candidate retains the app homing parameters, pressure freshness checks, regulator limit switches and existing STEP/DIR scaling. It has no general app motion mode. A boot admits only one of the two suites below. Start with 2104 to check the new hardware without gantry travel.

Build with `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile SixDriver` after the normal Debug gate. Pin the SHA-256 of `firmware/artifacts/developer/LabCraft_firmware_six_driver.bin` as `SIX_DRIVER_IMAGE` and track exactly those bytes at `firmware/artifacts/LabCraft_firmware.bin` on the qualification branch. Every rebuild changes the timestamp. Verify the pinned candidate and the known-good release before sync.

Preview either action offline with the full local commit and a new UUID per run.

```powershell
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --open-air-candidate <full-commit> --run-id <uuid> --dry-run
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --pi-host 192.168.0.51 --envelope-candidate <full-commit> --run-id <uuid> --dry-run
```

Follow the [2019 procedure](#attended-production-motion-2019) for publication, sync, lock verification, interactive operator terminal and the 45-minute grant including the last ten minutes for recovery. Keep motor power OFF until prompted. Logic stays on, pressure starts at ambient, Z must remain safe with power removed, and the operator attends at the independent cutoff and E-stop. Remove heads, plate and fixtures, empty the gripper and verify clear travel and safe venting. Keep the sole Octopus on USB 3-1 with fixed wiring. Each fixture has its own confirmation and power checks.

- **Open-air 2104** uses `I authorize one attended six-driver open-air 2104 on LC-001 with motor power initially off`. Confirm two connected sensors, two clear outlets, clear P/R homing travel and independent Z support. At the Windows terminal's `six-pressure` prompt switch motor power on and confirm with Y and Enter. Selector 2149 runs [the existing 2104 train](#lab-18-attended-open-air-2104) at 1.0/0.5 psi, with both regulator homes and 20 alternating pulses. The gantry remains disabled. Require both home outcomes, all 24 rows and the existing pulse freshness and settling checks. At `six-recovery` turn motor power OFF and confirm standstill, venting and reset safety.
- **Gantry 2019** uses `I authorize one attended six-driver 2019 on LC-001 with motor power initially off`. Follow the [guarded gantry procedure](#attended-xyz-stallguard-2019) with the six-driver wiring and image. P/R remain disabled. Confirm the fixture, clearance before long Z and inhibited power at recovery. The four motion checks and 25-unit limit are unchanged.

The candidate reports `uart6=1` in SAFE, probe and FULL. Before granting the first lease, verify the same boot and build and the `uart6_ready` progress record after 1006 and 1041. With all bridges disabled the MCU reads six identities and counters, programs one device at a time and rereads all six. GCONF and CHOPCONF use readback. Write-only registers use per-write IFCNT acknowledgment. P/R use the gantry current register value `0x00081f08` and zero SGTHRS and TCOOLTHRS. These checks do not measure winding current.

The Pi owns the six-driver 2104 session and retains its lock and results across Windows sleep or SSH loss. A disconnect cannot confirm a prompt. Once the operator confirms the fixture, the Pi can finish that one train without a Windows heartbeat. Stay at the cutoff and E-stop. Closing the terminal does not cancel the run. An explicit session close, expiry, loss of Pi-to-MCU renewal or a fault still stops further work. Use the physical cutoff or E-stop if necessary.

Windows reconnects by looking up the original session and grant. Follow the [2019 reconnection procedure](#attended-production-motion-2019) to reopen the operator terminal with the same UUID or retrieve the original receipt. Each power prompt retains its original 120-second deadline, subject to session expiry. Never restart the timed command to reconnect. If a reply is lost, check the current prompt and actual power state before acting. The six-driver report omits the Windows heartbeat fields.

The Pi and Windows report `six_driver_uart` with the six counter pairs (initial high byte and final low byte on the wire, +6 modulo 256), 156 UART transactions, setup milliseconds, TIM11 interrupt count and handler cycles. The final `uart6_idle` requires no additional UART transfers or interrupts, TIM11 off, no gantry DIAG fault and inactive unused bridges. The two records must belong to this FULL run. Missing evidence fails qualification.

Always restore `v1.3.1`, verify SAFE 30/30 and host access. If power-off confirmation expires, leave the bench locked until attended release-only recovery. For this 2104 image the required fresh recovery confirmation is `I confirm LC-001 is vented and stationary with Z supported and motor power inhibited for regulator release recovery`. Use the original receipt and the 2019 recovery procedure. **Leave motor power OFF after restoration.** The released image expects the original shared TMC2208 harness.

#### Reading a six-driver 2019 home failure

Follow the normal power-off and recovery procedure first. In `roundtrip.json`, look in `remote_roundtrip.attended_2019.motion_report.host_checks` for `selftest_progress_watchdog`, then `details.gantry_home`. These failure-only progress records require no new command or user input. They cannot grant motion. The scored inventory and home settings are unchanged.

For a failed XY pair, read both axes, including the one that may have succeeded. A single-axis home reports only that axis. A failure before dispatch has no home trace. A missing or unfinished worker has no trustworthy motion snapshot. The collector retains up to four records even if the recent frame list rolls over.

| Record | Interpretation |
| --- | --- |
| `gantry_home` | `axis`, `phase`, `why`, `ok`, and `done` at the last poll before cancellation. `ms` covers that worker's home. `leg_ms` runs from the last move request through home exit, including any following checks. |
| Switch fields | `sw0/sw1` are raw active levels at entry and exit. `cand/conf/rej` count debounce candidates, confirmations and rejections during this home, including restarts. `sat=1` means a counter saturated. `seen` combines the seek latches, `raw` is the last reported seek level and `fs` is the fine latch alone. Interpret seek fields only for phases reached. |
| `gantry_move` | `pos0/pos1` are logical positions at entry and exit. Successful fine homing zeros the axis before the final backoff. `coarse` is the absolute position change over the coarse phase, `cs/cr` are the coarse latch and raw level. `from/cmd/toward` describe the last move's start, requested magnitude and direction (1 toward home). `arr` is its target timer reload when started. |
| Move outcome | `start` and `term` use [Stepper's direct move enums](../firmware/Core/Inc/Stepper.h). Start 0 means started, 6 means limit blocked. Terminal 0 means no terminal reason, 1 completed, 3 stopped on a limit and 5 start rejected. `fail/to` are move-start failures and individual move timeouts. Positions are controller accounting without encoder feedback. |

Use the first failed scored row's `phase` for the suite stage. A skipped row's `home_to=1` alone cannot establish a timeout. `wait_timeout` means the worker missed the outer deadline. `move_timeout` means a move inside the home expired. `fine_unconfirmed` means the fine leg completed with the raw input active and no confirmed fine stop. `release_stuck` means the release search could not prove a stable clear input. Even a completed final backoff can leave `sw1=1`. Inspect the flag, sensor and drive with power inhibited before another attended attempt.

The current Y direct-drive TIM7 setup uses a 90 MHz clock, prescaler 0 and a 16-bit reload. At double-edge stepping the requested 1,000 logical units/s would require ARR 89,999. The planner caps it at 65,535 (about 1,373 units/s). A full 1,000-unit release and an uninterrupted 8,000-unit fine approach would account for about 0.728 and 5.825 seconds respectively, excluding coarse travel, debounce and scheduling. X uses 32-bit TIM2. These are planning estimates. Use the recorded phase and switch evidence to diagnose a specific run.

#### Reading the six-driver 2104 setup trace

For the SixDriver selector 2149, start with test 2148 (`pressure_home`). Its single scored result includes the pair duration `home_ms` and a separate `ok`, `phase` and `why` under each prefix `p_` and `r_`. A worker can finish with a failed home. Both must succeed before pressure setup or any pulse. A gate failure before dispatch has no home observations.

2148 uses the app's `HOME_PR_BOTH` settings for each regulator. The fast and slow seeks request 10,000 and 1,000 units/s. The 1,000-unit backoff parameter gives a final commanded withdrawal of 250 units from the confirmed fine stop. Actual switch clearance depends on the motion during switch confirmation.

For the open-air 2104 sequence, R receives 0.5 psi before activation. While R settles, P stays paused. Expect no P start requests or STEP transitions (`tries=0`, `start=255`, `edges=0`) during this phase, even if P reports its saved ambient target or the motor remains enabled after homing. Only after R qualifies does P receive 1.0 psi and start. Each channel has 15 seconds to qualify with a current reading. A failed R setup leaves P idle. Both regulators pause before the saved setpoints are restored. The normal shutdown and operator vent check still apply.

Find the two `reg_home` progress records in `remote_roundtrip.attended_2104.pressure_report.host_checks` under `selftest_progress_watchdog.details.regulator_home`. A progress frame's pass flag describes the report. Use its `ok` field for the channel outcome. A missing record means the evidence is incomplete.

| Fields | Meaning |
| --- | --- |
| `ch`, `ms` | P is 0 and R is 1. Elapsed time runs from the common dispatch window to each stepper's own exit, or collection if it never finished. The workers run concurrently. |
| `phase`, `why` | Last stage is `none`, `check`, `release`, `coarse`, `probe`, `pre_fine`, `fine` or `backoff`. Reasons include `ok`, `no_worker`, `busy`, `start_rejected`, `move_timeout`, `terminal` (unexpected motion outcome or endpoint), `release_stuck`, `switch_missing`, `worker_failed`, `canceled`, `interrupted` and `pair_timeout`. The pair deadline uses the completion bits captured before cancellation. |
| `sw0`, `sw1`, `on`, `off`, `seen` | Initial and final asserted switch levels, sampled assertion and release counts during stepping and at exit, and the home algorithm's latched limit observation. Brief changes between samples can be missed. |
| `tries`, `starts`, `last` | Move attempts, accepted timer-driven starts and last start status, using the `start` codes below. Includes release moves and retries. |
| `en`, `tmr`, `edges` | Whether the MCU enable output was ever asserted and the timer with update interrupt ever observed active at a move start, plus total commanded STEP transitions since dispatch. The count includes both edges and a final return low. These signals cannot verify motor current or shaft travel. |

After both homes, selector 2149 sends `reg_setup` samples through the existing self-test progress frames while 2104 waits for R and then P. The collector keeps up to 128 rows in the `selftest_progress_watchdog` check under `details.regulator_setup` in `remote_roundtrip.attended_2104.pressure_report.host_checks`. Look here even when the pulse count is zero. Samples are observational and do not replace any scored row, grant, heartbeat or recovery check.

| Fields | Meaning |
| --- | --- |
| `ch`, `ms` | Channel 0 is P and 1 is R. Time is milliseconds since the post-home baseline. Both channels are sampled about every 500 ms during setup and again at setup exit. |
| `raw`, `fresh`, `target`, `ctl` | Last pressure reading, whether it is valid and at most 20 ms old, requested target and ramped target. All three pressure values use sensor counts. A stale reading cannot qualify a pulse. |
| `hz`, `dir`, `tries`, `start` | Latest requested rate in logical units/s, logical direction (1 increases pressure), number of continuous move requests and last start result. 255 means no request, 0 started, 1 immediate, 2 unavailable, 3 busy, 4 invalid, 5 position out of range and 6 blocked by limit. The rate and direction persist after stopping. |
| `edges`, `busy`, `tmr`, `en` | Cumulative STEP transitions commanded since the baseline, steps pending, timer counter and update interrupt enabled, and driver enable output asserted. These are MCU observations. Shaft travel requires independent observation. |
| `home`, `inner`, `homing` | Current home switch, inner limit and homing state. Brief transitions may occur between samples. |
| `fault` | 0 clear, 1 continuous start rejected, 2 unexpected stop or inactive timer. A drive fault blocks further regulator starts and pulses on both channels for this boot and fails 2104 with `drive_fault` when teardown completes normally. |

Compare the first nonzero request, timer state and edge deltas with observed motor travel and fresh pressure. A growing edge count alone cannot distinguish a stalled motor from a pressure-path issue. If the drive is healthy but R never becomes ready, the existing 15 s `refuel_setup` timeout still applies. The normal 20-pulse inventory and final idle check remain mandatory for a pass.

### Attended XYZ StallGuard 2019

Use the [four native gantry UARTs](../firmware/docs/lc001_gantry_stallguard_wiring.md#convert-the-tested-z-fixture-to-native-gantry-uart) unchanged from the paired-X UART proof. The `GantryStallGuard` build is for the head-free LC-001 gantry only. Pressure motor starts are blocked. All four TMC2209s use address zero on separate lines. P/R retain the PF2 broadcast. No collision, pad, pressure change, threshold search, diagnostic override of the optical switches or deliberate trip is part of this run.

Build on Windows after the default firmware gate with `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile GantryStallGuard`. The separate output is `firmware/artifacts/developer/LabCraft_firmware_gantry_stallguard.bin`. For this qualification branch the tracked binary must be byte-identical to that output and match `STALLGUARD_IMAGE` in `tools/hil_pilot_contract.py`. A new build requires a new verified pin. The unmodified Production build is still the default.

Follow [the 2019 procedure](#attended-production-motion-2019) below, including the fresh session UUID, bench exclusion, power gates and final release verification. Use `I authorize one attended XYZ StallGuard 2019 on LC-001 with motor power initially off` in place of the standard confirmation. The same firmware wrapper action is `Attended-2019` with `-Attended2019Id`. Start with the three switches clear and both X motors connected. Provide for loss of holding torque at any position without obstructing Z. **Keep motor power off after recovery.** The release uses PC6 for the shared 2208 bus. Restore the original carriers and wiring before powering motors with released firmware.

The candidate reports `sg_xyz=1` during SAFE, probe and FULL. Before the Pi grants motion, the MCU checks all four drivers while disabled and transmits the P/R settings. The initial SGTHRS values are 24 on both X drivers, 20 on Y and 16 on Z. X and Z are provisional. Y retains the native setup value. All four use TCOOLTHRS 1000. The test checks the response at these settings and the existing suite's speeds. A clean result cannot establish collision sensitivity or detection at all speeds.

This 2019 candidate uses the same gantry homing parameters as the app and guarded 2097. The coarse and fine rates are 10,000 and 1,000 Hz. The 1,000-unit backoff request leaves each released axis at +250. Check the reverse and diagonal X span of 43,750 and the long Z span of 79,750. The absolute endpoints and 25-unit drift limit are unchanged. The earlier fast-home StallGuard 2019 image is retired.

The collector requires `sg_ready_24_20_16` before renewing motion, then correlated `sg_clear_2012`, `sg_clear_2013`, `sg_clear_2015`, `sg_clear_2016` and `sg_clear_end` progress stages in order. Each clear stage verifies the four interrupt routes, an untripped latch, idle TIM11 and unchanged UART transfer and interrupt counts. Review `attended_2019.motion_report.host_checks` and the validation summary. Missing, repeated or contradictory evidence fails qualification. A `sg_fault_N` stage records the first latched DIAG mask (1 right X, 2 left X, 4 Y, 8 Z, 0 for a failed guard check). Inspect the last completed row and preceding progress before attributing a trip to excess sensitivity. An obstruction or electrical fault is also possible. Inhibit power with Z safe and use verified recovery. Never continue from a guessed position.

### Attended StallGuard timing 2097

Use the same LC-001 wiring, driver settings, unloaded fixture, motor-power isolation, operator attendance and release precautions as [XYZ StallGuard 2019](#attended-xyz-stallguard-2019). Require both X motors connected, a square gantry, all home switches clear and working, unobstructed XYZ travel and Z safe on loss of torque throughout. No intentional impacts. Leave motor power OFF until the Windows fixture prompt.

After the required Debug gate, build `powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config Debug -DiagnosticsProfile GantryTiming`. The qualification branch pins the exact bytes of `firmware/artifacts/developer/LabCraft_firmware_gantry_timing.bin` in the tracked binary and `TIMING_IMAGE` in `tools/hil_pilot_contract.py`. This profile uses selector 2097 in place of 2019 for its motion lease. Legacy Developer 2097 still has its own TMC2208 setup and geometry. Use only the attended wrapper with this harness.

Preview on Windows with the actual full commit and a fresh UUID. The preview stays offline.

```powershell
.\tools\run_pi_development_firmware.ps1 -Action Attended-2097 -Attended2097Id <session-uuid> -CandidateCommit <full-commit> -BenchMode -ReleasedTag v1.3.1 -PiHost 192.168.0.51 -PilotMachineUuid 29e9ecec-9fed-48e4-be7d-69d8e40bdea7 -DryRun
```

Publish only the approved untagged revision. Require a fresh attended 45-minute grant with the last 10 minutes reserved for recovery and the exact confirmation `I authorize one attended StallGuard 2097 production homing and XY timing run on LC-001 with motor power initially off`. Use the normal Status → Sync → Validate procedure and Pilot-Lock-Status. Open the [operator console](#attended-production-motion-2019) in a visible Windows SSH terminal with that session UUID. Replace `-DryRun` with `-Execute -Operator <operator> -PilotExpiresUtc <expiry> -SshIdentityFile <key> -OutputRoot <external-directory> -AttendedConfirmation <confirmation>`. Never reuse the session to retry a flash.

1. After one flash and SAFE 30/30, verify the fixture, turn motor power ON and confirm with Y and Enter. The Pi checks a non-actuating 2097 probe, the same boot and build, and a single FULL start. The MCU verifies all four drivers while disabled. The collector requires `sg_ready_24_20_16` before granting motion. The normal Pi lease, DIAG stops, home switches and cable guard remain active.
2. The controller homes Z for clearance and XY once to settle, then measures three consecutive XY homes. All homes use the app's `HOME_Z` and `HOME_XY` parameters (10,000 coarse, 1,000 fine, 1,000 backoff). The final backoff leaves each axis at 250. Only Y moves to reach the anchor (250, 500). Each isolated pair travels to (44000, 500), (250, 34000) or (44000, 34000), returns to the anchor and rehomes. Finally the same three pairs run together from the anchor without intermediate homes. Two consecutive XY homes complete that measurement. The maximum is nine XY homes, four short anchor moves and twelve long legs. There is no long Z leg or intentional impact. Motion faults, DIAG, missing switch evidence or incorrect backoff end the sequence.
3. At recovery, verify standstill and Z support, turn motor power OFF and confirm that reset is safe. Require verified `v1.3.1` restoration, SAFE 30/30, normal access and final read-only status. Leave motor power OFF with this harness. Follow the 2019 recovery procedure on interruption. Never restart to collect missing data.

Inspect `remote_roundtrip.attended_2097.motion_validation` and the adjacent `motion_report`. The current image requires twelve leg groups (2087 move, three 2088 phases, 2089 timer), eight ordered `2097 xy_timing_home` rows, one `2097 xy_timing_capture` summary, `sg_clear_end` and standstill. The earlier fast-home images and grants cannot start this sequence. A valid capture can still report a slowdown. `timing_alert` flags mean cruise time outside 25 µs ±1%, pending updates or deadline misses.

For the LC-001 comparison, the fast-home run at `2a1cb5af` had X/Y baseline spans of 22/8 units and combined offsets of 22/2. Compare the first three homes before interpreting travel. The new X excursion is 43,750 units, down from 43,900, with Y unchanged at 33,500. Both runs use the same 40,000 edges/s and 140,000 edges/s² coordinated profile. The comparison changes homing speed and backoff together.

Each home row reports `seq` and cumulative long `legs` (0, 0, 0, 2, 4, 6, 12, 12). The X and Y suffixes `s/r/c/f/g` identify the start position, first raw assertion seen by EXTI during the fine seek, TIM5 debounce confirmation, stopped position just before zeroing, and fine-move generation. All positions are signed firmware coordinates. A change between confirmation and stop can include pulse accounting. These samples cannot establish physical slip. The Pi reports `homes` with signed changes from the first measured home and the travel between the three events.

The three baseline stopped readings must span at most 25 units on each axis. Each isolated return must be within 25 of the first measured home before further travel. The combined return and its immediate no-travel repeat are collected together before scoring. Both must independently be within 25 of the original reference. A good repeat cannot clear a failed return. Summary `xd/yd` measure the combined return, not the repeat. If the run fails, inspect the raw rows. For a complete set, `tools.service_motion.timing_measurements(rows)` gives the measurements separately from the session verdict. Do not substitute this for successful validation.

The programmed interval uses ARR + 1 at 90 MHz. DWT runs at 180 MHz. A timestamp follows the STEP GPIO writes. Simultaneous X and Y edges count once. The first edge has no prior interval, and each following interval belongs to the arriving edge's phase. A restart belongs to the edge making the decision. First and last restart indices are one-based across the move, with zero for none. Compare the sampled CNT range to the remaining-time guard of 1,125 ticks at cruise. IRQ duration spans entry instrumentation through the HAL handler return, including preemption and the added edge counters, excluding final bookkeeping and exception return. Terminal shutdown is separate. These samples measure electrical commands in instrumented firmware. They cannot establish carriage speed or rule out mechanical slip.

### Attended Production motion 2019

With current firmware, row 2016 first verifies the released axis at +250. It approaches +100 at 3 kHz and requires the switch still clear before commanding the original 200-unit crossing toward -100 and homing from the asserted switch. A failed approach prevents the crossing. No physical frame contact is intended.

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

The selected test homes Z for clearance, then X and Y individually. Each coarse seek retains the configured guard and is additionally limited to the fixture envelope plus 3,000 controller units (Z 25,000, X 45,000, Y 35,000), with 20 seconds per home. With current firmware, three bounded coordinated XY commands start at the verified (250,250) home backoff and target (400,400), (250,250) and (350,350). Earlier (100,100) home evidence applies to the earlier firmware only. Only the second terminal interrupt suppresses its own event-group post. The production waiter must publish the rejected completion exactly once. The test checks exact endpoints and edges, low STEP outputs, released timer ownership, one terminal callback per move and the existing 3,500-cycle ceiling. The per-leg masks and terminal cycle counts travel in result 2002. A host replay rejects missing or out-of-order path evidence. The test exercises the effects of a rejected post. Its result measures neither the frequency of real queue saturation nor the timing distribution of the broader 2100 suite.

### LAB-18 attended open-air 2104

The open-air version of test 2104 uses the existing interleaved production dispense queue. The pressure-regulator home routine references the print and refuel syringes and checks both home outcomes. Targets are 1.0 psi print and 0.5 psi refuel. The train requests ten alternating cycles at 20 Hz, with print and refuel pulse widths of 1,300 and 3,000 microseconds. A head-free outlet vents to atmosphere on each pulse. Fresh pressure below the target band can legitimately delay subsequent pulses.

The optional FULL firmware selector 2149 enters these operations directly. It records initial pressure settling on each channel, readiness before and after the refuel quiet delay, and the MCU timer-start tick at each pulse. The initial pilot allows up to 15 seconds for each setpoint, 15 seconds for readiness at each pulse and 90 seconds for the complete train. Each wait ends as soon as the regulator is ready. These are provisional limits for the head-free fixture. Record which limit fired if the train cannot complete. The 20 ms sample age rule applies at every start. The historical slip and pressure-recovery counts remain diagnostic observations on this fixture. On exit, the MCU cancels incomplete dispensing, pauses regulation and checks for closed regulator valves and an idle printer. The normal GOODBYE shutdown vents, disables the motors and closes the regulator valves.

Inspect a collected JSON report on Windows with `env\Scripts\python.exe tools\pressure_cadence_report.py <report.json>`. It checks the ordered result inventory, handshake, 20 successful alternating starts, per-start age and wait accounting. It reports lateness against both the current scheduled pulse and the original 25 ms spacing, so rebasing the scheduler after a slow recovery cannot hide accumulated delay. Times with fresh but unready pressure, times with a stale sample as the only observed blocker and times with overlapping or unknown conditions have distinct totals. A wholly healthy train can report zero freshness waits. Timer-start timestamps describe MCU command timing. Droplet delivery requires a separate physical measurement.

The separate `Attended-2104` entry point admits one train on LC-001 per grant. At entry the attending operator confirms both pressure sensors are connected, no head is fitted, the unobstructed outlets can vent safely, pressure starts at ambient, the regulator drives can home, the gripper is empty, the envelope is clear and the emergency stop is within reach. The fixed Octopus, Pi USB port 3-1, BOOT/RESET and UART connections must stay in place. Reset and vent must be safe throughout. Grant at most 45 minutes and reserve the last ten for recovery.

Dry-run the exact untagged build with the existing Windows command:

```powershell
$candidate = git rev-parse HEAD
$runId = [guid]::NewGuid().ToString()
.\env\Scripts\python.exe tools\run_timed_safe_pilot.py --open-air-candidate $candidate --pi-host $piHost --run-id $runId --dry-run
```

For the approved session, use the same arguments with `--execute --operator $operator --expires-utc $expiresUtc --ssh-identity-file $key --output-root $evidenceRoot --attended-confirmation $confirmation`. Use the operator's current confirmation for this fixture. The accepted text is `I authorize one attended open-air 2104 on LC-001`. Take expiry from the grant time. Run the command once. It includes status, isolated sync and validation, installed writer exclusion, timing, one candidate flash and strict SAFE, a non-actuating probe, one FULL train, a verified v1.3.1 restoration and final status.

The Pi consumes a SQLite permit before sending FULL START. A SAFE probe must first return the expected 2104 capability, build stamp and retained MCU boot count. The MCU emits build and boot again and waits for the first run-specific RESUME before homing. The Pi renews permission on correlated progress frames while the grant is active. A 1.5-second MCU deadline stops admission at the timer and cancels the diagnostic if renewals cease. The legacy 2104 grant also requires the Windows heartbeat on SSH. EOF or three seconds without a heartbeat requests closure. The [six-driver grant](#six-driver-qualification-on-lc-001) uses the Pi-owned workflow with two operator power prompts. The Pi owner survives the client to perform recovery. A reset or fault ends this single-train attempt. A failed train keeps its failed verdict after successful restoration.

Use the original roundtrip receipt with `-StatusOf` or `-CloseOf` for reconciliation or revocation. An emergency stop takes priority over software close. Raw probe, pressure results and any crash checkpoint are under the external Pi session's `attended-2104` directory. The Windows report includes the timing analysis and final released-state proof. The initial session qualifies only this fixture and workload. [Session capability design](hil_development_cycle_audit.md)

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

### DRIVER1 attended motion qualification

The DRIVER1 fixture uses the fixed Y home-side frame. The grant binds its optical-to-frame distance in active Y edges, the candidate, machine and recovery image. The original single-diagonal trial used an estimated 800-edge gap on LC-001. The Pi verifies the native HELLO against the SAFE boot, homes the axes and executes one diagonal. DIAG terminates motion on receipt. With no trip the local cutoff is 1,800 Y edges after the optical crossing for this fixture. The operator confirms motor power ON before homing and OFF before recovery. See the [fixture, limits, evidence and rollback](../firmware/docs/driver1_y_stallguard.md#home-side-frame-stop-trial).

The separate `-Driver1ThresholdSearch` grant adds up to 20 automatically scored trials using `-Driver1FrameGapEdges 708` for the observed LC-001 contact reference. Each threshold and approach speed gets a matched clear-space diagonal before contact. Each contact receipt records the signed offset and whether it falls within ±0.2 mm (20 active edges) of the reference. The MCU cuts at 128 edges beyond expected contact if PG15 does not fire. The exclusive Pi session owns the two UARTs and keeps the flash and motion receipts. The operator stays at the cutoff throughout and confirms only the two power transitions. [Automatic DRIVER1 threshold search](../firmware/docs/driver1_y_stallguard.md#automatic-driver1-threshold-search)

The `-DualXProof` option binds a separate LC-001 image and a free-space fixture on the DRIVER1 lane. The Pi owns both UARTs, requires independent driver counters on each boot, scores the right and left DIAG lines against the native motion and queue evidence, and records the release SAFE after power-off. [Dual-X motion bounds and Windows prompts](../firmware/docs/lc001_gantry_stallguard_wiring.md#attended-dual-x-checkout)

### LC-001 supported Z free-space check

For DRIVER0 Z, the separate `-ZProof` fixture binds the exact Z qualification artifact, one supported free-space run and its own operator confirmation. The Pi records Z register-write counts, native queue status, the PE1 stop and the Z enable state under the session's `z-proof/z` directory. Recovery requires the operator to support Z and inhibit motor power before restoring the release. [DRIVER0 wiring, motion and rollback](../firmware/docs/lc001_gantry_stallguard_wiring.md#install-driver0-for-the-z-free-space-check)

The native gantry qualification uses `-Action Attended-Driver1 -DualXProof -NativeGantry` with a separate image and confirmation. The paired-X runner checks four native ports before either move and preserves the disabled-bridge, physical reset, SAFE, stop-source and queue evidence requirements. Each leg stores four IFCNT pairs, setup timing and interrupt counters in `native_uart`. Missing records or activity during the armed move fail the proof. After recovery keep motor power inhibited on this harness. [Wiring and rollback](../firmware/docs/lc001_gantry_stallguard_wiring.md#convert-the-tested-z-fixture-to-native-gantry-uart)

### Paired-X reset evidence

After the right trip and the operator's power-off RESET, the Pi adds `--collect-boot-reset` only to the second SAFE collector. It checks the HELLO echo against the run ID and listens for the one-time startup packet for a 250 ms window before START. It continues processing delayed packets during SAFE. This adds no flash, reset or motion command.

The supervisor verifies the same MCU image, a fresh SAFE 30/30 run and a unique live reset origin on the debug UART. The origin must be the next pin reset or that pin reset followed immediately by the MCU's documented software recovery. The second power prompt also requires a fresh native handshake on that boot and clear fixture inputs.

The receipt records `dual_x.reset_witness.reset_path`, `reset_boot` and `reset_source`. Normally the source is `startup_reset_report`. Only an explicit null permits the `debug_and_safe_1041` source. It requires the matching SAFE handshake through GOODBYE, a unique live HELLO boot summary and matching retained boot, reset cause, watchdog state and unchanged fault and watchdog counts. The raw packet field stays null. Missing corroboration, a conflicting packet, another reset or changed fault history ends the trial before the second power prompt. Keep motor power off for verified release recovery.

### LC-001 dual-X frame threshold search

Use the attended DRIVER1 wrapper with `-XThresholdSearch`, one pinned candidate, the LC-001 bench grant and exact released recovery. The Windows console provides power-on, one observation of the first verified frame stop, and power-off. Each search starts at SGTHRS 24 and can select 1–48 on one boot. A verified late or missed trip increases sensitivity, and a free-space trip lowers it. The qualification limit is 320 commanded edges after earliest contact. The local observation cutoffs are 2,000 and 2,500 edges after the raw switch at 2,000 and 7,589 X edges/s, respectively. Reconnection retrieves its journal. The Pi records the fixture bounds, matched-speed controls and contact evidence before restoring the release. [Fixture and scoring contract](../firmware/docs/lc001_gantry_stallguard_wiring.md#paired-x-threshold-search)
