"""Read the existing array controls on the Qt thread without pumping events.

No QtTest, simulation runtime or hardware dependencies. The values are the
app's current view, including the last received counters, never a motion
permit or proof that a dispense reached its well.
"""


def _button(button):
    return {"text": str(button.text()), "enabled": bool(button.isEnabled()), "visible": bool(button.isVisible())}


def read_control(components):
    controller = components.controller
    progress = getattr(controller, "get_loaded_array_control_state", None)
    return {
        **_button(components.view.well_plate_widget.start_print_array_button),
        "array_state": str(controller.get_array_run_state()),
        "loaded_array": dict(progress() or {}) if callable(progress) else {},
    }


def snapshot(components):
    """Read an ApplicationComponents or workflow context in one event turn."""
    model = components.model.machine_model
    plan = components.model.experiment_model.get_execution_plan_snapshot()
    rack = components.view.rack_box
    connected = model.is_connected()
    pause = components.controller.get_array_pause_action_state()
    return {
        **read_control(components),
        # The loaded-head counters are zero even for a prepared plate until pickup.
        # Read the existing widgets only. A status poll must never initiate rack recovery.
        "plan_well_count": len(plan.wells) if plan is not None else None,
        "rack_controls": [_button(widgets[2]) for widgets in rack.slot_widgets],
        "review_rack_visible": bool(rack.review_rack_button.isVisible()),
        "gripper_has_head": components.model.rack_model.get_gripper_printer_head() is not None,
        "pause_button": _button(components.view.connection_widget.pause_machine_button),
        "connected": connected,
        "motors_enabled": model.motors_are_enabled() if connected else None,
        "homed": model.motors_are_homed() if connected else None,
        "paused": model.paused,
        # The app may issue Resume before the board confirms and releases dispatch.
        "operator_pause_held": getattr(components.machine, "operator_pause_held", None),
        "transport_paused": model.transport_paused if connected else None,
        "last_completed_command_num": model.last_completed_command_num if connected else None,
        "last_retired_command_num": model.last_retired_command_num if connected else None,
        "command_depth": model.command_depth if connected else None,
        "soft_stop_phase": pause["soft_stop_phase"],
        "watermark_uncertain": pause["watermark_uncertain"],
    }
