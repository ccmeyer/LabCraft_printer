import hashlib

import pytest

from tools import lc001_restore_dfu as recovery


@pytest.mark.parametrize("fault", [None, "different-flash", "second-rom", "different-port", "new-device-number",
                                    "wrong-descriptor", "kernel-access", "revoked", "wrong-image"])
def test_attended_recovery_requires_matching_readback_and_same_device(tmp_path, monkeypatch, fault):
    image = tmp_path / "release"
    image.write_bytes(b"known release")
    monkeypatch.setattr(recovery, "RELEASE", hashlib.sha256(image.read_bytes()).hexdigest())
    node = tmp_path / ("3-2" if fault == "different-port" else recovery.PORT)
    node.mkdir()
    (node / "serial").write_text("other" if fault == "wrong-descriptor" else recovery.SERIAL)
    (node / "dev").write_text("189:5")
    downloads = []
    if fault == "wrong-image":
        image.write_bytes(b"wrong release")
    def check_node(entry):
        if fault == "kernel-access":
            raise RuntimeError("wrong permissions")
    def read(size):
        if fault == "new-device-number":
            (node / "dev").write_text("189:6")
        return b"different" if fault == "different-flash" else image.read_bytes()
    def admit(candidate, target):
        assert candidate == image and target == (recovery.SERIAL, recovery.PORT)
        if fault == "revoked":
            raise RuntimeError("revoked")
    def perform():
        recovery.restore(image, devices=lambda: [node] * (2 if fault == "second-rom" else 1),
                         verify_node=check_node, readback=read, admit=admit, download=downloads.append)
    if fault:
        with pytest.raises((ValueError, RuntimeError)):
            perform()
        assert not downloads
    else:
        perform()
        assert downloads == [image]
