# HIL-10L · Water connection and recovery rehearsal

D04 and D05 remain closed to hardware. The [Water run sheet](hil_10h_water_run_sheet.md)
describes the proposed loaded test. This milestone exercises the connection and
one controlled stop in a Windows simulation, with separate parent and child
processes, the Qt application and an in-memory UART. The existing Pi Water
launcher continues to use its scripted peer and has no inspection authority.

## One connection for both checks

The owner reserves the rack hold before the worker can claim the session.
The fixture response comes first. The [app connection](../tools/qualification/hil/d04_link.py)
allows one open attempt, serialized with revocation. It rechecks the same
confirmed experiment, machine, calibration, rack geometry, owner contact,
work permission and hold around the injected factory call. A changed
observation or expired permission closes the returned stream before HELLO.
Check the request and returned endpoint against the existing monitored app
settings. Use the same stream for the reader, queue and controls.

| Setting | Required value |
| --- | --- |
| Device name and port | `/dev/ttyAMA0` |
| Baud | 115200 |
| Exclusive | True |
| Read timeout | 100 ms |
| Write timeout | 250 ms |

Every write rechecks the stream and settings inside the permission check.
A short write stops subsequent dispatch. Neither a timeout nor a failed
write establishes how many bytes arrived. The timeout does not bound a
driver open, flush, mechanical stop or restoration. The simulated descriptor
cannot establish the physical device identity or lock state.

The [feedback sequence](../tools/qualification/hil/d04_feedback.py) exercises
the application Controller, Model, command queue, reader and saved progress.
D04 covers pickup from slot 1, A1 through D1, Pause and Resume at B1, return,
withdrawal and shutdown. D05 observes history lookups and responsiveness in
the same session. The normal path still requires the entire recording,
independent replay, withdrawal confirmation, app retirement and closing
checks. There is no second connection for D05.

## When the operator stops

**If clearance is uncertain, stop for Conary.** Keep the rack hold. Do not
issue a compensating gripper command, retry, Home, park, disconnect sequence,
reset or flash. Follow the agreed [rack procedure](rack_transfer_recovery.md).
The observation panel cannot stop the machine. Application Review Rack and a
HIL inspection are separate decisions.

| Simulated outcome | What the owner may do |
| --- | --- |
| Worker dies, contact expires, or evidence is missing | Preserve the failed session and hold. No inspection shortcut or automatic restoration. |
| Named reviewer stops at first Open, loaded or withdrawn | Check for the controlled stop described below. A refusal alone gives no recovery permission. |
| Device busy, operator uncertain, prompt canceled or proof changed | Retain the hold and failed result. A different session cannot take over. |
| All post-stop checks pass | Close for release recovery only. Verify release and SAFE. The test still failed. |

For the controlled case the [worker](../tools/qualification/hil/d04_channel.py)
stops host dispatch, cancels timers and pending work, waits for the reader
and closes its stream. It records the failed checkpoint, confirmation
history, parent and worker identities, session binding and write count in
`d04_stop_v1`. The same transaction changes the claim from `claimed` to
`stopped`, so it cannot send again. The parent requires the fingerprint
over the original pipe, clean exit of that child and a closed channel.
The parent also checks that the saved prompts and decisions match its
own copy. There is no successful transfer or service receipt.

The [inspection](../tools/qualification/hil/d04_inspection.py) checks the
stop record and a separate owner-side idle check before and after the
response. This check is an injected simulation input. There is no default
answer or live port scanner. The parent retains the session lock, moves
the work to `interrupted` and keeps contact during the prompt without
holding a database transaction. The [panel](../tools/qualification/hil/d04_operator.py)
requires a fresh response from the original reviewer to all seven observations.
The printer is stopped, drives inhibited, original head back in slot 1,
gripper empty and clear of the rack, pressure ambient, and reset and venting
safe. An expired or incomplete response leaves recovery blocked. The owner
records clearance and requests close together. A release failure still
requires recovery. No answer resumes printing or changes saved well credit.

## Reproduce and roll back

Run from the isolated Windows worktree.

```powershell
.\tools\run_worktree_tests.ps1 -PytestArgs @(
    '-q','--runxfail','tests/test_hil_d04_connection.py',
    'tests/test_hil_d04_application.py','tests/test_hil_d04_development.py',
    'tests/test_hil_d04_feedback.py','tests/test_hil_d04_process.py',
    'tests/test_hil_d04_operator.py','tests/test_hil_d04_qualification.py',
    'tests/test_pi_hil_session.py','tests/test_pi_water.py'
)
```

The [connection tests](../tests/test_hil_d04_connection.py) include
stops at all three post-connection prompts, an abrupt exit before the first opening, stale evidence, a
busy or reopened device, cancellation and changed reviewer. The two
depth-first B1 race controls leave extra time after the paused position
report for the application to persist its credit. Resume schedules the
next depth report. Keep the alternating frame and ordering assertions.

Physical qualification still needs a reviewed hardware runtime, device
lock and idle evidence, actual recorder and release integration, and an
agreed recovery path for loss of the worker or supervisor. Review the
fixture and obtain separate admission and an attended grant before any
machine run. This work establishes no physical grip, pressure, clearance,
droplet delivery, Pi timing or restoration.

To undo this change, preserve the evidence and revert the local HIL-10L
commit with its Production artifact to return to `61a77e1a`. No Pi
checkout, installed helper or machine data changed.
