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
