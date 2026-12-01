"""Script execution, inline handlers and JS helpers for a Page."""

from collections import deque

from pyv8c import pyv8

from ..foundation.host_errors import HostStateError
from ..foundation.tasks import TaskSource
from ..foundation.error_policy import control_exceptions
from .modules import ModuleFetchError, ModuleLoader


class ScriptController:
    """Own script-queue state and execution; runs on the owning Page thread."""

    #: Compiled ad-hoc scripts kept so a repeated evaluate skips compilation.
    COMPILE_CACHE_LIMIT = 32

    def __init__(self, page):
        self.page = page
        self.queue = deque()
        self.defer = deque()
        # (source, filename) -> pyv8.Script, most recently used last.
        self._compiled = {}
        # The realm this controller settles promises in; pinned so that a call in flight
        # keeps belonging to the document that made it, and dropped with that document.
        self._realm_owner = None
        self.reset()

    def reset(self):
        self.dom_blocking_scripts = 0
        self.queue.clear()
        self.defer.clear()
        self._modules = None
        self.pending_module_scripts = 0
        self._deferred_module = None
        self._compiled.clear()

    @property
    def blocks_dom_content_loaded(self):
        return bool(self.dom_blocking_scripts or self.defer or self._deferred_module is not None)

    def clear_js_helpers(self):
        self._realm_owner = None

    @property
    def _realm(self):
        """The realm this controller borrows its promises from.

        The realm owns the context, so it is also what answers once that context is gone: a
        promise or a microtask built by the replaced document reaches the realm it was made
        in, not whichever realm the page has by then.
        """
        realm = self._realm_owner
        if realm is None:
            realm = self._realm_owner = self.page.realm
        return realm

    def make_promise(self):
        return self._realm.make_promise()

    def promise_resolve(self, value):
        return self._realm.promise_resolve(value)

    def retain_object(self, value):
        return self._realm.retain_object(value)

    def enqueue_microtask(self, callback):
        """Queue *callback* as a microtask, in FIFO with promise reactions."""
        return self._realm.enqueue_microtask(callback)

    def evaluate(self, script, filename=None):
        return self.run(self._evaluate_script, script, filename)

    def _evaluate_script(self, script, filename):
        return self.page.v8_context.exec_js(self._compiled_script(script, filename))

    def run(self, operation, *args):
        try:
            if self.page.closed or self.page.profile.closed:
                raise HostStateError("Page is closed")
            target = self.page._devtools_target
            if target is not None:
                target.before_script()
            try:
                return operation(*args)
            finally:
                if target is not None:
                    target.after_script()
        finally:
            self.page.executor.after_callback()

    def _compiled_script(self, script, filename):
        key = (str(script), filename)
        compiled = self._compiled.get(key)
        if compiled is not None:
            self._compiled[key] = compiled
            return compiled
        compiled = pyv8.Script(self.page.v8_context, str(script), filename)
        self._compiled[key] = compiled
        if len(self._compiled) > self.COMPILE_CACHE_LIMIT:
            self._compiled.pop(next(iter(self._compiled)))
        return compiled

    def execute_script(self, node, source, filename=None, *, response=None):
        """Run one classic script with ``document.currentScript`` set to *node*.

        The IDL attribute is non-null only while the script is on the stack.
        """
        if self._sandboxed("allow-scripts"):
            return False
        if not getattr(node, 'attributes', {}).get('src'):
            nonce = str(getattr(node, 'attributes', {}).get('nonce', ''))
            if not self.page.navigation.content_policy.allows_inline(nonce, source_text=source):
                return False
        if getattr(node, "_script_executed", False):
            return True
        node._script_executed = True
        if self.is_module(node):
            self._start_module_script(node, source, filename or self.page.url, response)
            return True
        document = self.page.document
        previous = document.current_script
        document.current_script = node
        try:
            self.evaluate(source, filename=filename or self.page.url)
            return True
        except control_exceptions():
            raise
        except BaseException as exc:
            document.current_script = previous
            # The exception carries the position, so the page gets the throw site.
            self.page.lifecycle.dispatch_script_error(
                node, exc,
                filename=str(getattr(exc, "filename", "") or ""),
                line=int(getattr(exc, "line", 0) or 0),
                column=int(getattr(exc, "column", 0) or 0),
            )
            return False
        finally:
            document.current_script = previous
            self.page.executor.after_callback()

    @staticmethod
    def is_module(node):
        return str(node.get_type() or '').lower() == 'module'

    def _start_module_script(self, node, source, url, response):
        page = self.page
        lifecycle = page.lifecycle
        identity = (page.navigation.generation, page.document)
        deferred = getattr(node, '_script_defer', False)
        self.pending_module_scripts += 1
        if deferred:
            self._deferred_module = node
        finished = False

        def finish(*, terminated=None):
            nonlocal finished
            if finished or not lifecycle._current_document(identity):
                return
            finished = True
            self.pending_module_scripts -= 1
            if deferred:
                self._deferred_module = None
            if terminated is not None:
                lifecycle._fail_load(identity, terminated)
                return
            if deferred:
                page.tasks.post_task(self.run_deferred_scripts, TaskSource.PARSER, document_bound=True)
            lifecycle.maybe_fire_dom_content_loaded()
            lifecycle.maybe_fire_document_load()

        def report_error(error):
            if lifecycle._current_document(identity):
                lifecycle.dispatch_script_error(
                    None, error, filename=getattr(error, 'filename', '') or url,
                    line=getattr(error, 'line', 0), column=getattr(error, 'column', 0),
                )

        def ready(result, error):
            if not lifecycle._current_document(identity):
                return
            if isinstance(error, pyv8.JavaScriptTerminated):
                finish(terminated=error)
                return
            try:
                if isinstance(error, ModuleFetchError):
                    lifecycle.dispatch_page_event('error', node, {'bubbles': False})
                else:
                    if error is None:
                        evaluation, _ = result
                        evaluation.then(lambda *_: None, report_error)
                    else:
                        report_error(error)
                    if response is not None and lifecycle._current_document(identity):
                        lifecycle.dispatch_page_event('load', node, {'bubbles': False})
                if response is not None and lifecycle._current_document(identity):
                    lifecycle.dispatch_progress_event(node, 'loadend')
            except pyv8.JavaScriptTerminated as exc:
                finish(terminated=exc)
                raise
            finally:
                finish()

        try:
            self._module_loader().start(url, ready, source=source, response=response)
        except pyv8.JavaScriptTerminated as error:
            finish(terminated=error)
            raise

    def complete_script_resource(self, node, response, error, *, length=None):
        page = self.page
        lifecycle = page.lifecycle
        identity = (page.navigation.generation, page.document)
        module = self.is_module(node)
        if error is not None:
            if module:
                lifecycle.dispatch_page_event('error', node, {'bubbles': False})
            else:
                lifecycle.dispatch_script_error(node, error)
        elif response is None:
            self.execute_script(node, getattr(node, '_inline_source', ''), page.url)
            return
        else:
            if length is not None and module:
                lifecycle.dispatch_progress_event(
                    node, 'progress', loaded=length, total=length, length_computable=True,
                )
                length = None
                if not lifecycle._current_document(identity):
                    return
            source = None if module else response.body_text()
            started = self.execute_script(node, source, response.url or page.url, response=response)
            if not lifecycle._current_document(identity) or (module and started):
                return
            if length is not None:
                lifecycle.dispatch_progress_event(
                    node, 'progress', loaded=length, total=length, length_computable=True,
                )
            if lifecycle._current_document(identity) and not module:
                lifecycle.dispatch_page_event('load', node, {'bubbles': False})
        if lifecycle._current_document(identity):
            lifecycle.dispatch_progress_event(node, 'loadend')

    def _module_loader(self):
        context = self.page.v8_context
        if self._modules is None or self._modules.context is not context:
            self._modules = ModuleLoader(self.page, context)
        return self._modules

    def import_module_namespace(self, specifier, referrer):
        return self._module_loader().import_module(specifier, referrer or self.page.url)

    def _sandboxed(self, token):
        """True when this realm is sandboxed without granting *token*."""
        tokens = self.page.services.sandbox_tokens
        return tokens is not None and token not in tokens

    def node_adopted(self, node):
        if getattr(node, "localName", "") == "script":
            self.dynamic_script_updated(node)

    def dynamic_script_updated(self, node):
        page = self.page
        if page.closed or getattr(node, "_script_executed", False) or (getattr(node, "_resource_started", False) and getattr(node, "_dynamic_started", False)):
            return
        if self._sandboxed("allow-scripts"):
            return
        # A detached script does not fetch or execute; adoption retries once connected.
        parent = getattr(node, "parentNode", None)
        connected = False
        while parent is not None:
            if parent is page.document:
                connected = True
                break
            parent = getattr(parent, "parentNode", None)
        if not connected:
            return
        node._dynamic_started = True
        node._parser_script = False
        node._script_defer = False
        node._resource_started = False
        if node.get_src():
            # Dynamically inserted classic scripts are async by default; async=false
            # keeps insertion order.
            node._resource_async = bool(node.get_async())
            if not node._resource_async:
                self.dom_blocking_scripts += 1
                self.queue.append(node)
            #: A classic script is a no-cors load; a module script, and one that says
            #: ``crossorigin``, asks for CORS.
            script_request = {"method": "GET", "resource_type": "script"}
            if str(node.attributes.get("type", "")).lower() == "module" \
                    or node.attributes.get("crossorigin") is not None:
                script_request["mode"] = "cors"
            page.document_resources.track_document_resource(node, node.get_src(), script_request, "script")
        else:
            # A script's source is its text content: _raw_text only holds the parse-time
            # copy, which a script built with textContent has none of.
            source = node.get_textContent() or getattr(node, "_raw_text", "")
            if source:
                module = str(node.get_type() or "").lower() == "module"
                if module:
                    page.tasks.post(
                        lambda n=node, text=source: self.execute_script(n, text, page.url))
                else:
                    self.execute_script(node, source, page.url)

    def install_inline_handler(self, node, name, source):
        if self._sandboxed("allow-scripts"):
            return
        try:
            name = str(name).lower()
            target = node._handler_target(name)
            if target is None:
                return
            parameters = 'event,source,lineno,colno,error' \
                if name == 'onerror' and target is self.page.window else 'event'
            fn = self.page.v8_context.exec_js('(function(' + parameters + '){' + str(source) + '\n})')
            node._set_handler(name, fn)
        except control_exceptions():
            raise
        except BaseException as exc:
            self.page.lifecycle.dispatch_script_error(node, exc)

    def drain_script_queue(self):
        page = self.page
        identity = (page.navigation.generation, page.document)
        while (page.lifecycle._current_document(identity) and self.queue
               and getattr(self.queue[0], "_resource_done", False)):
            node = self.queue.popleft()
            self.complete_script_resource(node, node._resource_response, node._resource_error)
            if not page.lifecycle._current_document(identity):
                return
            self.dom_blocking_scripts = max(0, self.dom_blocking_scripts - 1)
        if not self.dom_blocking_scripts and page.navigation.parser is not None and not page.navigation.parser.done:
            page.tasks.post(
                lambda generation=page.navigation.generation: page.navigation.resume_parser(generation),
                TaskSource.PARSER,
            )
        if page.navigation.parser_done:
            self.run_deferred_scripts()

    def run_deferred_scripts(self):
        page = self.page
        if page.closed or not page.navigation.parser_done or self._deferred_module is not None:
            return
        identity = (page.navigation.generation, page.document)
        while self.defer:
            if not page.lifecycle._current_document(identity):
                return
            node = self.defer[0]
            if not getattr(node, "_resource_done", False):
                return
            self.defer.popleft()
            self.complete_script_resource(node, node._resource_response, node._resource_error)
            if self._deferred_module is not None:
                return
        page.lifecycle.maybe_fire_dom_content_loaded()
