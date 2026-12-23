"""Replay a complete simulated Water run, including both rack transactions."""

from dataclasses import replace

from . import array_replay as replay, array_resources
from .batch import require
from .d04 import Guard, PLATE, WELLS, water_status


def check_completion(last, parked):
    active, before, progress = last.decode()
    complete, after, final = parked.decode()
    require(complete.state.value == "completed" and complete == replace(
        active, plan_revision=active.plan_revision + 1, state=complete.state,
        updated_at_utc=complete.updated_at_utc),
        "Changed or unfinished plan at park")
    require(progress == final and before.session_id == after.session_id and after.state == "clean"
            and not (after.intents or after.reviews or after.last_dispense), "Changed progress at park")


def _checked(route, traffic, reopened, active):
    """Match handoffs to both independent status chunks and actual disk state."""
    import Machine_FreeRTOS as mcu

    endpoints = tuple(route.endpoints())
    guard = parked = last = None
    names = iter(("ready", "loaded", "parked", "returned"))
    fresh = {}
    outstanding = 0
    returned = False
    credits = 0
    split = depth = None
    for at, kind, value in traffic:
        if kind == "split_write":
            # The queue can refill during a partial XYZ frame. Only accept
            # already planned motion, grip or profile work. Verify the suffix
            # on its actual delivery, never infer it from the command.
            frame, saved, size = value
            require(depth is not None and split is None and outstanding and len(frame) >= 10
                    and frame[2] in {mcu.CMD_MAP[op] for op in (
                        "ABSOLUTE_XY", "ABSOLUTE_Z", "OPEN_GRIPPER", "CLOSE_GRIPPER",
                        "ENABLE_PRINT_PROFILE", "DISABLE_PRINT_PROFILE", "WAIT")},
                    "Unexpected transmission during split status")
            split = depth, size
            kind, value = "write", (frame, saved)
        elif split:
            require(kind not in ("write", "saving", "credit", "saved", "handoff"), "Pending status suffix")
        if kind == "write":
            require(guard is not None and not returned, "Write outside route")
            frame, saved = value
            guard.check(frame)
            if frame[2] == mcu.CMD_MAP["RESUME"]:
                guard.resume(at, saved, credits)
                if credits == 2:
                    require(last == saved, "Changed B1 checkpoint before Resume")
            elif frame[2] != mcu.CMD_MAP["PAUSE"]:
                outstanding += 1
                if guard.index == guard.pause_at:
                    guard.pending_b1 = saved
            if parked:
                require(saved == parked, "Progress changed during return")
            fresh.clear()
        elif kind == "frame":
            payload, rx = value
            if payload[0] == mcu.CMD_QUEUE_ACK:
                require(split is None, "ACK displaced status suffix")
                depth = None
                outstanding -= 1
                fresh.clear()
            elif payload[0] == mcu.CMD_STATUS:
                row, chunk, counters, receipt = replay._status(payload[1:], route.recipe.session)
                if split:
                    require(chunk and split == (counters, len(payload) + 4) and not receipt
                            and not row["Transport_paused"], "Invalid position suffix")
                    split = None
                depth = counters if not (chunk or receipt or row["Transport_paused"]) else None
                if guard is None:
                    guard = Guard(route, counters[0])
                guard.observe(row, rx)
                if not chunk:
                    water_status(row)
                terminal = guard.first + guard.index
                require(all(guard.first <= n <= terminal for n in counters), "Counter outside observed route")
                if (guard.index and route.commands[guard.index - 1][0] == "DISPENSE"
                        and not outstanding and not receipt and not row["Transport_paused"]
                        and counters == (terminal, terminal-1, terminal, terminal-1)):
                    active.append((terminal, rx, at))
                if chunk and len(set(counters)) == 1:
                    require(tuple(row[k] for k in "XYZ") == endpoints[counters[0] - guard.first],
                            "Wrong retired position")
                if (not outstanding and not receipt and counters == (terminal,) * 4
                        and not row["Transport_paused"] and (chunk or row["cmd_depth"] == 0)):
                    fresh[chunk] = row
                else:
                    fresh.clear()
        elif kind == "saved":
            credits += 1
            last = value
        elif kind == "handoff":
            name, position, saved = value
            require(name == next(names, None) and len(fresh) == 2
                    and tuple(fresh[1][k] for k in "XYZ") == position, "Missing or stale handoff evidence")
            guard.boundary(name, position)
            if name in ("ready", "loaded"):
                require(saved == route.recipe.initial, "Experiment changed before printing")
            elif name == "parked":
                require(credits == 4, "Missing credits before park")
                check_completion(last, saved)
                parked = saved
            else:
                require(saved == parked and saved.decode() == reopened.decode(),
                        "Reopened experiment differs from park")
                returned = True
            fresh.clear()
            continue
        yield at, kind, value
    require(returned and split is None, "Missing final withdrawal")


def assess(route, events, reopened, *, pressure=None):
    """The route must come from an independent pre-pickup projection."""
    events = tuple(events)
    traffic = replay._traffic(events, route.recipe, report_split=True)
    return _assess(route, events, reopened, traffic, pressure)


def _assess(route, events, reopened, traffic, pressure=None):
    """Shared checks after framing a standalone route or an entire session."""
    recipe = route.recipe
    plan = replay.validate_layout(recipe.initial, recipe.targets, recipe.stock)
    require(plan.plate.name == route.plate.plate == PLATE and recipe.targets == route.plate.mapped
            and tuple(n for n, _ in recipe.targets) == WELLS and recipe.stock == route.plate.stock
            and (plan.plan_id, plan.plan_revision) == (route.plate.plan_id, route.plate.revision)
            and recipe.generation and all(type(n) is int and 0 < n < 2**32 for n in (recipe.session, recipe.hello)),
            "Wrong D04 fixture or identity")
    saved = [e.value for e in events if e.kind == "saved"]
    require(len(saved) == 4, "Expected four saves")
    # The ordinary plate-only replay ends immediately after D1 credit.
    # The full replay additionally checks the clean completed plan at park,
    # its survival through return and the independently reopened experiment.
    active = []
    run = replay._printing(recipe, _checked(route, traffic, reopened, active), saved[-1], commands=route.commands)
    jobs = replay.history(events, run["wells"], active=active)
    times = {e.value[0]: e.at for e in events if e.kind == "handoff"}
    run.update(pickup_ns=times["loaded"] - times["ready"], array_ns=times["parked"] - times["loaded"],
               return_ns=times["returned"] - times["parked"], total_ns=times["returned"] - times["ready"],
               split_writes=sum(1 for e in events if e.kind == "write" and e.value[-1]))
    resources = coverage = None
    if pressure is not None:
        require(len(pressure["runs"]) == 3 and pressure["runs"][1] == recipe.hello, "Wrong recorder HELLO")
        resources = array_resources.resources(**pressure, sent=run["sent"])
        coverage = array_resources.coverage(resources, pressure["boot"])
    return dict(printing=run, history=jobs, resources=resources, coverage=coverage,
                admitted=False, physical_qualification=False)
