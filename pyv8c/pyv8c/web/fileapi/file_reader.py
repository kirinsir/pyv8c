"""``FileReader``: read a ``Blob`` and deliver the result on a later task.

The read call returns immediately. ``loadstart``, ``progress``, ``load`` and
``loadend`` run on the next task, so a listener attached later in the same
turn still observes the result. A completion that has been aborted, or
superseded by another read, does not fire ``load``.
"""
import base64
import codecs

from pyv8c import pyv8

from ...foundation.arguments import MISSING, dom_string, interface_value, missing_error
from ...foundation.realm import post_or_call
from ...idl import interface
from ..dom.events import EventTarget
from ..fetch.events import ProgressEvent
from ..page_errors import AbortError, InvalidStateError


def _decode_text(data, encoding):
    """Bytes as text. An unknown label falls back to UTF-8, which strips a BOM."""
    label = "utf-8"
    if encoding is not None:
        label = dom_string(encoding).strip().lower() or "utf-8"
    codec = "utf-8-sig" if label in ("utf-8", "utf8") else label
    try:
        codecs.lookup(codec)
    except LookupError:
        codec = "utf-8-sig"
    return data.decode(codec, "replace")


def _data_url(data, mime):
    kind = mime or "application/octet-stream"
    payload = base64.b64encode(data).decode("ascii")
    return f"data:{kind};base64,{payload}"


def _realm_context(services):
    context = getattr(services, "v8_context", None)
    if context is not None:
        return context
    realm = getattr(services, "realm_services", None)
    return getattr(realm, "v8_context", None) if realm is not None else None


def _array_buffer(data, services):
    """Bytes as an ``ArrayBuffer`` in the reader's realm.

    A completion task has no entered V8 context, and ``JSTypeArray`` refuses
    to build one there. ``Context.to_js`` enters the realm and turns ``bytes``
    into an ``ArrayBuffer``. A read that already sits on a JS stack uses that
    context instead.
    """
    if pyv8.current_context() is not None:
        return pyv8.JSTypeArray(list(data), pyv8.ArrayType.Uint8Array)._get("buffer")
    context = _realm_context(services)
    if context is None:
        raise RuntimeError("FileReader has no realm in which to build an ArrayBuffer")
    return context.to_js(data)


@interface("FileReader", "EventTarget")
class FileReader(EventTarget):
    """The four ``readAs*`` operations share one in-flight read."""

    EMPTY, LOADING, DONE = 0, 1, 2

    def __init__(self, *_extra, services=None, _realm=None, **_):
        if services is pyv8.Undefined:
            services = None
        resolved = services or _realm
        super().__init__(services=resolved)
        self._services = resolved
        self._state = self.EMPTY
        self._result = pyv8.Null
        self._error = pyv8.Null
        self._generation = 0
        self._total = 0

    def get_readyState(self):
        return self._state

    def get_result(self):
        return self._result

    def get_error(self):
        return self._error

    def fn_abort(self, *_extra):
        if self._state != self.LOADING:
            return
        total = self._total
        self._generation += 1
        self._state = self.DONE
        self._result = pyv8.Null
        self._error = AbortError("The user aborted a request.")
        self._fire("abort", 0, total)
        # A listener may have started another read. That operation owns loadend.
        if self._state == self.LOADING:
            return
        self._fire("loadend", 0, total)

    def fn_readAsArrayBuffer(self, blob=MISSING, *_extra):
        self._read("readAsArrayBuffer", blob)

    def fn_readAsBinaryString(self, blob=MISSING, *_extra):
        self._read("readAsBinaryString", blob)

    def fn_readAsDataURL(self, blob=MISSING, *_extra):
        self._read("readAsDataURL", blob)

    def fn_readAsText(self, blob=MISSING, encoding=pyv8.Undefined, *_extra):
        if encoding is pyv8.Undefined or encoding is pyv8.Null:
            encoding = None
        self._read("readAsText", blob, encoding)

    def _read(self, method, blob, encoding=None):
        if blob is MISSING:
            raise missing_error("FileReader", method, 1, 0)
        blob = interface_value(blob, "Blob", "FileReader", method, 1)
        if self._state == self.LOADING:
            raise InvalidStateError(
                f"Failed to execute '{method}' on 'FileReader': "
                "The object is already busy reading Blobs."
            )
        data = bytes(blob._data)
        self._generation += 1
        generation = self._generation
        self._state = self.LOADING
        self._result = pyv8.Null
        self._error = pyv8.Null
        self._total = len(data)
        post_or_call(
            self._services, self._finish, generation, method, data, blob._type, encoding,
        )

    def _current(self, generation, *, loading):
        if generation != self._generation:
            return False
        return self._state == self.LOADING if loading else True

    def _finish(self, generation, method, data, mime, encoding):
        if not self._current(generation, loading=True):
            return
        total = len(data)
        self._fire("loadstart", 0, total)
        if not self._current(generation, loading=True):
            return
        self._result = self._package(method, data, mime, encoding)
        self._state = self.DONE
        for name in ("progress", "load", "loadend"):
            if not self._current(generation, loading=False):
                return
            self._fire(name, total, total)

    def _package(self, method, data, mime, encoding):
        if method == "readAsArrayBuffer":
            return _array_buffer(data, self._services)
        if method == "readAsBinaryString":
            return data.decode("latin-1")
        if method == "readAsDataURL":
            return _data_url(data, mime)
        return _decode_text(data, encoding)

    def _fire(self, name, loaded, total):
        self._dispatch_event(ProgressEvent(name, {
            "isTrusted": True,
            "lengthComputable": True,
            "loaded": loaded,
            "total": total,
        }))
