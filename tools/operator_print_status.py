"""Read a bounded diagnostic excerpt. No checkout imports in the Pi status lookup."""

import json
import os


def recent_observation(folder):
    """Incomplete, missing or stale observations never decide whether an action is allowed."""
    log = folder / "app.log"
    try:
        if not log.is_file() or log.resolve() != log.absolute():
            return {}
        with log.open("rb") as stream:
            start = max(0, stream.seek(0, os.SEEK_END) - 65536)
            stream.seek(start)
            lines = stream.read(65536).split(b"\n")
    except (OSError, RuntimeError):
        return {}

    result = {}
    # Ignore a partial first or final line. Never copy the rest of the app log.
    for raw in reversed(lines[1 if start else 0:-1]):
        if raw.startswith(b"Water96 status ") and "app" not in result and len(raw) <= 4096:
            try:
                state = json.loads(raw.removeprefix(b"Water96 status "))
                if isinstance(state, dict):
                    result["app"] = state
                    refusal = state.pop("last_rack_refusal", None)
                    if isinstance(refusal, str):
                        result.setdefault("last_rack_refusal", refusal[:512])
            except (ValueError, RecursionError):
                continue
        elif raw.startswith((b"Rack Load blocked (slot ", b"Rack Unload blocked (slot ")):
            result.setdefault("last_rack_refusal", raw[:512].decode("utf-8", errors="replace").strip())
        if len(result) == 2:
            break
    return result
