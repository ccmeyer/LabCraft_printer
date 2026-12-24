"""Read-only checks and operator choices for the loaded print head.

The UI may prompt for a specific failure. Dispatch must check the current
head and settings again before accepting that choice.
"""


IMAGING_CALIBRATION_OVERRIDE_CODES = frozenset({"missing_record", "stale_design_volume"})
SETTINGS_MISMATCH_OVERRIDE_CODES = frozenset({"pulse_width_mismatch", "pressure_mismatch"})
PROMPTABLE_MANUAL_REFUEL_CHECK_CODES = frozenset({
    "missing_refuel_check",
    "required_refuel_check",
    "deferred_refuel_check",
    "failed_refuel_check",
    "unclear_refuel_check",
    "bypassed_refuel_check",
    "stale_refuel_check",
    "settings_unavailable",
    "print_pulse_width_mismatch",
    "refuel_pulse_width_mismatch",
    "print_pressure_mismatch",
    "refuel_pressure_mismatch",
})


def imaging_override_allowed(code, *, imaging_calibration_override, settings_mismatch_override):
    """An operator choice for one kind of failure cannot grant the other."""
    calibration_ok = bool(imaging_calibration_override) and code in IMAGING_CALIBRATION_OVERRIDE_CODES
    settings_ok = bool(settings_mismatch_override) and code in SETTINGS_MISMATCH_OVERRIDE_CODES
    return calibration_ok or settings_ok


def check_imaging_calibration(model):
    return _check_loaded_head(
        model,
        "validate_applied_imaging_calibration_for_print",
        unavailable="Experiment model cannot confirm the applied imaging calibration.",
        invalid="Experiment model returned an invalid imaging calibration result.",
    )


def check_manual_refuel_readiness(model):
    return _check_loaded_head(
        model,
        "validate_manual_refuel_check_for_print",
        unavailable="Experiment model cannot confirm the manual refuel check.",
        invalid="Experiment model returned an invalid manual refuel check result.",
    )


def _check_loaded_head(model, validator_name, *, unavailable, invalid):
    try:
        printer_head = model.rack_model.get_gripper_printer_head()
    except Exception:
        printer_head = None
    if printer_head is None:
        return {
            "ok": False,
            "code": "context_unavailable",
            "message": "No printer head is loaded.",
            "record": None,
        }

    validator = getattr(getattr(model, "experiment_model", None), validator_name, None)
    if not callable(validator):
        return {"ok": False, "code": "validation_unavailable", "message": unavailable, "record": None}

    validation = validator(printer_head=printer_head, machine_model=model.machine_model)
    if not isinstance(validation, dict):
        return {"ok": False, "code": "validation_unavailable", "message": invalid, "record": None}
    validation.setdefault("code", "ok" if validation.get("ok") else "validation_failed")
    validation.setdefault("message", "")
    validation.setdefault("record", None)
    return validation
