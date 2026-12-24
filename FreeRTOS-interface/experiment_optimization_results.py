"""Display text, target feedback and stock values for the experiment editor."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping, Optional, Sequence


def key_label(key: tuple[str, Optional[str]]) -> str:
    factor_name, option_name = key
    return factor_name if option_name in (None, "") else f"{factor_name}/{option_name}"


def optimization_summary(res: Mapping, plans: Mapping, preview: Mapping) -> tuple[str, str, str]:
    """Return the message, severity and tip for a successful optimization."""
    two_stock = [
        key_label(key)
        for key, plan in plans.items()
        if plan.get("n_stocks", 1) == 2
    ]
    bounded_search = [
        key_label(key)
        for key in (res.get("two_stock_search_limited_keys") or [])
    ]
    collapsed = [
        key_label(key)
        for key in (res.get("collapsed_target_keys") or [])
    ]
    unreachable = []
    for key, rows in preview.items():
        if any(not bool(row.get("reachable")) for row in rows):
            unreachable.append(key_label(key))

    parts = ["Reactions and stock solutions updated."]
    if unreachable:
        parts.append(
            "Some targets remain unreachable under the selected stock settings: "
            + ", ".join(unreachable[:4])
            + ("..." if len(unreachable) > 4 else "")
            + "."
        )
    if two_stock:
        parts.append(
            "Two stock solutions are required for: "
            + ", ".join(two_stock[:4])
            + ("..." if len(two_stock) > 4 else "")
            + "."
        )
        parts.append(
            "Each stock leg requires its own identified printer head. A measured "
            "calibration can be applied before either leg or the fill stock dispenses."
        )
    if bounded_search:
        parts.append(
            "Two-stock search was capped for: "
            + ", ".join(bounded_search[:4])
            + ("..." if len(bounded_search) > 4 else "")
            + "."
        )
    if collapsed:
        parts.append(
            "Requested concentration levels are grouped for: "
            + ", ".join(collapsed[:4])
            + ("..." if len(collapsed) > 4 else "")
            + "."
        )
    allocation_messages, allocation_warning = _allocation_feedback(res)
    parts.extend(allocation_messages)
    severity = "warning" if (
        unreachable
        or two_stock
        or bounded_search
        or collapsed
        or allocation_warning
    ) else "success"
    tip = "Hover a Targets field to inspect the actual achieved concentrations." if preview else ""
    return " ".join(parts), severity, tip


def _allocation_feedback(res: Mapping) -> tuple[list[str], bool]:
    parts = []
    seed_loss = res.get("optimizer_seed_distinct_level_loss")
    selected_rank = res.get("optimizer_selected_rank") or {}
    selected_loss = selected_rank.get(
        "total_distinct_level_loss", res.get("distinct_level_loss")
    )
    improved_seed = bool(res.get("stock_allocation_improved_seed"))
    time_to_best_ms = res.get("stock_allocation_time_to_best_ms")
    time_budget_ms = float(res.get("stock_allocation_time_budget_ms", 75.0))
    search_limited = bool(res.get("stock_allocation_search_limited"))
    performance_target_exceeded = bool(
        res.get("stock_allocation_time_budget_exceeded")
    )
    if performance_target_exceeded:
        elapsed_ms = float(res.get("stock_allocation_elapsed_ms", 0.0))
        parts.append(
            "Resolution-first completed deterministically in "
            f"{elapsed_ms:.1f} ms, above its {time_budget_ms:.0f} ms "
            "performance target."
        )
    if search_limited:
        allocation_limit_reasons = set(
            res.get("stock_allocation_limit_reasons") or []
        )
        if allocation_limit_reasons == {"time_budget"}:
            if improved_seed:
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} before its {time_budget_ms:.0f} ms "
                    "limit; secondary optimality was not proven."
                )
            else:
                parts.append(
                    f"No better level resolution was found within "
                    f"{time_budget_ms:.0f} ms; the concentration-first plan was "
                    "retained."
                )
        elif allocation_limit_reasons == {"work_cap"}:
            if improved_seed:
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} before its deterministic work limit; "
                    "secondary optimality was not proven."
                )
            else:
                parts.append(
                    "Resolution-first reached its deterministic work limit without "
                    "finding better level resolution; the concentration-first plan "
                    "was retained."
                )
        elif allocation_limit_reasons == {"state_cap"}:
            if improved_seed:
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} before its allocation-state limit; "
                    "secondary optimality was not proven."
                )
            else:
                parts.append(
                    "Resolution-first reached its allocation-state limit without "
                    "finding better level resolution; the concentration-first plan "
                    "was retained."
                )
        elif allocation_limit_reasons == {"work_cap", "state_cap"}:
            if improved_seed:
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} before its deterministic work and "
                    "state limits; secondary optimality was not proven."
                )
            else:
                parts.append(
                    "Resolution-first reached its deterministic work and state "
                    "limits without finding better level resolution; the "
                    "concentration-first plan was retained."
                )
        elif allocation_limit_reasons == {"time_budget", "state_cap"}:
            if improved_seed:
                parts.append(
                    f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                    f"to {int(selected_loss)} before its time and state limits; "
                    "secondary optimality was not proven."
                )
            else:
                parts.append(
                    "Resolution-first reached its time and state limits without "
                    "finding better level resolution; the concentration-first plan "
                    "was retained."
                )
        else:
            parts.append(
                "Resolution-first stock allocation reached its bounded search limit."
            )
    elif improved_seed:
        if time_to_best_ms is not None and int(selected_loss) < int(seed_loss):
            parts.append(
                f"Resolution-first reduced grouped levels from {int(seed_loss)} "
                f"to {int(selected_loss)} in {float(time_to_best_ms):.1f} ms."
            )
        elif time_to_best_ms is not None:
            parts.append(
                "Resolution-first improved the stock allocation's secondary rank "
                f"in {float(time_to_best_ms):.1f} ms without changing the "
                f"{int(seed_loss)} grouped levels."
            )
    if res.get("optimizer_strategy_used") == "legacy_fallback":
        parts.append(
            "The feasible concentration-first stock allocation was retained after "
            "resolution-first validation failed."
        )
    warning = search_limited or performance_target_exceeded or res.get("optimizer_strategy_used") == "legacy_fallback"
    return parts, warning


def format_target(x) -> str:
    try:
        xv = float(x)
    except Exception:
        return str(x)
    if abs(xv) <= 1e-12:
        return "0"
    ax = abs(xv)
    if 1e-3 <= ax < 1000:
        return f"{xv:.3f}".rstrip("0").rstrip(".")
    return f"{xv:.6g}"


def format_signed_error(x) -> str:
    try:
        xv = float(x)
    except Exception:
        return str(x)
    sign = "+" if xv >= -1e-12 else "-"
    return f"{sign}{format_target(abs(xv))}"


def target_reason_text(reason: str) -> str:
    return {
        "rounds_to_zero_drops": "0 drops; positive targets may not round to zero",
        "outside_half_step": "outside half-step tolerance",
        "nonpositive_delta": "no positive per-drop increase",
    }.get(str(reason or ""), "")


def collapsed_target_groups(
    rows: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    requested_rows: dict[float, Mapping[str, Any]] = {}
    for row in rows or []:
        try:
            requested = float(f"{float(row.get('requested_final', 0.0)):.12g}")
        except Exception:
            continue
        requested_rows.setdefault(requested, row)

    achieved_groups: dict[float, list[tuple[float, Mapping[str, Any]]]] = {}
    for requested, row in requested_rows.items():
        try:
            achieved = float(f"{float(row.get('achieved_final', 0.0)):.12g}")
        except Exception:
            continue
        achieved_groups.setdefault(achieved, []).append((requested, row))

    collapsed = []
    for achieved, entries in sorted(achieved_groups.items()):
        if len(entries) <= 1:
            continue
        ordered = sorted(entries, key=lambda item: item[0])
        collapsed.append({
            "achieved_final": achieved,
            "requested_targets": [requested for requested, _row in ordered],
            "droplets": [row.get("droplets", 0) for _requested, row in ordered],
        })
    return collapsed


def target_tooltip(rows: Sequence[Mapping[str, Any]], *, collapsed_groups=None) -> str:
    if not rows:
        return ""

    first = rows[0]
    units = str(first.get("units", "") or "").strip()
    plan_mode = str(first.get("plan_mode", "auto") or "auto")
    stock_info = first.get("stock_concentration", "")
    if isinstance(stock_info, tuple):
        stock_bits = [
            f"{format_target(val)} {units}".strip()
            for val in stock_info
        ]
        stock_kind = "2 fixed stocks" if plan_mode == "fixed" else "2 stocks"
        header = f"Achievable with {stock_kind} {' + '.join(stock_bits)}:"
    else:
        stock_text = format_target(stock_info)
        stock_label = f"{stock_text} {units}".strip()
        header = "Achievable with stock:"
        if plan_mode == "fixed":
            header = "Achievable with fixed stock:"
        if stock_label:
            header = f"{header[:-1]} {stock_label}:"

    lines = [header]
    if collapsed_groups is None:
        collapsed_groups = collapsed_target_groups(rows)
    if collapsed_groups:
        lines.append("Collapsed requested levels:")
        for group in collapsed_groups:
            requested = ", ".join(
                format_target(value)
                for value in group["requested_targets"]
            )
            achieved = format_target(group["achieved_final"])
            achieved_label = f"{achieved} {units}".strip()
            lines.append(f"{requested} → {achieved_label}")
        lines.append("")
    for row in rows:
        requested = format_target(row.get("requested_final", 0.0))
        achieved = format_target(row.get("achieved_final", 0.0))
        drops_value = row.get("droplets", 0)
        if isinstance(drops_value, tuple):
            drops = " + ".join(str(int(v)) for v in drops_value)
            total = sum(int(v) for v in drops_value)
            drop_word = "drop" if total == 1 else "drops"
        else:
            total = int(drops_value or 0)
            drops = str(total)
            drop_word = "drop" if total == 1 else "drops"
        err = format_signed_error(row.get("signed_error", 0.0))
        line = f"{requested} -> {achieved} ({drops} {drop_word}, {err})"
        if not bool(row.get("reachable")):
            reason = target_reason_text(str(row.get("reason", "")))
            if reason:
                line = f"{line}; {reason}"
        lines.append(line)
    return "\n".join(lines)


def target_feedback(rows: Sequence[Mapping[str, Any]], colors: Mapping[str, str]) -> tuple[str, str]:
    """Unreachable targets take precedence over grouped levels."""
    if not rows:
        return "", ""
    groups = collapsed_target_groups(rows)
    style = ""
    if any(not row.get("reachable") for row in rows):
        style = "color: %s;" % colors.get("dark_red", "#8a0303")
    elif groups:
        style = "color: %s;" % colors.get("orange", "#f4743b")
    return style, target_tooltip(rows, collapsed_groups=groups)


STOCK_TABLE_HEADERS = (
    "Factor/Group", "Option", "Stock Conc", "Δ per drop",
    "Units", "Ejection Vol (nL)", "Max / Rxn (nL)", "Total Drops", "Total Vol (µL)"
)


def stock_row_values(row: Mapping[str, Any]) -> tuple[str, ...]:
    """Format one calculated stock in the same order as STOCK_TABLE_HEADERS."""
    maximum = row.get("max_per_rxn_nL", "")
    return (
        str(row.get("factor_name", "")),
        str(row.get("option_name", "")),
        format_stock_concentration(row.get("stock_concentration", "")),
        format_number(row.get("delta_per_drop", "")),
        str(row.get("units", "")),
        format_number(row.get("droplet_volume_nL", "")),
        format_number(maximum) if maximum != "" else "",
        str(row.get("total_droplets", "")),
        format_number(row.get("total_volume_uL", "")),
    )


def format_stock_concentration(x, sig_figs: int = 3) -> str:
    try:
        value = Decimal(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return str(x)

    if not value.is_finite():
        return str(x)
    if value == 0:
        return "0"

    exponent = value.adjusted() - (int(sig_figs) - 1)
    quantum = Decimal(f"1e{exponent}")
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "+0") else text


def format_number(x) -> str:
    try:
        xv = float(x)
        # show as int if very close
        if abs(xv - round(xv)) < 1e-9:
            return str(int(round(xv)))
        return f"{xv:.3f}".rstrip("0").rstrip(".")
    except Exception:
        return str(x)
