# HIL-9G | Pressure v5 on motor-inhibited C01

**Local preparation only.** The shared Windows and Pi workflow now
recognizes the [HIL-9E image](hil_9e_exit_evidence.md) for one passive
suite. The bench stage carries only that binary. All parent pins stay
empty. No hardware qualification, powered admission or release follows
from this stage.

| Identity | Expected value |
| --- | --- |
| Firmware and app source | `3b7358cb12d4db85c6889f532e533aa055850aa9` |
| Pressure v5 SHA-256 | `fdec9d56d483e17f7916ed31874b69fed0072e0ebe898b3b78354057d548e58a` |
| Build stamp | `Dec 21 2026 18:37:59` |
| Size | 358,264 bytes |
| Recovery | v1.3.1 at `7349a5492f096c2537ecc07a632016c1b625fbb9` |

## What C01 measures

The first SAFE, four passive service cases and closing SAFE must give
six distinct HELLO IDs from the same boot. Each must match a complete
numbered recording with 12 shutdown visits, an EXIT summary for that
boot with count zero, no regulator arm decisions, no dispensing and no
sample rejections. The checker compares status transmissions and recorder
updates against the observed work. A v4 log, extra activity or mixed
boot invalidates the capture.

Both supervisors use the [same decoder](../tools/qualification/hil/exit_evidence.py)
as [HIL-9F replay](hil_9f_candidate.md). The attended path obtains the
image identity from the reviewed installation, the boot from SAFE and
the IDs from the service exchanges. Both repeat the checks on the raw
capture. A standalone offline assessment has no session authority.

Keep the [resource and timing limits](hil_8e7f_c01.md) unchanged.
Compare each generation with the v4 passive session
`34f3a1ee-c54e-445c-b31f-0b3cc9242a07`. Report the capture size, host
drain time, updates, arm decisions, fresh sample gaps, dispatch and ACK
delays, critical sections, stack scan, minimum free task stacks and heap.
The drain includes the fixed host wait. It cannot identify the exact
time of the last byte on the wire. A timing review blocks progression.

## Local verification

The fake LC-001 runs exercise the Windows supervisor, embedded Pi
worker, journal, bound child, watchdog checks and restoration. Coverage
includes wrong build, foreign boot, nonempty EXIT, unexpected regulator
arming, old recorder versions, missing reader, lost contact, expiry,
option refusal, changed USB identity and failed cleanup. Successful
restoration preserves any failed qualification. Uncertain ownership or
target identity leaves recovery required.

An independent check of the exact diagnostic bytes rejected ten
unapproved routes and release substitution. The supervised parser and
offline assessment agreed on all six synthetic C01 generations.
The archived v4 C01 still verifies as the historical C02 predecessor.
It cannot satisfy the new passive check.

The Debug gate passed 713 firmware tests. Production occupies 337,968
flash bytes and 102,392 linked RAM bytes. All 18 static stack estimates
had positive margins. An independent ELF export matched the tracked
Production binary. Only two timestamp bytes changed from HIL-9F. The
same three compiler warnings remain. Local verification files are in
`LabCraft-verification/HIL-9G-20261221-192652`.

## Decision and rollback

Follow the [C01 procedure](pi_development_workflow_plan.md#c01-on-lc-001).
Review the exact untagged binary-only commit and the closed previews.
A separately approved one-line bench child may set only `C01_PARENT`.
Publication and Pi preflight require owner approval. The attended run
requires a fresh operator grant after preflight. Keep both drives
inhibited through v1.3.1 restoration and independent final Status.

C01 can measure passive recorder overhead. It cannot validate the full
nine-row EXIT record under load or grant powered access. C02, C03, C04
and D12 remain tied to their v4 predecessors. Review actual v5 C01
evidence before preparing any powered route.

To withdraw locally, leave the bench unpublished and revert the HIL-9G
integration commit together with its Production binary. HIL-9F retains
the v5 reservation. No controller rollback is needed for this local work.
