"""Strict offline replay of one fixed-height, four-well app trace. No hardware entry point."""

from collections import deque
from math import isfinite

from . import array_resources
from .batch import require
from .tracked import Dispatch


class PauseViolation(ValueError):
    """The app transmitted more work between Pause and Resume."""


def _traffic(events, recipe, *, report_split=False):
    """Replay the real bounded reads, including a suffix awaiting the next read."""
    import Machine_FreeRTOS as mcu

    decoder = mcu._SerialFrameBuffer()
    queue = deque()
    last_frame = credited = None
    received = delivered = unread = previous = last_rx = 0
    for event in events:
        at, kind, value = event.at, event.kind, event.value
        require(type(at) is int and at >= previous and at > 0, "Invalid event clock")
        previous = at
        if kind == "read":
            raw, remaining = value
            require(type(raw) is bytes and raw and type(remaining) is int and remaining >= 0
                    and len(raw) + remaining >= unread, "Lost burst suffix")
            unread = remaining
            batch = decoder.feed(raw, at)
            require(decoder.stats["last_rejection_ns"] is None, "UART framing loss")
            received += len(batch)
            queue.extend(batch)
        elif kind == "delivery":
            generation, number, rx = value
            delivered += 1
            require(queue and generation == recipe.generation and type(number) is int and number == delivered,
                    "Missing or stale callback")
            payload, arrival = queue.popleft()
            require(type(rx) is int and arrival <= rx <= at and rx >= last_rx, "Invalid receive timestamp")
            require(not last_rx or rx-last_rx < 2_500_000_000, "Serial silence")
            last_rx = rx
            last_frame = payload
            yield at, "frame", (payload, rx)
        elif kind == "write":
            frame, saved, generation, count, processed, buffered, backlog = value
            require((generation, count, processed, buffered, backlog) ==
                    (recipe.generation, received, delivered, len(decoder.data), unread), "Wrong reader snapshot")
            require(not queue and last_rx and at-last_rx < 2_500_000_000, "Transmission during backlog or silence")
            if unread or decoder.data:
                require(report_split and unread and decoder.data, "Transmission during backlog or silence")
                yield at, "split_write", (frame, saved, len(decoder.data) + unread)
            else:
                yield at, kind, (frame, saved)
        else:
            require(kind not in ("frame", "split_write"), "Unverified frame")
            if kind in ("saving", "credit", "saved", "handoff", "settled", "water", "shutdown", "confirmed"):
                # D04 can read another terminal status while the UI persists a
                # drained credit. Leave it queued for normal delivery and route
                # checks. It cannot authorize the credit or a subsequent write.
                repeated = False
                if report_split and kind == "saved" and queue and credited:
                    receipt = _terminal_receipt(credited, recipe.session)
                    repeated = receipt and all(_terminal_receipt(frame, recipe.session) == receipt
                                               for frame, _ in queue)
                require(not (unread or decoder.data) and (not queue or repeated),
                        f"Credit with unread evidence at {kind} (unread={unread}, "
                        f"partial={len(decoder.data)}, queued={len(queue)})")
                credited = last_frame if kind == "credit" else None
            yield at, kind, value
    require(not (queue or unread or decoder.data), "Undelivered array evidence")


def validate_layout(initial, targets, stock):
    """Share allocation and checkpoint checks without inventing a session or flattening Z."""
    plan, doc, wells = initial.decode()
    names = [name for name, _ in targets]
    coords = [xyz for _, xyz in targets]
    require(len(names) == len(set(names)) == len(set(coords)) == 4 and
            all(len(p) == 3 and all(type(v) is int for v in p) for p in coords),
            "Expected four distinct mapped targets")
    require(set(names) == {w.well_id for w in plan.wells} and
            all([(d.stock_id, d.target_dispenses) for d in w.dispenses if d.target_dispenses] ==
                [(stock, 10)] for w in plan.wells), "Wrong finalized allocations")
    require(not (doc.intents or doc.reviews or doc.last_dispense) and
            all(wells[n]["reagents"][stock]["added_droplets"] == 0 for n in names),
            "Expected a fresh four-well experiment")
    return plan


