"""Read-only Windows replay of the sealed Pi Water item, including its restoration."""
import base64
from hashlib import sha256
import math

from tools import hil_pilot_contract as contract
from . import d04_confirmations, d04_monitored as water, exit_evidence, inhibited_evidence as proof
from .batch import digest, require


def _uart(rows, boot):
    require(len(rows) == 6, "Missing Water UART inventory")
    previous = -1
    node = rows[0]["node"]
    require(type(node) is list and len(node) == 3 and all(type(n) is int and n > 0 for n in node),
            "Invalid Water UART identity")
    for row in rows:
        at = row["at"]
        require(row["boot"] == boot and row["node"] == node and math.isfinite(at) and at >= previous,
                "Changed Water UART or boot")
        previous = at


def replay(remote, plan, session, operator, released_state, *, image, confirmation, grant_sha256):
    """Use the original Windows inputs. Never reconstruct operator consent from a report."""
    exit_evidence.check_image(image)
    contract.verify_peak_restoration(remote, contract.INHIBITED_RELEASE, released_state)
    result = remote["attended_d04"]
    grant = result["work_grant"]
    public = grant["request"]
    require("attended_confirmation" not in public and confirmation, "Expected a redacted Water request")
    request = dict(public, attended_confirmation=confirmation)
    require(result["grant_sha256"] == grant_sha256 == digest(contract.candidate_grant(request, 1))
            and operator == request["operator"] and session == remote["transaction_id"]
            == remote["windows_transaction_id"] == request["windows_transaction_id"]
            and remote["action"] == "attended-d04" and remote["attendance"]["status"] == "live"
            and remote["postflight"]["processes"] == [] and result["flash_count"] == 0
            and remote["firmware_state_before"]["sha256"] == request["d04"]["released_state"]
            and digest(plan) == digest(request["d04"]["plan"]) and result["prior_run_id"] == result["entry"]["run"]
            and result["clearance"] == "clear" and result["recovery"]["verified"] is True
            and result["recovery"]["state"] == released_state
            and result["postflight"] == dict(released=released_state, uart_idle=True),
            "Unbound Water session, clearance or restoration")
    require({k for k in remote if k.startswith("attended_") or k == "production_service"} == {"attended_d04"},
            "Mixed Water workflows")
    water.authority(request)
    _uart(result["uart"], result["pi_boot"])
    installed = dict(remote["stages"][0])
    require(installed.pop("source_commit") == plan["candidate"]["commit"]
            and installed["artifact_sha256"] == sha256(image).hexdigest() == plan["candidate"]["sha256"]
            and installed["live_build_stamp"] == plan["candidate"]["build_stamp"]
            and digest(installed) == digest(result["candidate"]), "Changed Water candidate")
    raw = base64.b64decode(result["recording"], validate=True)
    require(sha256(raw).hexdigest() == result["retired"], "Changed Water recording")
    recording = water.decode_recording(raw)
    grant = dict(grant, request=request)
    d04_confirmations.verify_rows(result["decisions"], grant, result, recording[0])
    receipt = water.replay(request, dict(result, work_grant=grant), recording, image)
    require(digest(receipt) == result["service"], "Changed Water service receipt")
    proof._verify_release(dict(remote, d04_close=result["recovery"]["evidence"]),
                          released_state, receipt, c02=False, app_scope="d04")
    analysis = receipt["analysis"]
    printing = analysis["printing"]
    review = receipt["review"]
    require(result["status"] == ("review" if review else "passed")
            and remote["status"] == ("failed" if review else "passed"), "Changed Water verdict")
    return dict(status=result["status"], service=result["service"], runs=receipt["runs"],
                reader=result["item"]["observer"]["holder"]["adapter"], review=review,
                wells=printing["wells"], pause_ns=printing["pause_ns"], between_wells=printing["between_wells"],
                history=analysis["history"], coverage=analysis["coverage"], maxima_us=analysis["resources"]["maxima_us"])
