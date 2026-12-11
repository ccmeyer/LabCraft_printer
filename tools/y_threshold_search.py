"""Bounded socket 6 Y search. One decision per completed, witnessed pull."""

from dataclasses import dataclass

MAX_PULLS = 20
MAX_THRESHOLD = 48
REPEATS = 5
OBSERVATIONS = {
    "free": {"f": "free_move_completed", "e": "stopped_before_pad", "u": "uncertain"},
    "contact": {"c": "stopped_at_pad", "s": "skipped_at_pad", "e": "stopped_before_pad",
                "m": "did_not_reach_or_stall", "u": "uncertain"},
}


@dataclass(frozen=True)
class Trial:
    number: int
    threshold: int
    fixture: str

    def __post_init__(self):
        if (type(self.number) is not int or not 1 <= self.number <= MAX_PULLS
                or type(self.threshold) is not int or not 1 <= self.threshold <= MAX_THRESHOLD
                or self.fixture not in ("contact", "free")):
            raise ValueError("Invalid Y threshold trial")

    @property
    def observations(self):
        return OBSERVATIONS[self.fixture]

    @property
    def selector(self):
        return 0x9000 + (self.number - 1) * 64 + self.threshold

    def gate(self, phase):
        return f"ys-{self.number}-{self.fixture}-{self.threshold}-{phase}"


def parse_gate(stage):
    fields = stage.split("-")
    if len(fields) != 5 or fields[0] != "ys" or fields[-1] not in ("ready", "observe"):
        return None
    try:
        trial = Trial(int(fields[1]), int(fields[3]), fields[2])
    except ValueError:
        return None
    return trial if stage == trial.gate(fields[-1]) else None


def prompt(trial, phase):
    prefix = f"Pull {trial.number}/{MAX_PULLS}, SGTHRS {trial.threshold}, {trial.fixture}. "
    if phase == "observe":
        if trial.fixture == "free":
            return prefix + ("Switch motor power OFF, keep logic ON. Did Y complete the free-space move smoothly? "
                "F = yes, smooth full move in clear space. E = stopped short in clear space. "
                "U = skipped, touched something, did not start, or unsure; end the test.")
        return prefix + ("Switch motor power OFF, keep logic ON. What did you see at the padded stop? "
            "C = reached the pad and stopped cleanly, S = reached the pad and clicked/skipped, "
            "E = stopped early before reaching the pad, "
            "M = ran without reaching or stalling at the pad, U = unsure/stop.")
    setup = ("Position Y at the mark about 10 mm before the secured padded stop."
             if trial.fixture == "contact" else
             "Position Y for a free-space control with ample clearance beyond the full 30 mm move and coast, away from home.")
    return prefix + "Motor power OFF, reposition by hand. " + setup + (
        " Remove the gauge and clear hands/tools. When ready, switch motor power ON and enter Y "
        "for ONE outward move, up to 3,000 edges. N ends the search.")


def classify(trial, tripped, observed):
    if type(tripped) is not bool:
        raise ValueError("Missing verified DIAG result")
    if tripped and observed == "stopped_before_pad":
        return "early"
    if trial.fixture == "free":
        return "clear" if not tripped and observed == "free_move_completed" else "inconclusive"
    if tripped and observed == "stopped_at_pad":
        return "hit"
    if observed == "skipped_at_pad":
        return "late" if tripped else "miss"
    return "inconclusive"


class TrialSeries:
    def __init__(self, first):
        self.history = []
        self.next = first
        self.status = "running"

    def finish(self, status):
        self.status = status
        self.next = None

    def schedule(self, threshold, fixture):
        if len(self.history) >= MAX_PULLS:
            self.finish("pull_limit")
        else:
            self.next = Trial(len(self.history) + 1, threshold, fixture)

    def record(self, trial, tripped, observed):
        self.record_result(trial, classify(trial, tripped, observed), tripped, observation=observed)

    def record_result(self, trial, result, tripped, **evidence):
        if trial != self.next or self.next is None:
            raise ValueError("Unexpected or already consumed trial")
        self.history.append(dict(number=trial.number, threshold=trial.threshold, fixture=trial.fixture,
                                 diag=tripped, result=result, **evidence))
        if result == "inconclusive":
            self.finish(result)
            return
        self.advance(trial, result)


