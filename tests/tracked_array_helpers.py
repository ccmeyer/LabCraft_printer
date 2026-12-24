"""Shared calibrated plate and memory-only dispatch setup for tracked array tests."""
from unittest.mock import Mock

import Machine_FreeRTOS as mfr
from Controller import Controller
from test_controller_print_guards import _make_controller, _make_printer_head
from test_execution_pass_start_cache import _prepared_execution, _preflight_and_prepare
from test_execution_two_stock_workflow import _apply


def prepare_tracked_array(factory, **design_options):
    model, em, _, stock, head = _prepared_execution(factory, **design_options)
    if hasattr(model, "rack_model"):
        head = next(h for h in model.printer_head_manager.get_all_printer_heads()
                    if not h.is_calibration_chip() and h.get_stock_id() == stock.stock_id)
    em.ensure_execution_resume_checkpoint()
    _apply(em, stock, 10.0)
    plan = em.get_execution_plan_snapshot()
    stock = next(s for s in plan.stocks if s.stock_id == stock.stock_id)
    head.printer_head_id = stock.printer_head_id
    _preflight_and_prepare(em, head)
    return model, stock, head


def wire_tracked_array(model, board, stock, on_credit):
    """Use real wells and receipt writes. Leave start and wire capture to the caller."""
    for i, well in enumerate(model.well_plate.get_all_wells_with_reactions()):
        well.assign_coordinates(10 + i, 20, 30)
        record = well.record_stock_print

        def credit(sid, count, *, wid=well.well_id, original=record):
            on_credit((wid, sid, count))
            original(sid, count)

        well.record_stock_print = credit

    printer = _make_printer_head(stock_id=stock.stock_id)
    printer.printer_head_id = stock.printer_head_id
    ctrl = _make_controller(well_plate=model.well_plate, printer_head=printer, initial_state="running")
    ctrl.model.experiment_model = model.experiment_model
    ctrl.machine = board
    ctrl.print_droplets = Controller.print_droplets.__get__(ctrl)
    ctrl._record_refuel_ejection_event = Mock()
    ctrl._complete_array_finalize = Mock()
    ctrl.model.machine_model.get_current_position_dict = Mock(return_value={})
    ctrl._stream_capture_manager = Mock(return_value=None)
    ctrl._record_print_array_audit_event = Mock()
    ctrl._emit_machine_workflow_interrupted = Mock()
    ctrl._build_connection_loss_debug_bundle_context = Mock(return_value={})
    board.transport_faulted.connect(lambda report: ctrl.handle_transport_fault(report))
    board.model = ctrl.model
    board._transport_capabilities |= mfr.TRANSPORT_CAP_DISPENSE_RESULT
    board.status_updated.connect(lambda s: board.update_command_numbers(
        s["Current_command"], s["Last_completed"], s["Last_accepted"], s["Last_retired"]))
    return ctrl