def _validate(recipe):
    validate_layout(recipe.initial, recipe.targets, recipe.stock)
    require(len({xyz[2] for _, xyz in recipe.targets}) == 1, "Expected four distinct mapped targets at one height")
    require(recipe.generation and all(type(n) is int and 0 < n < 2**32 for n in (recipe.session, recipe.hello)),
            "Missing array identity")


def _status(payload, session):
    import Machine_FreeRTOS as mcu

    status = mcu.parse_tlv_payload(payload)
    tags = mcu.parse_tlvs(payload)
    require(sum(2 + len(v) for v in tags.values()) == len(payload), "Malformed or duplicate status fields")
    motion = status.get("Regulator_motion") or {}
    require(motion.get("session") == session and motion.get("fault_id") == 0
            and status.get("Pause_watermark_reached") == 0 and status.get("Transport_paused") in (0, 1),
            "Fault or invalid transport status")
    first = "cmd_depth" in status
    require(first != ("X" in status) and (first or all(k in status for k in ("Y", "Z"))),
            "Missing position or queue chunk")
    fields = ("Current_command", "Last_completed", "Last_accepted", "Last_retired")
    counters = tuple(status.get(key) for key in fields)
    require(all(type(c) is int for c in counters), "Missing retirement counters")
    receipt = tags.get(mcu.TAG_DISPENSE_RESULT)
    require(receipt is None or status.get("Dispense_result"), "Malformed receipt")
    return status, int(not first), counters, receipt


def _terminal_receipt(payload, session):
    import Machine_FreeRTOS as mcu

    if payload and payload[0] == mcu.CMD_STATUS:
        row, _, counters, receipt = _status(payload[1:], session)
        result = row.get("Dispense_result")
        if (result and result["session"] == session and result["reason"] == "complete"
                and counters == (result["sequence"],) * 4 and row.get("cmd_depth", 0) == 0):
            return receipt
    return None


def printing(recipe, events, reopened):
    """Check dispatch, pause and disk continuity independently of the history worker."""
    _validate(recipe)
    return _printing(recipe, _traffic(events, recipe), reopened)


