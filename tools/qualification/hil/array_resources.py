"""Offline D04 memory and timing observations for the four-well workload only."""

from tools import pressure_performance_log as perf
from . import exit_evidence as v5, peaks, replay
from .batch import require


def coverage(resources, boot):
    """Inventory observations, without guessing which code paths ran.

    Each row is one task name on a boot, with a sample per generation.
    The recorder does not identify separate incarnations of a task.
    """
    sessions = resources["record"]["sessions"]
    rows = {}
    for name, allocated in peaks.STACK_WORDS.items():
        samples = [row["stack_words"].get(name) for row in sessions]
        minimum = min(v for v in samples if v is not None)
        rows[name] = dict(allocated_words=allocated, free_words=samples,
                          peak_used_words=allocated - minimum,
                          minimum_free_percent=100 * minimum / allocated,
                          coverage="presence only")
    rows["FlashMon"] = dict(coverage="unseen")
    return dict(image=v5.BUILD[0], boot=boot, runs=[s["run_id"] for s in sessions],
                free_heap_bytes=[s["heap_bytes"] for s in sessions],
                minimum_heap_bytes=[s["minimum_heap_bytes"] for s in sessions],
                scan_us=[s["scan_us"] for s in sessions], tasks=rows,
                open_paths=["task lifetime and active path attribution", "XYZ and regulator homes",
                            "timer and gripper", "startup faults and concurrent recovery", "imaging"],
                qualified=False)


def resources(data, *, image, boot, runs, sent):
    """Use independent SAFE and app identifiers. No run or admission path.

    Four independent receipts must be checked by the array observer. This
    result on its own can establish neither a completion nor a well count.
    """
    v5.check_image(image)
    require(type(data) is bytes and v5._positive(boot) and isinstance(runs, (list, tuple))
            and len(runs) == 3 and all(map(v5._positive, runs)), "Missing array boot or run identities")
    require(len(sent) == 2 and all(map(v5._positive, sent)), "Missing observed status chunks")

    def no_exit(take, identity, generation, shutdown, fresh):
        take(f"exit {identity} boot={boot} count=0")

    record = perf._decode(data, tuple(runs), recorder_version=5, recorder_build=v5.BUILD, exit_reader=no_exit,
                          app_pairs=40, four_wells=True, open_air=False, export_points=False)
    sessions = record["sessions"]
    app = sessions[1]
    require(app["sent"] == list(sent), "Array status delivery differs from recorder")
    require(all(app["intervals"][k]["n"] >= 4 for k in ("dispatch", "ackwait")),
            "Missing dispatch or ACK measurements")
    require(app["elapsed_ms"] * 1000 >= 76 * app["intervals"]["phase"]["mean_us"],
            "Command spacing exceeds session duration")
    review = peaks.screen_campaign(sessions, app=True)["review"]
    maxima, alerts = replay.screen_timing(app, {}, synthetic=True)
    review.extend(alerts)
    inventory = {}
    for row in sessions:
        for task, free in row["stack_words"].items():
            words = peaks.STACK_WORDS[task]
            require(4 * free >= words, f"Below quarter-free stack for {task}")
            sample = inventory.setdefault(task, dict(allocated=words, minimum=free, generations=[]))
            sample["minimum"] = min(sample["minimum"], free)
            sample["generations"].append(row["generation"])
    return dict(record=record, observed=inventory, review=review, maxima_us=maxima,
                physical_qualification=False, active_paths_verified=False)
