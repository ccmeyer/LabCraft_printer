"""Input checks and feedback shared by the experiment editor and import wizard."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from PySide6.QtWidgets import QDoubleSpinBox


_VOLUME_INPUT_ERROR_STYLE = "border:1px solid #8a0303;"


def _format_volume_nl(value: float) -> str:
    return f"{float(value):.6g}"


def _user_facing_stock_solution_text(value: Any) -> str:
    """Translate optimizer terminology at the UI boundary."""

    text = str(value or "")
    replacements = (
        ("Stock plan impossible", "Stock solutions unavailable"),
        ("stock plans", "sets of stock solutions"),
        ("Stock plans", "Sets of stock solutions"),
        ("two-stock plan", "two stock solutions"),
        ("Two-stock plan", "Two stock solutions"),
        ("single-stock plan", "single stock solution"),
        ("Single-stock plan", "Single stock solution"),
        ("stock plan", "set of stock solutions"),
        ("Stock plan", "Set of stock solutions"),
    )
    for technical, familiar in replacements:
        text = text.replace(technical, familiar)
    return text


def _printed_final_volume_issue(
    printed_volume_nL: float,
    final_volume_nL: float,
) -> dict | None:
    try:
        printed = float(printed_volume_nL)
        final = float(final_volume_nL)
    except Exception:
        return None
    if printed <= final + 1e-9:
        return None
    return {
        "field": "printed_final_volume",
        "severity": "error",
        "code": "printed_exceeds_final_volume",
        "message": (
            f"Printed Volume ({_format_volume_nl(printed)} nL) cannot exceed "
            f"Final Reaction Volume ({_format_volume_nl(final)} nL). "
            "Lower Printed Volume or increase Final Reaction Volume."
        ),
        "printed_volume_nL": printed,
        "final_reaction_volume_nL": final,
    }


def _apply_volume_issue_style(
    printed_widget: QDoubleSpinBox | None,
    final_widget: QDoubleSpinBox | None,
    issues: Sequence[Mapping[str, Any]],
):
    issue_list = list(issues or [])
    tooltip = "\n".join(
        str(issue.get("message") or "").strip()
        for issue in issue_list
        if str(issue.get("message") or "").strip()
    )
    for widget in (printed_widget, final_widget):
        if widget is None:
            continue
        widget.setStyleSheet(_VOLUME_INPUT_ERROR_STYLE if issue_list else "")
        widget.setToolTip(tooltip if issue_list else "")


def _model_execution_is_read_only(model) -> bool:
    for getter_name in (
        "is_execution_design_locked",
        "is_read_only_legacy_execution",
    ):
        getter = getattr(model, getter_name, None)
        if callable(getter) and getter():
            return True
    return False