class Search(TrialSeries):
    def __init__(self):
        super().__init__(Trial(1, 24, "contact"))
        self.status = "searching"
        self.candidate = None
        self.low, self.high, self.early = 0, None, MAX_THRESHOLD + 1
        self.confirmation = []

    def advance(self, trial, result):
        if self.confirmation:
            _, _, expected = self.confirmation.pop(0)
            if result not in expected:
                self.finish("boundary_did_not_repeat")
                return
            if not self.confirmation:
                self.finish("qualified")
                return
        else:
            if result == "early" and self.high is not None:
                self.finish("inconsistent_boundary")
                return
            if result == "hit":
                self.high = trial.threshold
            elif result == "early":
                self.early = trial.threshold
            else:
                self.low = trial.threshold
            if self.high == self.low + 1:
                self.candidate = self.high
                if self.low:
                    self.confirmation.append((self.low, "contact", ("miss", "late")))
                self.confirmation.extend([(self.high, "free", ("clear",)),
                                          (self.high, "contact", ("hit",))] * REPEATS)
            else:
                ceiling = self.high or self.early
                if ceiling <= self.low + 1:
                    self.finish("no_separation")
                    return
                if self.high == 24 and self.low == 0 and len(self.history) == 1:
                    threshold = 16
                elif self.low == 24 and ceiling == MAX_THRESHOLD + 1 and len(self.history) == 1:
                    threshold = 32
                else:
                    threshold = (self.low + ceiling) // 2
                self.schedule(threshold, "contact")
                return
        threshold, fixture, _ = self.confirmation[0]
        self.schedule(threshold, fixture)


class FrameSearch(TrialSeries):
    """Screen each threshold/speed before contact; qualify the same setting at both speeds."""
    SLOW = 2000
    HOP = 7589
    FIRST_SETTING = 30

    def __init__(self):
        super().__init__(Trial(1, self.FIRST_SETTING, "free"))
        self.status = "searching"
        self.rate = self.SLOW
        self.hits = 0
        self.candidate = None
        self.rejected = {}

    def next_setting_after(self, setting, result):
        if setting == 30 and result in ("miss", "late"):
            return 40
        if setting == 40 and result == "early" and 30 in self.rejected:
            return 35
        return None

    def advance(self, trial, result):
        setting = trial.threshold
        if result in ("early", "late", "miss"):
            self.rejected[setting] = dict(rate=self.rate, result=result)
            setting = self.next_setting_after(setting, result)
            if setting is None:
                self.finish("no_qualified_setting")
                return
            self.rate, self.hits = self.SLOW, 0
            self.schedule(setting, "free")
        elif trial.fixture == "free" and result == "clear":
            self.schedule(setting, "contact")
        elif trial.fixture == "contact" and result == "hit":
            self.hits += 1
            if self.hits == REPEATS and self.rate == self.HOP:
                self.candidate = setting
                self.finish("qualified")
            elif self.hits == REPEATS:
                self.rate, self.hits = self.HOP, 0
                self.schedule(setting, "free")
            else:
                self.schedule(setting, "free" if self.hits == 2 else "contact")
        else:
            self.finish("inconclusive")


