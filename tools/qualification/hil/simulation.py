"""Qt simulation in a source checkout. The sole peer is an in-memory board."""

import hashlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from ..app_mcu_report import evidence_bytes
from .. import app_pressure_report as reference


def simulate(case, folder):
    plan = case.plan()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    interface = str(Path(__file__).resolve().parents[3] / "FreeRTOS-interface")
    if interface not in sys.path:
        sys.path.insert(0, interface)
    from PySide6.QtWidgets import QApplication
    from Controller import Controller
    from Model import Model
    from tests.fakes.pressure_board import PressureBoard
    from tests.fakes.pressure_log import perf_data
    from .. import app_mcu_suite as suite, app_pressure as pressure

    app = QApplication.instance() or QApplication([])
    board = PressureBoard()
    trace = suite.Trace()
    model = Model(profile=suite.UART_PROFILE, config_root=folder / "config",
                  experiments_root=folder / "experiments", calibration_memory_root=folder / "memory")
    peer = dict(serial_factory=lambda *a, **kw: board, black_box_log_dir=folder)
    permit = SimpleNamespace(check=lambda: None, write=lambda send: send())
    steps = tuple(stage.expected for stage in plan.stages)
    if plan.action:
        machine = pressure.PressureMachine(model, trace, permit.write, action=plan.action, **peer)
    else:
        machine = pressure._StageMachine(model, trace, permit.write, **peer)
        machine.plan = iter(steps)
    controller = Controller(machine, model, profile=suite.UART_PROFILE)
    by_name = {stage.expected.name: stage for stage in plan.stages}

    def dispatch(controller, name):
        stage = by_name[name]
        if not plan.action and stage.operation == "set_pressure":
            psi = {reference.PRINT: 1.0, reference.PRESET: 0.75}[stage.expected.targets[0]]
            return controller.set_absolute_print_pressure(psi)
        return pressure.issue(controller, name)

    try:
        pressure._run_steps(machine, controller, trace, permit, plan.action, steps, dispatch)
        app.processEvents()
        if trace.error or board.is_open:
            raise ValueError(trace.error or "Simulated serial peer was not closed")
    except Exception:
        with (folder / "incomplete.json").open("xb") as stream:
            stream.write(evidence_bytes(dict(source="synthetic", case=case.name, events=trace.events)))
        raise

    # No instrument is attached. Generate a separately identified parser fixture.
    ids = [11, trace.events[0]["seq"], 12]
    pairs = reference.PAIRS if plan.action == reference.SUSTAINED else 0
    log = perf_data(ids, pairs).encode("ascii")
    with (folder / "pressure-performance.log").open("xb") as stream:
        stream.write(log)
    with (folder / "simulation.json").open("xb") as stream:
        stream.write(evidence_bytes(dict(source="synthetic", case=case.name, revision=case.revision,
                                         plan_sha256=hashlib.sha256(evidence_bytes(plan.preview())).hexdigest(),
                                         events=trace.events, ids=ids, log_sha256=hashlib.sha256(log).hexdigest())))
