"""Read-only array status for the print button and the dispatch preflight.

The whole experiment can be terminal while a head is absent. Conversely,
finishing one stock need not finish the experiment. Keep those questions
independent and read the current model on every request.
"""


def terminal_guard(model):
    """Return whether the current execution plan permanently blocks printing."""
    result = {
        "blocked": False,
        "code": "ok",
        "plan_state": None,
        "message": "",
    }
    try:
        experiment_model = getattr(model, "experiment_model", None)
        plan_getter = getattr(experiment_model, "get_execution_plan_snapshot", None)
        plan = plan_getter() if callable(plan_getter) else None
        state = getattr(plan, "state", None)
        plan_state = str(getattr(state, "value", state) or "").strip().casefold()
    except Exception:
        return result

    result["plan_state"] = plan_state or None
    if plan_state == "completed":
        result.update(
            {
                "blocked": True,
                "code": "terminal_completed",
                "message": (
                    "This experiment is complete and cannot be resumed. "
                    "Create or load a new experiment before printing again."
                ),
            }
        )
    elif plan_state == "aborted":
        result.update(
            {
                "blocked": True,
                "code": "terminal_aborted",
                "message": (
                    "This experiment was aborted and cannot be resumed. "
                    "Create or load a new experiment before printing again."
                ),
            }
        )
    return result


def loaded_array_progress(model, *, serpentine):
    """Return print progress for the reagent in the loaded printer head."""
    result = {
        "state": "no_head",
        "stock_id": None,
        "target_well_count": 0,
        "completed_well_count": 0,
        "target_droplets": 0,
        "remaining_droplets": 0,
        "error": None,
    }

    try:
        rack_model = getattr(model, "rack_model", None)
        getter = getattr(rack_model, "get_gripper_printer_head", None)
        printer_head = getter() if callable(getter) else getattr(
            rack_model, "gripper_printer_head", None
        )
        if printer_head is None:
            return result

        stock_getter = getattr(printer_head, "get_stock_id", None)
        stock_id = stock_getter() if callable(stock_getter) else None
        result["stock_id"] = None if stock_id is None else str(stock_id)
        if not stock_id:
            result["state"] = "unavailable"
            result["error"] = "The loaded printer head has no stock ID."
            return result

        well_plate = getattr(model, "well_plate", None)
        wells_getter = getattr(
            well_plate, "get_all_wells_with_reactions", None
        )
        if not callable(wells_getter):
            raise RuntimeError("well-plate reaction lookup is unavailable")
        wells = list(wells_getter(fill_by="rows", serpentine=bool(serpentine)) or [])

        for well in wells:
            target_getter = getattr(well, "get_target_droplets", None)
            remaining_getter = getattr(well, "get_remaining_droplets", None)
            if not callable(target_getter) or not callable(remaining_getter):
                raise RuntimeError("well droplet progress is unavailable")
            target = max(0, int(target_getter(stock_id) or 0))
            if target <= 0:
                continue
            remaining = max(0, int(remaining_getter(stock_id) or 0))
            remaining = min(target, remaining)
            result["target_well_count"] += 1
            result["target_droplets"] += target
            result["remaining_droplets"] += remaining
            if remaining == 0:
                result["completed_well_count"] += 1

        if result["target_well_count"] == 0:
            result["state"] = "no_array"
        elif result["remaining_droplets"] == 0:
            result["state"] = "complete"
        elif result["remaining_droplets"] < result["target_droplets"]:
            result["state"] = "in_progress"
        else:
            result["state"] = "not_started"
        return result
    except Exception as exc:
        result["state"] = "unavailable"
        result["error"] = str(exc) or exc.__class__.__name__
        return result
