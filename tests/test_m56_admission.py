"""Exercise the shared Windows and embedded Pi candidate policy without a printer."""
import hashlib

import pytest

from tools import hil_pilot_contract as policy
from tools.qualification.hil import diagnostic_snapshots


@pytest.fixture
def preview(monkeypatch):
    assert policy.M56_IMAGE == policy.PRINT_IMAGE == diagnostic_snapshots.M56_IMAGE
    assert policy.M56_STAMP == diagnostic_snapshots.M56_STAMP
    release = policy.INHIBITED_RELEASE_STAMP.encode() + b"\0"
    image = b"[Perf] %u begin v=5 id=" + policy.M56_STAMP.encode() + b"\0"
    monkeypatch.setattr(policy, "M56_IMAGE", hashlib.sha256(image).hexdigest())
    monkeypatch.setattr(policy, "INHIBITED_RELEASE", hashlib.sha256(release).hexdigest())

    def run(request, candidate=image, restore=release, **kwargs):
        return policy.pilot_images(["a" * 40], lambda _: candidate, restore,
                                   single_candidate=True, production_action=policy.production_action(request),
                                   production_service=bool(request.get("production_service_id")), **kwargs)
    return run


@pytest.mark.parametrize("request_fields", [
    *(dict(action=action) for action in policy.WATER96_ACTIONS),
    dict(action="safe-pilot", app_mcu_id="id"),
    dict(action="safe-pilot", production_service_id="id"),
])
def test_production_only(preview, request_fields):
    row, = preview(request_fields)
    assert (row["sha256"], row["build_stamp"]) == (policy.M56_IMAGE, policy.M56_STAMP)
    assert not policy.pressure_profile(request_fields["action"], row["sha256"],
                                       production_service="production_service_id" in request_fields)["cp2102_capture"]
    with pytest.raises(ValueError, match="Pressure v5"):
        preview(request_fields, candidate=b"other begin v=5 id=" + policy.M56_STAMP.encode() + b"\0")
    with pytest.raises(ValueError, match="v1.3.1"):
        preview(request_fields, restore=b"other Oct 16 2026 13:41:34\0")


def test_exclusive_grant(preview):
    for action in ("safe-pilot", "attended-2104", "attended-2019", "attended-2002"):
        with pytest.raises(ValueError, match="dedicated"):
            preview(dict(action=action))
    with pytest.raises(ValueError, match="dedicated"):
        preview(dict(action="safe-pilot", app_mcu_id="id"), pressure_freshness=True)
    assert not policy.service_image_allowed(policy.M56_IMAGE, inhibited_pair=True)
    assert not policy.service_image_allowed(policy.M56_IMAGE, c01=True)


@pytest.mark.parametrize("slot", ["app_mcu_id", "production_service_id"])
def test_controller_and_owner_bind_inhibited_session_to_exact_restore(slot):
    fields = dict(action="safe-pilot", released_tag="v1.3.1", **{slot: "id"})
    def check(req, commit=policy.INHIBITED_TAG_COMMIT, release=policy.INHIBITED_RELEASE):
        policy.check_production_binding(req, policy.M56_IMAGE, commit, release)

    check(fields)
    for action in ("roundtrip", "activate-development", "attended-2104"):
        with pytest.raises(ValueError, match="dedicated Production"):
            check(dict(fields, action=action))
    with pytest.raises(ValueError, match="pinned"):
        check(fields, commit="0"*40)
    with pytest.raises(ValueError, match="pinned"):
        check(fields, release="0"*64)
    with pytest.raises(ValueError, match="pinned"):
        check(dict(fields, released_tag="unreviewed"))


def test_legacy_binding_is_for_release_recovery_only():
    def check(action, **kwargs):
        fields = dict(action=action, workflow_config=policy.PRINT_BINDING, development_repo=policy.PRINT_CHECKOUT,
                      shared_python=policy.PRINT_PYTHON, released_tag="v1.3.1")
        policy.check_print_binding(fields, policy.LEGACY_PRINT_IMAGE, policy.INHIBITED_TAG_COMMIT,
                                   policy.INHIBITED_RELEASE, **kwargs)

    check("restore-released")
    check("attended-array", replay_array=True)
    for action in policy.WATER96_ACTIONS:
        with pytest.raises(ValueError, match="pinned Production"):
            check(action)
