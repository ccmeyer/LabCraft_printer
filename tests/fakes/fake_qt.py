from types import SimpleNamespace


class FakeSignal:
    def __init__(self):
        self._callbacks = []

    def connect(self, callback):
        self._callbacks.append(callback)

    def disconnect(self, callback):
        self._callbacks = [cb for cb in self._callbacks if cb is not callback]

    def emit(self, *args, **kwargs):
        for cb in list(self._callbacks):
            cb(*args, **kwargs)


def drive_modal(qapp, trigger, dialog_type, interact):
    """Operate one synchronous Qt dialog and report callback failures to pytest."""
    from PySide6.QtCore import QTimer

    result = error = None

    def respond():
        nonlocal result, error
        dialog = qapp.activeModalWidget()
        try:
            assert isinstance(dialog, dialog_type)
            interact(dialog)
            assert not dialog.isVisible()
            result = dialog.result()
        except BaseException as exc:
            # Qt callbacks cannot raise directly into the test that opened the dialog.
            error = exc
            if dialog is not None and dialog.isVisible():
                dialog.close()

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(respond)
    timer.start(0)
    try:
        trigger()
    finally:
        # A guard may return without ever entering the dialog's event loop.
        timer.stop()
    if error is not None:
        raise error
    assert result is not None, f"Expected {dialog_type.__name__} to open"
    return result


def workflow_context(qapp, view):
    """Minimal context for driving real Qt controls outside the scenario runner."""
    return SimpleNamespace(
        app=qapp,
        view=view,
        deadline=SimpleNamespace(
            remaining_seconds=lambda timeout=None: timeout or 10.0,
            elapsed_seconds=lambda: 0.0,
        ),
        pump_events=qapp.processEvents,
        dialogs=[],
        action_results=[],
        closed=False,
        application_session_id=None,
        record_event=lambda *args, **kwargs: None,
    )
