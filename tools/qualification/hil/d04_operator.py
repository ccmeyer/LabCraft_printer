"""Local observation dialog for the Water procedure. Cannot authorize a hardware session."""

from math import ceil
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .batch import digest, require
from .d04_confirmations import CHECKS
from .d04_inspection import CONDITIONS
from .d04_fixture import DROP_NL, LOAD_UL, PHASE, SLOT_HEAD

STAGES = {"fixture": "Check the fixture", "open": "Check the first opening",
          "loaded": "Check the head before printing", "withdrawn": "Check the return before shutdown"}
OBSERVATIONS = {
    "water_loaded_in_slot_1": "Normal Water head seated in slot 1",
    "volume_checked": f"Water load confirmed at {LOAD_UL} µL",
    "empty_gripper": "Gripper empty and clear",
    "a1_orientation": "Empty shallow 384 plate seated with A1 at the calibrated corner",
    "travel_clear": "Home, pickup, plate approach and return paths clear",
    "first_open_observed": "I saw the gripper open fully before pickup",
    "head_held_and_clear": "Water head held securely and clear of slot 1",
    "plate_dock_confirmed": "Plate dock and travel to A1 checked",
    "head_back_in_slot_1": "Original Water head seated in slot 1",
    "gripper_empty_and_clear": "Gripper empty and fully withdrawn",
    "safe_to_vent": "Clear for shutdown, venting and reset",
    "stopped": "Printer stopped",
    "drives_inhibited": "Motor drives inhibited",
    "gripper_empty": "Gripper empty",
    "clear_of_rack": "Gripper clear of the rack",
    "pressure_ambient": "Both pressure readings at ambient",
    "reset_and_vent_safe": "Reset and venting safe",
}


class Panel:
    """One reviewer and one session. Default to the simulated panel."""

    def __init__(self, reviewer):
        require(isinstance(reviewer, str) and reviewer.strip() and reviewer.isprintable()
                and reviewer.strip().casefold() != "simulated", "Enter the attending reviewer's name")
        self.reviewer = reviewer.strip()
        self.session = None
        self.index = 0
        self.stopped = False
        self.inspected = False
        self.operator = "simulated"

    @classmethod
    def for_owner(cls, owner, request):
        from .d04_monitored import approved
        approved(owner, request)
        panel = cls(request["operator"])
        panel.operator, panel.session = panel.reviewer, owner.id
        return panel

    def inspect(self, prompt, monitor):
        """Separate post-stop observation. Cannot resume the four-step route."""
        require(self.stopped and not self.inspected and self.session == prompt["session"]
                and self.reviewer == prompt["reviewer"] and prompt["operator"] == self.operator
                and prompt["checks"] == list(CONDITIONS) and prompt["stop_record"] and prompt["worker"],
                "Unexpected D04 inspection")
        self.inspected = True
        return self._observe(prompt, monitor, "Stopped run    ·    Inspect before release recovery",
                             "Stop for Conary if uncertain. Recovery cannot resume printing or credit this run.")

    def review(self, prompt, monitor):
        require(not self.stopped, "Water review has stopped")
        self.stopped = True
        stage = prompt["stage"]
        fixture = prompt["fixture"]
        water = fixture["water"]
        require(prompt["operator"] == self.operator and prompt["reviewer"] == self.reviewer
                and self.session in (None, prompt["session"]) and self.index < len(STAGES)
                and stage == tuple(STAGES)[self.index] and prompt["checks"] == list(CHECKS[stage])
                and fixture["head"] == SLOT_HEAD and water["load_ul"] == LOAD_UL
                and water["drop_nl"] == DROP_NL and water["basis"] == PHASE,
                "Unexpected operator, stage or Water assignment")
        self.session = prompt["session"]
        response = self._observe(prompt, monitor, f"{self.index + 1} of 4    {STAGES[stage]}",
                                 f"{SLOT_HEAD}    ·    {LOAD_UL} µL initial    ·    {DROP_NL} nL nominal    ·    A1–D1")
        if response is not None:
            self.index += 1
            self.stopped = False
        return response

    def _observe(self, prompt, monitor, title, detail):
        challenge = digest(prompt)
        monitor()
        dialog = QDialog()
        dialog.setWindowTitle("LC-001   /   Water rehearsal" if self.operator == "simulated"
                              else "LC-001   /   Attended Water")
        dialog.setObjectName("waterReview")
        dialog.setMinimumWidth(520)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)

        def label(text):
            item = QLabel()
            item.setTextFormat(Qt.PlainText)
            item.setText(text)
            item.setWordWrap(True)
            layout.addWidget(item)
            return item

        mode = "SIMULATION ONLY" if self.operator == "simulated" else "ATTENDED WATER"
        label(f"{mode}    ·    LC-001    ·    {self.reviewer}    ·    {self.session[:8]}")
        label(title).setStyleSheet("font-weight: bold; font-size: 18px")
        setup = self.operator != "simulated" and prompt.get("stage") == "fixture"
        label(detail)
        if setup:
            label("Before flashing. After confirmation stay here for the first gripper opening.")
        boxes = {}
        for key in prompt["checks"]:
            box = boxes[key] = QCheckBox(OBSERVATIONS[key])
            box.setObjectName(key)
            box.setMinimumHeight(30)
            layout.addWidget(box)
        label("If anything is uncertain, stop for Conary. This screen cannot stop motion.")
        remaining = label("")
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        stop = QPushButton("Stop review")
        stop.setDefault(True)
        stop.clicked.connect(dialog.reject)
        proceed = QPushButton("Confirm observations")
        proceed.setAutoDefault(False)
        proceed.setEnabled(False)
        proceed.clicked.connect(dialog.accept)
        for button in (stop, proceed):
            button.setMinimumHeight(38)
            buttons.addWidget(button)
        for box in boxes.values():
            box.toggled.connect(lambda: proceed.setEnabled(all(b.isChecked() for b in boxes.values())))

        failure = []
        timer = QTimer(dialog)
        # Only the initial live dialog precedes installation and the worker deadline.
        until = monotonic() + (120 if setup else 29)

        def poll():
            try:
                monitor()
                seconds = ceil(until - monotonic())
                if setup and seconds <= 0:
                    dialog.reject()
                    return
                require(seconds > 0, "Review timed out")
                remaining.setText(f"{seconds} s left to respond")
            except BaseException as exc:
                failure.append(exc)
                dialog.reject()

        timer.timeout.connect(poll)
        timer.start(100)
        try:
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            timer.stop()
            dialog.deleteLater()
        if failure:
            raise failure[0]
        if not accepted:
            return None
        monitor()
        now = monotonic()
        if setup and now >= until:
            return None
        require(now < until and digest(prompt) == challenge
                and all(box.isChecked() for box in boxes.values()), "Incomplete or expired review")
        return dict(operator=self.operator, reviewer=self.reviewer, challenge=challenge,
                    checks={key: box.isChecked() for key, box in boxes.items()})
