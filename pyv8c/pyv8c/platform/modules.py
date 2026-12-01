"""Document-owned fetch and evaluation of V8 module graphs."""

from urllib.parse import urljoin, urlsplit

from pyv8c import pyv8

from ..foundation.error_policy import control_exceptions
from ..web.page_errors import PageTypeError, js_error_value


# JavaScript MIME type essence matches, including the legacy HTML types.
_JS_MIME_TYPES = frozenset((
    'application/ecmascript', 'application/javascript', 'application/x-ecmascript',
    'application/x-javascript', 'text/ecmascript', 'text/javascript',
    'text/javascript1.0', 'text/javascript1.1', 'text/javascript1.2',
    'text/javascript1.3', 'text/javascript1.4', 'text/javascript1.5',
    'text/jscript', 'text/livescript', 'text/x-ecmascript', 'text/x-javascript',
))


class ModuleFetchError(PageTypeError):
    """The module graph could not be fetched as JavaScript."""


class ModuleLoader:
    def __init__(self, page, context):
        self.page = page
        self.context = context
        self.records = {}
        self.pending = {}
        self.evaluations = {}

    def compile(self, source, url):
        record, requests = self.context.compile_module(source, url)
        return record, {specifier: self.resolve(url, specifier) for specifier in requests}

    @staticmethod
    def resolve(base, specifier):
        try:
            if specifier.startswith(('/', './', '../')) or urlsplit(specifier).scheme:
                url = urljoin(base, specifier)
                if urlsplit(url).scheme:
                    return url
        except ValueError:
            pass
        raise PageTypeError(f'Cannot resolve module specifier {specifier!r}')

    @staticmethod
    def check_response(url, response):
        if response is None or not 200 <= response.status < 300:
            raise ModuleFetchError(f'Failed to fetch dynamically imported module: {url}')
        content_type = response.headers.fn_get('content-type')
        mime_type = content_type.partition(';')[0].strip().lower() if isinstance(content_type, str) else ''
        if mime_type not in _JS_MIME_TYPES:
            raise ModuleFetchError(f'Expected a JavaScript module at {url}, got MIME type {mime_type!r}')

    def fetch(self, url, done):
        if url in self.records:
            done(self.records[url])
            return
        if url in self.pending:
            self.pending[url].append(done)
            return
        self.pending[url] = [done]

        def loaded(response, error):
            try:
                if error is not None or response is None:
                    raise ModuleFetchError(f'Failed to fetch dynamically imported module: {url}') from error
                actual = str(response.url or url)
                result = self.external_record(actual, response)
            except control_exceptions():
                self.pending.pop(url, None)
                raise
            except (Exception, pyv8.JSException) as exc:
                result = exc
            finish(result)

        def finish(result):
            self.records[url] = result
            for callback in self.pending.pop(url):
                callback(result)

        try:
            self.page.resource_fetcher.load_resource_async(
                url, {'method': 'GET', 'mode': 'cors', 'destination': 'script',
                      'resource_type': 'script'}, loaded)
        except control_exceptions():
            self.pending.pop(url, None)
            raise
        except Exception:
            if url not in self.pending:
                raise
            finish(ModuleFetchError(f'Failed to fetch dynamically imported module: {url}'))

    def external_record(self, url, response):
        self.check_response(url, response)
        if url not in self.records:
            try:
                self.records[url] = self.compile(response.body_text(), url)
            except control_exceptions():
                raise
            except (Exception, pyv8.JSException) as error:
                self.records[url] = error
        return self.records[url]

    def import_module(self, specifier, referrer):
        resolver = pyv8.PromiseResolver(self.context)
        promise = resolver.promise()
        try:
            url = self.resolve(referrer, specifier)
        except PageTypeError as error:
            resolver.reject(error)
            return promise

        def ready(result, error):
            if isinstance(error, pyv8.JavaScriptTerminated):
                return
            if error is not None:
                resolver.reject(js_error_value(error))
                return
            evaluation, namespace = result
            evaluation.then(lambda *_: resolver.resolve(namespace), resolver.reject)

        self.start(url, ready)
        return promise

    def start(self, url, ready, *, source=None, response=None):
        edges = {}
        visited = set()
        outstanding = 1
        finished = False
        root = None

        def finish(result, error):
            nonlocal finished
            if not finished:
                finished = True
                ready(result, error)

        def visit(entry, parent=None, specifier=None):
            nonlocal outstanding, root
            if finished:
                return
            if isinstance(entry, BaseException):
                finish(None, entry)
                return
            record, requests = entry
            if parent is None:
                root = record
            else:
                edges[parent][specifier] = record
            if record not in visited:
                visited.add(record)
                edges[record] = {}
                outstanding += len(requests)
                for name, dependency in requests.items():
                    self.fetch(dependency, lambda result, r=record, n=name: visit(result, r, n))
            outstanding -= 1
            if outstanding == 0 and not finished:
                try:
                    if root not in self.evaluations:
                        self.evaluations[root] = self.context.evaluate_module(root, edges)
                except pyv8.JavaScriptTerminated as error:
                    finish(None, error)
                    raise
                except control_exceptions():
                    raise
                except (Exception, pyv8.JSException) as error:
                    finish(None, error)
                else:
                    finish(self.evaluations[root], None)

        try:
            if response is not None:
                entry = self.external_record(url, response)
            elif source is not None:
                entry = self.compile(source, url)
            else:
                self.fetch(url, visit)
                return
        except control_exceptions():
            raise
        except (Exception, pyv8.JSException) as error:
            if finished:
                raise
            finish(None, error)
        else:
            visit(entry)
