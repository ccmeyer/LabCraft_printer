"""A review is valid only for the measured result, checkpoint and live setup shown."""
from dataclasses import dataclass
import math
from typing import Callable

from ExecutionPlan import canonical_sha256


def measurement_signature(payload):
    return canonical_sha256({key: payload.get(key) for key in (
        "execution_context", "stock_id", "measured_volume_nL", "pw_us", "pressure_psi",
        "printing_mode", "applied_printing_mode", "original_printing_mode", "result_id",
        "result_sha256", "run_id", "phase", "timestamp", "process_run_id", "update_id",
        "source_row_fingerprint",
    )})


@dataclass(frozen=True)
class RecalibrationApproval:
    stock_id: str
    head_id: str
    signature: str
    target_digest: str
    reason: str
    suspect_wells: tuple[str, ...]
    replacement_confirmed: bool
    check_live: Callable[[], bool]

    def verify(self, stock, head_id, volume, mode, payload, counts=None):
        head = payload.get("printer_head")
        if (self.stock_id != stock.stock_id or payload.get("stock_id") != stock.stock_id
                or self.head_id != head_id or getattr(head, "printer_head_id", None) != head_id
                or head.get_stock_id() != stock.stock_id
                or (head_id != stock.printer_head_id and self.replacement_confirmed is not True)):
            raise RuntimeError("Review the stock and confirm any replacement head.")
        if (not self.reason.strip() or not payload.get("execution_context")
                or not (payload.get("result_id") or payload.get("run_id") or payload.get("source_row_fingerprint"))
                or not math.isfinite(volume) or volume <= 0 or volume != payload.get("measured_volume_nL")
                or mode != payload.get("applied_printing_mode")
                or not all(isinstance(payload.get(k), (int, float)) and not isinstance(payload[k], bool)
                           and math.isfinite(payload[k]) and payload[k] > 0 for k in ("pw_us", "pressure_psi"))
                or payload["pw_us"] != int(payload["pw_us"])
                or measurement_signature(payload) != self.signature
                or (counts is not None and canonical_sha256(counts) != self.target_digest)):
            raise RuntimeError("The recalibration review is incomplete or changed. Refresh the preview.")
        if self.check_live() is not True:
            raise RuntimeError("The head, settings or queue changed during review. Refresh the preview.")