def _printing(recipe, traffic, reopened, *, commands=None):
    """Shared receipt, ACK, checkpoint and Pause checks for verified traffic."""
    import Machine_FreeRTOS as mcu

    writes = deque(commands or ())
    ack = deque()
    outcomes, deliveries, ack_times, arrivals = [], [], [], []
    chunks = [0, 0]
    prior = recipe.initial
    pending = save = credit = pause = resumed = confirmed = None
    frontier = last_chunk = None
    released = False
    last_receipt = None
    for at, kind, value in traffic:
        if kind == "write":
            frame, saved = value
            require(type(frame) is bytes and len(frame) >= 10, "Truncated command")
            code = frame[2]
            if code == mcu.CMD_MAP["PAUSE"]:
                require(pending and pending["index"] == 1 and not pause and not ack
                        and frame == mcu.build_frame(code, 0, p1=0, p2=0, p3=0), "Unexpected Pause")
                pause = at
                continue
            if code == mcu.CMD_MAP["RESUME"]:
                require(confirmed and not resumed and frame == mcu.build_frame(code, 0, p1=0, p2=0, p3=0),
                        "Resume without confirmed Pause")
                resumed = at
                continue
            if pause and not released:
                raise PauseViolation("Next array command transmitted during Pause")
            require(frontier is not None and not pending, "Premature dispatch")
            index = len(outcomes)
            if commands is not None:
                require(writes, "Extra route command")
            elif not writes:
                require(index < 4, "Extra dispatch")
                _, position = recipe.targets[index]
                writes.append(("ABSOLUTE_XY", position[0], position[1], 30000))
                if not index:
                    writes.append(("WAIT", 200, 0, 0))
                writes.append(("DISPENSE", 10, 20, recipe.session))
            op, a, b, c = writes.popleft()
            frontier += 1
            require(frame == mcu.build_frame(mcu.CMD_MAP[op], frontier, p1=a, p2=b, p3=c),
                    "Wrong command, order, sequence, endpoint or settings")
            ack.append((frontier, at))
            if op == "DISPENSE":
                require(index < 4, "Extra dispense")
                name, position = recipe.targets[index]
                plan, doc, wells = saved.decode()
                old_plan, old, baseline = prior.decode()
                require(plan == old_plan and doc.session_id == old.session_id and wells == baseline
                        and doc.last_dispense == old.last_dispense and not doc.reviews and len(doc.intents) == 1,
                        "Dispatch broke checkpoint continuity")
                intent, = doc.intents
                require(intent.dispense and intent.dispense.session == recipe.session
                        and (intent.well_id, intent.command_seq32, intent.commanded_droplets, intent.baseline_added) ==
                        (name, frontier, 10, 0), "Wrong active intent")
                pending = dict(index=index, name=name, position=position, tx=at, before=saved,
                               receipts=[], endpoint=False, retired=None)
            continue
        if kind == "frame":
            payload, rx = value
            deliveries.append(at-rx)
            if payload[0] == mcu.CMD_QUEUE_ACK:
                require(ack, "Unexpected ACK")
                seq, tx = ack.popleft()
                result = mcu.SerialReader._parse_ack(payload)
                require(result["seq32"] == seq and result["seq8"] == seq % 256
                        and result["ack_result"] == "accepted" and tx <= rx, "Wrong queue ACK")
                ack_times.append(rx-tx)
                continue
            require(payload[0] == mcu.CMD_STATUS, "Unexpected controller frame")
            status, chunk, counters, raw = _status(payload[1:], recipe.session)
            require(last_chunk != chunk, "Repeated status chunk")
            last_chunk = chunk
            chunks[chunk] += 1
            arrivals.append(rx)
            if frontier is None:
                frontier = counters[0]
                require(counters == (frontier,) * 4 and (status.get("cmd_depth") == 0 or commands is not None and chunk)
                        and raw is None,
                        "Missing idle entry")
            if status["Transport_paused"]:
                require(pause and not resumed and rx >= pause and counters[0] == counters[2] == frontier
                        and counters[1] == counters[3] and counters[1] in (frontier-1, frontier),
                        "Unexpected paused status")
                confirmed = confirmed or at
            else:
                require(not confirmed or resumed, "Pause released without Resume")
                if resumed and rx >= resumed:
                    released = True
            if raw and commands is not None and not pending and outcomes:
                # A depth-only terminal status can be credited before the matching
                # XYZ arrives. The D04 guard holds the next command for that proof.
                require(frontier == outcomes[-1]["sequence"] and counters == (frontier,) * 4
                        and raw == last_receipt and not ack and
                        (tuple(status[k] for k in "XYZ") == recipe.targets[len(outcomes)-1][1] if chunk
                         else status.get("cmd_depth") == 0), f"Changed {outcomes[-1]['well']} receipt")
                continue
            if raw:
                require(pending and not ack and counters == (frontier,) * 4 and pending["tx"] <= rx
                        and (chunk or status.get("cmd_depth") == 0),
                        "Unexpected receipt or missing retirement")
                pending["receipts"].append(raw)
                pending["retired"] = pending["retired"] or at
                if chunk:
                    require(tuple(status[k] for k in "XYZ") == pending["position"], "Wrong reported endpoint")
                    pending["endpoint"] = True
            continue
        if kind == "saving":
            require(pending and value == pending["name"] and pending["retired"] and not save,
                    "Save without retirement")
            save = at
        elif kind == "credit":
            require(save and not credit, "Missing save or duplicate credit")
            credit = value
        elif kind == "saved":
            require(save and credit and pending and (pending["endpoint"] or commands is not None),
                    "Missing credit, endpoint or save")
            after = value
            run = Dispatch(pending["before"], after, tuple(pending["receipts"]), (credit,), 0).replay()
            require(run.observed.added == 10 and run.observed.completion_credits == 1,
                    "Expected one durable ten-pair credit")
            outcomes.append(dict(well=pending["name"], sequence=frontier, tx=pending["tx"],
                                 retired=pending["retired"], saved=at, save_ns=at-save,
                                 receipt_count=len(pending["receipts"])))
            last_receipt = pending["receipts"][-1]
            pending, save, credit, prior = None, None, None, after
        else:
            require(kind in ("beat", "lookup", "result", "cancel", "error", "stale"), "Unknown event")
    require(not (writes or pending or ack or save) and len(outcomes) == 4 and all(chunks),
            "Unfinished array or missing status")
    require(pause and confirmed and resumed and released and pause <= confirmed <= resumed <= outcomes[2]["tx"],
            "Missing Pause/Resume")
    require(reopened.decode() == prior.decode(), "Reopened experiment differs from saved progress")
    for current, following in zip(outcomes, outcomes[1:]):
        current["next_ns"] = following["tx"] - current["saved"]
    return dict(wells=outcomes, sent=chunks, pause_ns=resumed-pause, confirmation_ns=confirmed-pause,
                between_wells=outcomes[1]["retired"] <= resumed,
                delivery_ns=deliveries, ack_ns=ack_times,
                status_ns=[b-a for a, b in zip(arrivals, arrivals[1:])])