class XFrameSearch(FrameSearch):
    """Bracket false stops and slow or missing DIAG, then confirm the lowest viable setting."""
    FIRST_SETTING = 24
    # Fixture admission verifies these physical bounds independently of StallGuard.
    reference, last_contact, allowance = 928, 992, 320
    cutoff_by_rate = {FrameSearch.SLOW: 2000, FrameSearch.HOP: 2500}
    diagonal_edges = 6160
    release_edges = 3200

    def __init__(self):
        super().__init__()
        self.confirming = False
        self.screened = set()

    def counts_at(self, setting, rate, result):
        return sum(row["threshold"] == setting and row["rate"] == rate and row["result"] == result
                   for row in self.history)

    def request(self, setting, rate, fixture):
        self.rate = rate
        self.schedule(setting, fixture)

    def confirm(self, setting):
        self.confirming = True
        for rate in (self.SLOW, self.HOP):
            clear = self.counts_at(setting, rate, "clear")
            hits = self.counts_at(setting, rate, "hit")
            if clear >= 2 and hits >= REPEATS:
                continue
            last = self.history[-1]
            same_profile = (last["threshold"] == setting and last["rate"] == rate and
                            last["result"] in ("clear", "hit"))
            self.request(setting, rate, "free" if clear < 2 or not same_profile else "contact")
            return
        self.candidate = setting
        self.finish("qualified")

    def choose(self, tested):
        low = max((s for s, row in self.rejected.items() if row["result"] in ("miss", "late")), default=0)
        high = min((s for s, row in self.rejected.items() if row["result"] == "early"), default=MAX_THRESHOLD+1)
        viable = sorted(s for s in self.screened if low < s < high)
        best = viable[0] if viable else None
        ceiling = best or high
        if ceiling <= low + 1:
            proposed = None
        elif low and best is None and high == MAX_THRESHOLD + 1:
            # 25 is adjacent to the observed fast miss at 24. Beyond it, expand
            # in steps of four until a clear-space trip brackets the search.
            proposed = min(MAX_THRESHOLD, low + (1 if low == self.FIRST_SETTING else 4))
        elif low:
            proposed = (low + ceiling) // 2
        else:
            proposed = max(1, min(tested, ceiling) - 4)
        # Four pulls screen a lower setting at both speeds. Keep ten available
        # for a screened setting's remaining two controls and eight contacts.
        if best is not None and (proposed is None or proposed >= best or MAX_PULLS-len(self.history) < 14):
            self.confirm(best)
        elif proposed is None or proposed in self.rejected:
            self.finish("no_qualified_setting")
        else:
            self.confirming = False
            self.request(proposed, self.SLOW, "free")

    def advance(self, trial, result):
        setting = trial.threshold
        if result not in (("clear", "early") if trial.fixture == "free" else ("hit", "early", "miss", "late")):
            self.finish("inconclusive")
        elif result in ("early", "miss", "late"):
            self.rejected[setting] = dict(rate=self.rate, result=result)
            self.choose(setting)
        elif self.confirming:
            self.confirm(setting)
        elif trial.fixture == "free" and result == "clear":
            self.schedule(setting, "contact")
        elif trial.fixture == "contact" and result == "hit":
            if self.rate == self.SLOW:
                self.request(setting, self.HOP, "free")
            else:
                self.screened.add(setting)
                self.choose(setting)
        else:
            self.finish("inconclusive")


class RepeatComparison(TrialSeries):
    thresholds = (16, 18, 20, 22, 24)
    # Rotate the order between blocks so the same threshold is not always tested first or last.
    contact_blocks = ((24, 16, 22, 18, 20), (18, 22, 20, 16, 24), (20, 24, 18, 22, 16))

    def __init__(self):
        self.plan = [(threshold, "free") for threshold in self.thresholds]
        self.plan.extend((threshold, "contact") for block in self.contact_blocks for threshold in block)
        if len(self.plan) != MAX_PULLS:
            raise ValueError("Unexpected Y comparison length")
        super().__init__(Trial(1, *self.plan[0]))

    def advance(self, trial, result):
        if trial.number == len(self.plan):
            self.finish("comparison_complete")
        else:
            self.schedule(*self.plan[trial.number])

    def counts(self):
        counts = {str(threshold): {"free": {}, "contact": {}} for threshold in self.thresholds}
        for entry in self.history:
            group = counts[str(entry["threshold"])][entry["fixture"]]
            outcome = entry["result"]
            group[outcome] = group.get(outcome, 0) + 1
        return counts
