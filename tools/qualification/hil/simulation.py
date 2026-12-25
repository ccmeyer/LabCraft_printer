"""Qt simulation in a source checkout. The sole peer is an in-memory board."""

import hashlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace

from ..app_mcu_report import evidence_bytes
from .. import app_pressure_report as reference


def _environment(folder):
    """Create the same offscreen app and isolated model for every offline peer."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    interface = str(Path(__file__).resolve().parents[3] / "FreeRTOS-interface")
    if interface not in sys.path:
        sys.path.insert(0, interface)
    from PySide6.QtWidgets import QApplication
    from Model import Model
    from .. import app_mcu_suite as suite

    app = QApplication.instance() or QApplication([])
    model = Model(profile=suite.UART_PROFILE, config_root=folder / "config",
                  experiments_root=folder / "experiments", calibration_memory_root=folder / "memory")

    return app, model


def simulate_dry(profile, folder):
    from . import dry
    recipe = dry.plan(profile)
    app, model = _environment(folder)
    from tests.fakes.dry_regulators import run
    capture = run(app, model, recipe, folder)
    with (folder / "dry.json").open("xb") as stream:
        stream.write(evidence_bytes(dict(**dry.identity(profile), **capture)))


def run_peer(plan, folder, *, permit=None, stream=None):
    """Run one fresh in-memory peer. A session supplies its own write fence."""
    app, model = _environment(folder)
    from Controller import Controller
    from tests.fakes.pressure_board import PressureBoard
    from .. import app_mcu_suite as suite, app_pressure as pressure

    board = PressureBoard()
    trace = suite.Trace(stream)

    def open_peer(*args, **kwargs):
        permit.check()
        return board

    peer = dict(serial_factory=open_peer, black_box_log_dir=folder)
    standalone = permit is None
    if standalone:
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
        if standalone:
            pressure._run_steps(machine, controller, trace, permit, plan.action, steps, dispatch)
        else:
            pressure.run_pressure(machine, controller, trace, permit)
        app.processEvents()
        if trace.error or board.is_open:
            raise ValueError(trace.error or "Simulated serial peer was not closed")
    except Exception as exc:
        error = str(exc) or type(exc).__name__
        failure = dict(primary_failure=getattr(trace, "stage_failure", error))
        if getattr(trace, "cleanup_failure", None):
            failure["cleanup_failure"] = trace.cleanup_failure
        with (folder / "incomplete.json").open("xb") as stream:
            stream.write(evidence_bytes(dict(
                source="synthetic", case=plan.name, events=trace.events,
                plan_sha256=hashlib.sha256(evidence_bytes(plan.preview())).hexdigest(),
                operation=getattr(machine, "armed_name", "initial"), **failure)))
        raise

    return trace.events


def simulate(case, folder, *, peaks=False, pressure_v4=False):
    from tests.fakes.pressure_log import perf_data

    plan = case.plan()
    if peaks and plan.action != reference.SUSTAINED:
        raise ValueError("The peak fixture requires the sustained case")
    if pressure_v4:
        from ... import hil_pilot_contract as contract
        from .attended import select
        if peaks or select(plan.action).plan != plan:
            raise ValueError("Pressure v4 requires a single reviewed app recipe")
    events = run_peer(plan, folder)

    # No instrument is attached. Generate a separately identified parser fixture.
    ids = [11, events[0]["seq"], 12]
    pairs = reference.PAIRS if plan.action == reference.SUSTAINED else 0
    metadata = {}
    if pressure_v4:
        from tests.fakes.pressure_log import app_fixture
        from tests.fakes.pressure_shutdown import app_windows
        raw, pulses = app_fixture(ids, events, startup=not pairs)
        log = app_windows(raw.encode("ascii"))
        metadata.update(recorder_version=4, image=contract.SHUTDOWN_REVIEW_BUILD[0],
                        build_stamp=contract.SHUTDOWN_REVIEW_BUILD[1])
    elif peaks:
        from tests.fakes.pressure_log import peak_fixture
        raw, pulses = peak_fixture(ids)
        log = raw.encode("ascii")
        metadata.update(recorder_version=2)
    else:
        log = perf_data(ids, pairs).encode("ascii")
    if pairs and (peaks or pressure_v4):
        reference_bytes = evidence_bytes(pulses)
        with (folder / "pulses.json").open("xb") as stream:
            stream.write(reference_bytes)
        metadata.update(pulses_sha256=hashlib.sha256(reference_bytes).hexdigest())
    with (folder / "pressure-performance.log").open("xb") as stream:
        stream.write(log)
    with (folder / "simulation.json").open("xb") as stream:
        stream.write(evidence_bytes(dict(source="synthetic", case=case.name, revision=case.revision,
                                         plan_sha256=hashlib.sha256(evidence_bytes(plan.preview())).hexdigest(),
                                         events=events, ids=ids, **metadata,
                                         log_sha256=hashlib.sha256(log).hexdigest())))