def history(events, wells, *, active=()):
    """Keep missed overlap separate from a failed print. No synthetic Pi deadlines."""
    names = deque(("idle", "busy", "repeat", "cancel", "refresh"))
    jobs, pending = {}, None
    beats = [e.at for e in events if e.kind == "beat"]
    for e in events:
        if e.kind == "lookup":
            require(not pending and names and e.value == names.popleft(), "Wrong history job order")
            pending = e
        elif e.kind == "cancel":
            require(pending and pending.value == "cancel", "Wrong cancelled job")
            pending = None
        elif e.kind == "result":
            name, metrics, published = e.value
            require(pending and name == pending.value and name != "cancel" and published is (name == "refresh"),
                    "Stale or premature publication")
            require(all(metrics.get(k) == n for k, n in
                        (("summary_reads", 96), ("validations", 96), ("index_reads", 1), ("unusable", 0)))
                    and all(isfinite(metrics[k]) and metrics[k] >= 0 for k in ("validation_ms", "lookup_ms")),
                    "Incomplete history validation")
            start = pending.at
            done = metrics["worker_done_ns"]
            require(type(done) is int and start <= done <= e.at, "Wrong history worker clock")
            ticks = [start, *(t for t in beats if start < t < e.at), e.at]
            require(len(ticks) > 2, "Missing Qt heartbeat")
            if name == "idle":
                require(e.at < wells[0]["tx"], "Missing idle lookup")
            if name == "busy":
                # A job can finish before retirement. In that case require a
                # decoded, in-flight well status during the worker itself.
                overlaps = any(start <= w["tx"] <= w["retired"] <= e.at and w["tx"] < done for w in wells)
                observed = any(start <= w["tx"] <= rx <= at < min(w["retired"], done)
                               and seq == w["sequence"] for w in wells for seq, rx, at in active)
                require((overlaps or observed) and any(start < t.at < done and t.kind == "delivery" for t in events),
                        "Missing history overlap with active printing")
            jobs[name] = dict(**metrics, duration_ns=e.at-start, publication_ns=e.at-done, heartbeat_gap_ns=max(
                b-a for a, b in zip(ticks, ticks[1:])))
            pending = None
        elif e.kind in ("stale", "error"):
            raise ValueError("Stale or failed history job")
    require(not pending and not names, "Missing history observations")
    return jobs


def assess(recipe, events, reopened, *, pressure=None):
    """Both variants share the app replay. Neither result can qualify physical operation."""
    events = tuple(events)
    run = printing(recipe, events, reopened)
    jobs = history(events, run["wells"])
    resources = None
    if pressure is not None:
        require(len(pressure["runs"]) == 3 and pressure["runs"][1] == recipe.hello, "Wrong recorder HELLO")
        resources = array_resources.resources(**pressure, sent=run["sent"])
    return dict(printing=run, history=jobs, resources=resources, admitted=False, physical_qualification=False,
                open_checks=[] if run["between_wells"] else ["Pause at the completed well boundary"])
