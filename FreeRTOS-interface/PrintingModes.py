"""Printing modes, default ejection volumes and volume validation."""

import math


PRINTING_MODE_DROPLET = "droplet"
PRINTING_MODE_STREAM = "stream"
PRINTING_MODE_CHOICES = (PRINTING_MODE_DROPLET, PRINTING_MODE_STREAM)
DROPLET_DEFAULT_EJECTION_VOLUME_NL = 9.0
STREAM_DEFAULT_EJECTION_VOLUME_NL = 60.0
EJECTION_VOLUME_HARD_MIN_NL = 1.0
EJECTION_VOLUME_HARD_MAX_NL = 250.0


def normalize_printing_mode(value, *, fallback=PRINTING_MODE_DROPLET) -> str:
    mode = str(value or "").strip().lower()
    if mode in PRINTING_MODE_CHOICES:
        return mode
    return str(fallback or PRINTING_MODE_DROPLET)


def infer_printing_mode_from_volume(volume_nl, *, fallback=PRINTING_MODE_DROPLET) -> str:
    try:
        volume = float(volume_nl)
    except Exception:
        return normalize_printing_mode(fallback)
    if volume >= 40.0:
        return PRINTING_MODE_STREAM
    return PRINTING_MODE_DROPLET


def printing_mode_default_ejection_volume_nl(mode: str) -> float:
    mode = normalize_printing_mode(mode)
    return (
        STREAM_DEFAULT_EJECTION_VOLUME_NL
        if mode == PRINTING_MODE_STREAM
        else DROPLET_DEFAULT_EJECTION_VOLUME_NL
    )


def printing_mode_allowed_range_nl(mode: str) -> tuple[float, float]:
    return (EJECTION_VOLUME_HARD_MIN_NL, EJECTION_VOLUME_HARD_MAX_NL)


def validate_ejection_volume_for_mode(volume_nl, mode: str, *, label: str = "Ejection volume") -> float:
    try:
        volume = float(volume_nl)
    except Exception:
        raise ValueError(f"{label} must be numeric.")

    mode = normalize_printing_mode(mode)
    lo, hi = printing_mode_allowed_range_nl(mode)
    if not math.isfinite(volume) or volume < lo or volume > hi:
        raise ValueError(
            f"{label} {volume:.3f} nL is outside the allowed range for {mode} mode "
            f"({lo:.1f}-{hi:.1f} nL)."
        )
    return volume
