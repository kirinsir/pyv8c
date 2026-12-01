"""``BroadcastChannel``: one named channel per origin, shared by the realms of one Profile.

The Cloudflare widget opens ``new BroadcastChannel('a')`` and adds a ``message`` listener;
without an implementation the baseline stub answered that call with a Python
``AttributeError`` (``'_listeners'``), so the page caught an engine exception.

Chrome delivers a broadcast as a task on each *receiving* context's queue -- never on the
sender's -- so a channel inside a worker is reached from the page without the sender
running a handler.  The registry is per origin and lives on the Profile, the way cookies
and blob URLs do: two Browsers, or two Profiles of one Browser, do not hear each other.

A post clones the payload in the sender, and the receiver rebuilds it in its own isolate,
the way MessagePort does.  A live JavaScript handle must not cross isolates.
"""
from __future__ import annotations

from contextlib import nullcontext

from pyv8c import pyv8

from ...idl import interface
from ...foundation.arguments import MISSING, dom_string, missing_error
from ...foundation.realm import realm_of
from ...foundation.tasks import TaskSource
from ...foundation.urls import serialize_origin
from ..page_errors import InvalidStateError
from ..clone import structured_clone
from ..dom.events import EventTarget
from ..fetch.events import MessageEvent

__all__ = ["BroadcastChannel"]


def _profile_of(services):
    """Page and worker both expose the owning Profile on ``websocket_services``."""
    sockets = getattr(services, "websocket_services", None)
    return getattr(sockets, "_profile", None)


def _table_lock(services):
    profile = _profile_of(services)
    return profile._state_lock if profile is not None else nullcontext()


def _channels_of(services, origin):
    profile = _profile_of(services)
    if profile is None or origin is None:
        return {}
    with profile._state_lock:
        return profile._broadcast_channels.setdefault(origin, {})


def _posting_context(channel):
    """The isolate posting from this channel: its own, else the one running now."""
    v8_context = getattr(realm_of(channel), "v8_context", None)
    return v8_context if v8_context is not None else pyv8.current_context()


@interface('BroadcastChannel', 'EventTarget')
class BroadcastChannel(EventTarget):
    def __init__(self, name=MISSING, *_extra, services=pyv8.Undefined, _realm=None, **_):
        if name is MISSING:
            raise missing_error('BroadcastChannel', 'BroadcastChannel', 1, 0, constructor=True)
        services = None if services is pyv8.Undefined else services
        super().__init__(services=services or _realm)
        self._name = dom_string(name)
        self._closed = False
        realm = getattr(self._services, 'realm_services', None)
        self._origin = getattr(realm, 'origin', None)
        self._table = _channels_of(self._services, self._origin)
        with _table_lock(self._services):
            self._table.setdefault(self._name, []).append(self)

    def get_name(self): return self._name
    def get_onmessage(self): return self._get_handler("onmessage")
    def get_onmessageerror(self): return self._get_handler("onmessageerror")
    def set_onmessage(self, value): self._set_handler("onmessage", value)
    def set_onmessageerror(self, value): self._set_handler("onmessageerror", value)

    def fn_postMessage(self, message=MISSING, *_extra):
        if message is MISSING:
            raise missing_error('BroadcastChannel', 'postMessage', 1, 0, constructor=False)
        if self._closed:
            raise InvalidStateError("Cannot send messages on a closed BroadcastChannel.")
        data = structured_clone(message, context=_posting_context(self), caller="BroadcastChannel")
        origin = serialize_origin(self._origin) if self._origin is not None else 'null'
        with _table_lock(self._services):
            targets = [target for target in self._table.get(self._name, ())
                       if target is not self and not target._closed]
        for target in targets:
            services = target._services
            if services is None:
                continue
            services.realm_services.post_task(
                lambda target=target, data=data, origin=origin: target._deliver(data, origin),
                TaskSource.POSTED_MESSAGE, label="BroadcastChannel delivery",
                document_bound=True)
        return None

    def fn_close(self, *_extra):
        """Close it: stop receiving, drop out of the registry, keep ``name``."""
        self._closed = True
        with _table_lock(self._services):
            bucket = self._table.get(self._name)
            if bucket and self in bucket:
                bucket.remove(self)
        return None

    def _deliver(self, data, origin):
        if self._closed:
            return
        services = self._services
        if services is not None:
            services.realm_services.materialize_interface("MessageEvent")
        self._dispatch_event(MessageEvent("message", {"data": data, "origin": origin,
                                                       "ports": (), "isTrusted": True},
                                           services=services))
