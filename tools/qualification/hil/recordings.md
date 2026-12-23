# Archived pressure recordings

For a current case start with [local replay](README.md#try-it-locally).
Both `preview-v5` and `replay-v5` use [the HIL-9E source check](candidate.py).
A newer application tree can fail before the recording is read. Use the
matching historical checkout and verified original binary. Preserve the
verifier and evidence. Neither command launches hardware.

## Pressure v5 qualification replay

Use the [HIL-9F batch](../../../docs/hil_9f_candidate.md) from a source
checkout with the archived HIL-9E Pressure binary at
`firmware/artifacts/pressure/LabCraft_firmware_pressure.bin`. A new build
has a different stamp and cannot replace it. The preview verifies the
source and bytes and lists all six workloads with admission closed.

```powershell
.\env\Scripts\python.exe -B -m tools.qualification.hil preview-v5
.\env\Scripts\python.exe -B -m tools.qualification.hil replay-v5 C03 $folder
```

The second command takes one saved offline case. The folder contains
`observations.json` with exactly four fields. Use
[the example generator](../../../tests/fakes/pressure_candidate.py)
and [reader tests](../../../tests/test_pressure_candidate.py) for the
complete input shapes. Preserve raw observations and independent IDs.

* `case` matches the selected C01, C02, C03, C04, D01+D02 or D03.
* `baseline` holds the release state SHA-256 and the original sealed
  state and SAFE evidence, as in the inhibited workflow.
* `item` contains the sealed entry SAFE, observer with raw CP2102 bytes
  and diagnostics, start and drain times, and the closing SAFE witness.
  C02 uses its FULL boot and build witnesses instead of a closing SAFE.
* `work` holds the four service cases for C01, the probe, train,
  confirmation and trace digest for C02, or the app event stream.
  Supply no verdict, grant, synthetic EXIT or assumed clock offset.

The preview returns 0. Replay returns 2 on review and 1 on invalid
evidence. Review leaves custody, restoration, hardware observations and
sign-off open. These inputs cannot serve as an attended-session journal.
The CLI has no transport, firmware installation or live approval mode.

[HIL-9G](../../../docs/hil_9g_c01.md) uses the same decoder in the
separate [C01 bench workflow](../../../docs/pi_development_workflow_plan.md#c01-on-lc-001).
[HIL-9I](../../../docs/hil_9i_c02.md) uses it for a separately authorized
[C02](../../../docs/pi_development_workflow_plan.md#c02-on-lc-001) on the same image.
C01 checks six empty EXIT summaries and C02 checks three. Neither
exercises a vacuum exit. [HIL-9K](../../../docs/hil_9k_c03.md) requires
an empty summary in each C03 SAFE and a complete EXIT in the app generation.
[HIL-9M](../../../docs/hil_9m_c04.md) requires three empty EXIT summaries,
200 starts per port and 400 timer completions for C04. D12 requires
three empty EXIT summaries, zero pulse starts and regulator arm attempts
only in the application generation. C03, C04, D12 and D03 use
[one clock comparison](../../../docs/hil_9m_c04.md#comparing-the-two-clocks)
for shutdown and any EXIT. The host gap and pulse limits stay unchanged.
The supervised check and offline replay share the same pressure, shutdown
and EXIT assessment. Only the bench workflow verifies the operator grant,
predecessor, session ownership and release.

## Offline Pressure v5

[HIL-9E](../../../docs/hil_9e_exit_evidence.md) adds four raw refuel
conversions and the EXIT outcome to the standard Pressure debug log.
The [reader](exit_evidence.py) validates the complete CP2102 stream
against one local image. It keeps the v4 shutdown and peak checks.
It cannot start a session, extend a permit or qualify the printer.

Use the saved bytes and independently established identities. Supply
the HELLO sequence numbers in order, the boot count and, for C03 or
D03, the app HELLO P2 motion session. For example, given those inputs
for D03, the following extracts the terminal readings.

```python
from tools.qualification.hil.exit_evidence import review

result = review(observer_bytes, image=pressure_image_bytes, case="D03",
                boot=boot_count, runs=hello_sequences, regulator_session=hello_p2)
exit_record = result["sessions"][1]["vacuum_exit"]
print(exit_record["sample_ids"], exit_record["raw"], exit_record["published_ms"])
```

Missing evidence raises an error. A clean decode returns `review` and
`physical_qualification=False`. C03 requires the pre-staged ambient
target. D03 requires direct Restore/Close. No synthetic record or
host ACK time substitutes for a board observation. The reader cannot
validate the actual app sequence, dwell or physical response on its
own. Use the [offline regression tests](../../../tests/test_pressure_exit_log.py)
for example inputs and refusal cases.

## Offline Pressure v4

[HIL-8E.7e](../../../docs/hil_8e7e_recorder.md) records a short window on
each side of the shutdown vent commands. The preview remains offline.
[HIL-8E.7f](../../../docs/hil_8e7f_c01.md) and
[HIL-8E.7g](../../../docs/hil_8e7g_c02.md) use separate C01 and C02
grants for the final image. The owner and independent replay use
the same decoder. Only the C02 verifier with a matched trace can record
a [shutdown venting note](../../../docs/hil_8e7g_c02.md#c02-shutdown-venting-note)
in `details.vent_spike`. The receipt includes the rejected reading and
actual gap. Any other rejection in a complete matched capture leaves
`rejected_samples` on the failed item without a successful receipt.
Exercise the synthetic examples from the worktree root.

```powershell
.\env\Scripts\python.exe -B -m pytest -q tests/test_pressure_shutdown_log.py tests/test_pressure_rejection_log.py tests/test_c02_qualification.py
```

For local analysis, pass the ordered IDs from the session and the build
identity derived independently from the reviewed image. The following
function reads an open-air recording. It never opens a serial port.

```python
from hashlib import sha256
from tools import hil_pilot_contract as contract, pressure_performance_log as perf


def review_shutdown(log_path, image_path, run_ids):
    image = image_path.read_bytes()
    build = (sha256(image).hexdigest(), contract.pilot_build_stamp(image))
    return perf.verify(log_path, run_ids, open_air=True, export_points=True,
                       recorder_version=4, recorder_build=build)
```

A complete rejected capture raises `perf.RejectedSamples`. Inspect
`exc.evidence["sessions"]` for the affected generations while preserving
the failure. Each `shutdown` record includes raw TIM5 endpoints and
chronological visits. Pin values are true, false or unknown. A decoder
result alone cannot establish which firmware was installed or qualify
a session. Never derive the expected IDs or build from the log itself.
