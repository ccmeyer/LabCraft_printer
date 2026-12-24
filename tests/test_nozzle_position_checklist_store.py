import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from tests.calibration_test_utils import ensure_calibration_import_stubs


ensure_calibration_import_stubs()

from CalibrationClasses.Model import NozzlePositionChecklistStore


def _manifest_path():
    return (
        Path(__file__).resolve().parents[1]
        / "FreeRTOS-interface"
        / "CalibrationClasses"
        / "test_images"
        / "NozzlePositionCalibrationProcess"
        / "checklist_manifest.v1.json"
    )


def _dummy_model_with_unknown_reagent():
    return SimpleNamespace(
        rack_model=SimpleNamespace(get_gripper_printer_head=lambda: None),
    )


def test_store_exports_share_the_same_class():
    import CalibrationClasses
    from CalibrationClasses import NozzlePositionChecklist, View

    assert NozzlePositionChecklistStore is NozzlePositionChecklist.NozzlePositionChecklistStore
    assert CalibrationClasses.NozzlePositionChecklistStore is NozzlePositionChecklistStore
    assert View.NozzlePositionChecklistStore is NozzlePositionChecklistStore


def test_store_manifest_reload_rejects_wrong_version_and_keeps_previous_rows(tmp_path):
    path = tmp_path / "checklist_manifest.v1.json"
    path.write_bytes(_manifest_path().read_bytes())
    store = NozzlePositionChecklistStore(_dummy_model_with_unknown_reagent(), base_dir=tmp_path)
    rows = store.get_rows()
    manifest = json.loads(path.read_text(encoding="utf-8"))

    path.write_text(json.dumps({**manifest, "schema_version": 2}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version must be 1"):
        store.load_manifest()
    assert store.get_rows() == rows

    manifest["cases"][0]["steps"][0]["required"]["droplet"] = 4
    path.write_text(json.dumps(manifest), encoding="utf-8")
    store.load_manifest()
    reopened = NozzlePositionChecklistStore(_dummy_model_with_unknown_reagent(), base_dir=tmp_path)
    assert reopened.get_rows() == store.get_rows()
    assert reopened.get_row(rows[0]["row_key"])["required_droplet"] == 4

    session = Path(reopened.begin_session(session_id="session_reload"))
    meta = json.loads((session / "session_meta.json").read_text(encoding="utf-8"))
    assert meta["schema_version"] == meta["manifest_schema_version"] == 1
    assert meta["manifest_path"] == "../checklist_manifest.v1.json"
    assert meta["session_id"] == session.name == "session_reload"


def test_store_failed_image_write_does_not_count_or_record_capture(tmp_path, monkeypatch):
    store = NozzlePositionChecklistStore(
        _dummy_model_with_unknown_reagent(), base_dir=tmp_path, manifest_path=_manifest_path()
    )
    monkeypatch.setattr(cv2, "imwrite", lambda path, image: False)
    row_key = "NP_OK_CENTERED:default"

    with pytest.raises(OSError, match="Failed to write capture image"):
        store.capture_for_row(
            row_key, "background", np.zeros((8, 8), dtype=np.uint8), selected_label="sel"
        )

    assert store.get_row_status(row_key)["accepted_background"] == 0
    assert store.reject_last_capture() is None
    assert not Path(store.records_path).exists()


def test_store_writes_capture_records_with_selected_label_and_unknown_reagent(tmp_path):
    store = NozzlePositionChecklistStore(
        _dummy_model_with_unknown_reagent(),
        base_dir=str(tmp_path / "NozzlePositionCalibrationProcess"),
        manifest_path=str(_manifest_path()),
    )
    store.begin_session(session_id="session_test")

    row_key = "NP_OK_CENTERED:default"
    frame = np.zeros((32, 40, 3), dtype=np.uint8)
    rec = store.capture_for_row(
        row_key,
        "background",
        frame,
        selected_label="Centered nozzle / Centered detection",
        machine_state={"X": np.int64(1), "Y": 2, "Z": 3},
        camera_settings={
            "flash_delay_us": 5000,
            "gain": np.float32(1.25),
            "roi": np.array([10, 20]),
            "captured_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
        },
        reagent_name=store.resolve_reagent_name(),
    )

    assert rec["selected_label"] == "Centered nozzle / Centered detection"
    assert rec["reagent_name"] == "unknown"
    img_path = Path(store.session_dir) / Path(rec["image_relpath"])
    assert img_path.exists()
    assert img_path.parent == (
        Path(store.session_dir) / "images" / "NP_OK_CENTERED" / "default" / "background"
    )
    assert cv2.imread(str(img_path)).shape == frame.shape

    lines = Path(store.records_path).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["record_id"] == rec["record_id"]
    assert payload["capture_role"] == "background"
    assert payload["machine_state"] == {"X": 1, "Y": 2, "Z": 3}
    assert payload["camera_settings"] == {
        "flash_delay_us": 5000,
        "gain": 1.25,
        "roi": [10, 20],
        "captured_at": "2026-01-02 00:00:00+00:00",
    }


def test_store_completion_counts_respect_reject_last(tmp_path):
    store = NozzlePositionChecklistStore(
        _dummy_model_with_unknown_reagent(),
        base_dir=str(tmp_path / "NozzlePositionCalibrationProcess"),
        manifest_path=str(_manifest_path()),
    )
    store.begin_session(session_id="session_counts")

    row_key = "NP_OK_CENTERED:default"
    frame = np.zeros((24, 24, 3), dtype=np.uint8)

    store.capture_for_row(row_key, "background", frame, selected_label="sel")
    for _ in range(3):
        store.capture_for_row(row_key, "droplet", frame, selected_label="sel")

    st = store.get_row_status(row_key)
    assert st["accepted_background"] == 1
    assert st["accepted_droplet"] == 3
    assert st["complete"] is True

    evt = store.reject_last_capture(reason="wrong label")
    assert evt is not None
    st2 = store.get_row_status(row_key)
    assert st2["accepted_droplet"] == 2
    assert st2["complete"] is False
    assert store.reject_last_capture() is None
    previous_log = Path(store.records_path)
    saved = previous_log.read_bytes()
    records = [json.loads(line) for line in saved.splitlines()]
    assert len(records) == 5
    assert records[-1] == evt
    assert records[-1]["target_record_id"] == records[-2]["record_id"]

    store.begin_session(session_id="session_next")
    assert store.get_row_status(row_key)["accepted_droplet"] == 0
    assert store.reject_last_capture() is None
    assert previous_log.read_bytes() == saved


def test_failed_rejection_append_keeps_capture_accepted_and_retryable(tmp_path, monkeypatch):
    store = NozzlePositionChecklistStore(
        _dummy_model_with_unknown_reagent(), base_dir=tmp_path, manifest_path=_manifest_path()
    )
    store.begin_session(session_id="session_retry")
    row_key = "NP_OK_CENTERED:default"
    capture = store.capture_for_row(
        row_key, "droplet", np.zeros((8, 8), dtype=np.uint8), selected_label="sel"
    )
    log = Path(store.records_path)
    original = log.read_bytes()

    def fail_append(event):
        assert event["type"] == "reject"
        raise OSError("checklist log unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(store, "_append_record", fail_append)
        with pytest.raises(OSError, match="checklist log unavailable"):
            store.reject_last_capture(reason="wrong label")

    assert log.read_bytes() == original
    assert capture == json.loads(original)
    assert store.get_row_status(row_key)["accepted_droplet"] == 1

    event = store.reject_last_capture(reason="wrong label")
    assert event["type"] == "reject"
    assert event["target_record_id"] == capture["record_id"]
    assert event["reason"] == "wrong label"
    assert capture["rejected"] is True
    assert capture["rejected_at"].endswith("Z")
    assert event["timestamp_utc"].endswith("Z")
    assert store.get_row_status(row_key)["accepted_droplet"] == 0
    assert store.reject_last_capture() is None
    records = [json.loads(line) for line in log.read_bytes().splitlines()]
    assert records == [json.loads(original), event]


def test_store_pair_metadata_links_droplet_to_background(tmp_path):
    store = NozzlePositionChecklistStore(
        _dummy_model_with_unknown_reagent(),
        base_dir=str(tmp_path / "NozzlePositionCalibrationProcess"),
        manifest_path=str(_manifest_path()),
    )
    store.begin_session(session_id="session_pairing")

    row_key = "NP_OK_CENTERED:default"
    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    pair_id = "pair-test-001"

    bg = store.capture_for_row(
        row_key,
        "background",
        frame,
        selected_label="sel",
        pair_id=pair_id,
        pair_role="background",
        pair_order=1,
        pair_capture_mode="background_then_droplet",
    )
    dr = store.capture_for_row(
        row_key,
        "droplet",
        frame,
        selected_label="sel",
        pair_id=pair_id,
        pair_role="droplet",
        pair_order=2,
        pair_capture_mode="background_then_droplet",
        subtract_background_record_id=bg["record_id"],
        subtract_background_image_relpath=bg["image_relpath"],
    )

    lines = Path(store.records_path).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    payload_bg = json.loads(lines[0])
    payload_dr = json.loads(lines[1])

    assert payload_bg["pair_id"] == pair_id
    assert payload_bg["pair_role"] == "background"
    assert payload_bg["pair_order"] == 1

    assert payload_dr["pair_id"] == pair_id
    assert payload_dr["pair_role"] == "droplet"
    assert payload_dr["pair_order"] == 2
    assert payload_dr["subtract_background_record_id"] == bg["record_id"]
    assert payload_dr["subtract_background_image_relpath"] == bg["image_relpath"]
    assert dr["subtract_background_record_id"] == bg["record_id"]
