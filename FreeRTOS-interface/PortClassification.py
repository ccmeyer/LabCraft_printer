"""Heuristic USB port classification for the application connection controls."""


def classify_usb_port(
    *,
    vid: str | None,
    pid: str | None,
    description: object = None,
    manufacturer: object = None,
    product: object = None,
) -> str | None:
    """Suggest a device kind from normalized IDs and descriptive metadata."""
    text = " ".join(
        str(value or "").casefold()
        for value in (description, manufacturer, product)
    )

    # MCU indicators take precedence when metadata matches both kinds.
    if (
        (vid == "10c4" and pid == "ea60")
        or vid == "0483"
        or "cp210" in text
        or "stm" in text
    ):
        return "mcu"
    if (vid == "067b" and pid == "23a3") or any(
        marker in text
        for marker in (
            "prolific",
            "balance",
            "scale",
            "ohaus",
            "sartorius",
            "mettler",
            "toledo",
        )
    ):
        return "balance"
    return None
