"""A duck-typed AutoCAD, with a failure injector.

`cadkit.com` is the module most worth testing and the hardest to test, because the real
object only exists inside a running AutoCAD. The behaviour that matters is not the happy
path -- it is what happens when COM starts rejecting calls mid-walk:

  * a transient rejection on one property  -> tier 1 retries that call
  * a poisoned enumerator                  -> tier 2 restarts the whole scan
  * an entity that raises on `Item(i)`      -> swallowed, but counted

The fake raises the two shapes for real, because the production code dispatches on type as
well as message and a test that loosened that would prove nothing:

  * **busy** is a `pythoncom.com_error` -- what tier 1 catches. Built for real where pywin32
    is importable, so `retry` is exercised through its actual `except` clause.
  * **poisoned** is a `TypeError` -- which is what pywin32 genuinely raises when a COM
    collection stops being walkable ("This object does not support enumeration"), and is why
    `robust` catches `TypeError`/`AttributeError` on top of `com_error`.
"""
from __future__ import annotations

from typing import Any

try:  # pragma: no cover
    import pythoncom

    _COM_ERROR_CLS: type[BaseException] = pythoncom.com_error
except ImportError:  # pragma: no cover
    _COM_ERROR_CLS = TypeError

REJECTED = "Call was rejected by callee."
POISONED = "This object does not support enumeration"
RPC_E_CALL_REJECTED = -2147418111


#: A COM failure that is NOT a busy signal -- a real error, which must not be retried.
E_INVALIDARG = -2147024809


def com_error(hresult: int, message: str) -> BaseException:
    """A real `com_error` where we can build one, so the tiers are tested as written."""
    if _COM_ERROR_CLS is TypeError:  # pragma: no cover
        return TypeError(f"({hresult}, {message!r}, None, None)")
    return _COM_ERROR_CLS(hresult, message, None, None)


def busy_error(message: str = REJECTED) -> BaseException:
    """"AutoCAD is mid-command, ask again." Tier 1's territory."""
    return com_error(RPC_E_CALL_REJECTED, message)


def real_error(message: str = "Invalid argument") -> BaseException:
    """A genuine error. Must re-raise on the first attempt, never be retried."""
    return com_error(E_INVALIDARG, message)


class FakeComError(TypeError):
    """A poisoned enumerator: a TypeError, exactly as pywin32 raises it."""


class Entity:
    def __init__(self, object_name: str = "AcDbLine", handle: str = "1",
                 layer: str = "0", **props: Any):
        self.ObjectName = object_name
        self.Handle = handle
        self.Layer = layer
        for k, v in props.items():
            setattr(self, k, v)


class Viewport(Entity):
    def __init__(self, handle: str, locked: bool = True, **props: Any):
        super().__init__("AcDbViewport", handle, **props)
        self.DisplayLocked = locked
        self.Center = props.get("center", (0.0, 0.0, 0.0))
        self.Target = props.get("target", (0.0, 0.0, 0.0))
        self.Width = props.get("width", 1.0)
        self.Height = props.get("height", 1.0)
        self.CustomScale = props.get("scale", 1.0)


class Block:
    """A block/layout container. `fail_on_item` makes one index raise, as AutoCAD does."""

    def __init__(self, entities: list, fail_on_item: set | None = None,
                 poison_after: int | None = None):
        self._entities = list(entities)
        self._fail = set(fail_on_item or ())
        self._poison_after = poison_after
        self.item_calls = 0

    @property
    def Count(self) -> int:
        return len(self._entities)

    def Item(self, i: int) -> Any:
        self.item_calls += 1
        if self._poison_after is not None and self.item_calls > self._poison_after:
            raise FakeComError(POISONED)
        if i in self._fail:
            raise busy_error()
        return self._entities[i]

    def __iter__(self):
        return iter(self._entities)


class Layout:
    def __init__(self, name: str, entities: list | None = None, model: bool = False,
                 tab_order: int = 0, **plot: Any):
        self.Name = name
        self.ModelType = model
        self.TabOrder = tab_order
        self.Block = Block(entities or [])
        self.ConfigName = plot.get("device", "DWG To PDF.pc3")
        self.CanonicalMediaName = plot.get("media", "ARCH_D_(36.00_x_24.00_Inches)")
        #: Defaults to the Config default, so a bare fake Layout is a CLEAN sheet and a test
        #: that wants a ctb problem has to ask for one.
        self.StyleSheet = plot.get("ctb", "PJCPlot.ctb")
        self.PlotOrigin = plot.get("origin", (0.0, 0.0))


class Document:
    def __init__(self, full_name: str, layouts: list | None = None, saved: bool = True):
        self.FullName = full_name
        self.Layouts = layouts or []
        self.Saved = saved
        self.regens = 0

    def Regen(self, _mode: int) -> None:
        self.regens += 1


class Documents(list):
    """`Documents` with an optional poisoned enumerator."""

    def __init__(self, docs: list, poison_after: int | None = None):
        super().__init__(docs)
        self._poison_after = poison_after
        self.iterations = 0

    @property
    def Count(self) -> int:
        #: `wait_q.py` probes `Documents.Count` precisely because it raises while COM is
        #: wedged -- `IsQuiescent` alone can report fine. The fake must do the same.
        if self._poison_after is not None and self.iterations < self._poison_after:
            raise FakeComError(POISONED)
        return len(self)

    def __iter__(self):
        self.iterations += 1
        if self._poison_after is not None and self.iterations <= self._poison_after:
            raise FakeComError(POISONED)
        return super().__iter__()


class AcadState:
    def __init__(self, quiescent: bool = True):
        self.IsQuiescent = quiescent


class Application:
    def __init__(self, docs: list | None = None, quiescent: bool = True,
                 poison_documents: int | None = None):
        self.Documents = Documents(docs or [], poison_after=poison_documents)
        self.Visible = True
        self._state = AcadState(quiescent)
        self.Name = "AutoCAD"
        self.opened: list = []

    def GetAcadState(self) -> AcadState:
        return self._state

    @property
    def ActiveDocument(self) -> Any:
        if not self.Documents:
            raise FakeComError("no document")
        return self.Documents[0]


class Flaky:
    """Callable that raises `times` busy rejections, then returns `value`."""

    def __init__(self, value: Any = "ok", times: int = 1, exc: BaseException | None = None):
        self.value = value
        self.times = times
        self.exc = exc
        self.calls = 0

    def __call__(self) -> Any:
        self.calls += 1
        if self.calls <= self.times:
            raise self.exc or busy_error()
        return self.value
