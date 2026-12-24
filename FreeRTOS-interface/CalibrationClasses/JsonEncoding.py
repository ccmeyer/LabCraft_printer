"""JSON fallback for NumPy data and calibration metadata."""


def numpy_encoder(obj):
    try:
        import numpy as _np
        if isinstance(obj, (_np.integer,)):
            return int(obj)
        if isinstance(obj, (_np.floating,)):
            return float(obj)
        if isinstance(obj, _np.ndarray):
            return obj.tolist()
    except Exception:
        pass
    # Allow datetime-like, etc.
    try:
        return obj.__json__()
    except Exception:
        pass
    return str(obj)
