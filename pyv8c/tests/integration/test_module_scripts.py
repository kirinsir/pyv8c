import asyncio
import threading

import pytest

from pyv8c.async_api import Browser
from pyv8c.web.fetch.response import Response


async def test_static_module_imports_execute_dependency_before_entry_and_block_dcl():
    deferred = []

    def loader(url, request):
        if url.endswith("/dep.js"):
            return _script("window.__order.push('dep'); export const answer = 41;", url)
        if url.endswith("/main.js"):
            # Sampled when the module graph is fetched: nothing has executed
            # yet, because module execution is deferred until after parsing.
            deferred.append(page.evaluate("__order"))
            return _script("import { answer as value } from './dep.js'; window.__order.push('main:' + value);", url)
        return Response("", {"url": url})

    browser = (await Browser(resource_loader=loader).__aenter__())
    page = browser.new_profile().new_page()
    page.evaluate("window.__order=[]; window.addEventListener('DOMContentLoaded', () => __order.push('dcl'))")
    (await page.set_content("<body><script type='module' src='/main.js'></script><div id='after'></div></body>", url="http://example.test/", wait_until="commit"))
    # Module fetch/execution is deferred; parsing itself continues.
    assert page.evaluate("document.querySelector('#after') !== null")
    assert deferred == [[]]
    (await page.run_until_idle())
    assert page.evaluate("__order") == ["dep", "main:41", "dcl"]
    (await browser.close())


def _script(source, url="", *, mime="text/javascript"):
    headers = {} if mime is None else {"content-type": mime}
    return Response(source, {"url": url, "headers": headers})


async def _open(files, html):
    def loader(url, request):
        for suffix, source in files.items():
            if url.endswith(suffix):
                response = source if isinstance(source, Response) else _script(source)
                response.url = url
                return response
        response = _script("")
        response.url = url
        return response

    browser = (await Browser(resource_loader=loader).__aenter__())
    page = browser.new_profile().new_page()
    (await page.set_content(html, url="http://example.test/", wait_until="commit"))
    (await page.run_until_idle())
    return browser, page


async def _read(files, html, expression):
    browser, page = await _open(files, html)
    try:
        return page.evaluate(expression)
    finally:
        (await browser.close())


async def test_unspaced_import_reads_native_export():
    value = await _read(
        {
            "/dep.js": "window.__order.push('dep'); export const answer = 41;",
            "/main.js": "import{answer as value}from'./dep.js'; window.__order.push('main:' + value);",
        },
        "<script>window.__order=[]; window.addEventListener('DOMContentLoaded', () => __order.push('dcl'))</script>"
        "<script type=module src=/main.js></script>",
        "__order",
    )
    assert value == ["dep", "main:41", "dcl"]


async def test_import_meta_url_replaces_only_the_exact_property():
    meta, text, template, interpolated = await _read(
        {
            "/meta.js": (
                "window.__meta = import.meta.url;"
                "window.__text = 'import.meta.url';"
                "window.__template = `import.meta.url`;"
                "window.__interpolated = `${import.meta.url}`;"
            ),
        },
        "<script type=module src=/meta.js></script>",
        "[__meta, __text, __template, __interpolated]",
    )
    assert meta == "http://example.test/meta.js"
    assert text == "import.meta.url"
    assert template == "import.meta.url"
    assert interpolated == "http://example.test/meta.js"


async def test_aliased_exports_do_not_share_one_global_binding():
    pair = await _read(
        {
            "/one.js": "const local = 1; export { local as a };",
            "/two.js": "const local = 2; export { local as a };",
            "/main.js": (
                "import { a as first } from './one.js';"
                "import { a as second } from './two.js';"
                "window.__pair = [first, second];"
            ),
        },
        "<script type=module src=/main.js></script>",
        "__pair",
    )
    assert pair == [1, 2]


async def test_export_alias_stays_distinct_from_a_local_function():
    imported, local = await _read(
        {
            "/bhk.js": "const axios = 3; export { axios as a }; function a(){ return 7; } window.__local = a();",
            "/main.js": "import { a } from './bhk.js'; window.__imported = a;",
        },
        "<script type=module src=/main.js></script>",
        "[__imported, __local]",
    )
    assert imported == 3
    assert local == 7


async def test_self_import_does_not_loop_and_later_import_sees_the_export():
    seen_undefined, later = await _read(
        {
            "/self.js": "import { value as seen } from './self.js'; window.__seen = (() => { try { return seen } catch (e) { return e.name } })(); export const value = 9;",
            "/later.js": "import { value } from './self.js'; window.__later = value;",
        },
        "<script type=module src=/later.js></script>",
        "[__seen === 'ReferenceError', __later]",
    )
    assert seen_undefined is True
    assert later == 9


async def test_cycle_calls_exported_function_before_the_other_body():
    value = await _read(
        {
            "/lib.js": (
                "import './use.js';"
                "function b(x){return x+1}"
                "function helper(x){return b(x)}"
                "export { helper as g };"
            ),
            "/use.js": (
                "import { g as d } from './lib.js';"
                "window.__out = d(41);"
            ),
        },
        "<script type=module src=/lib.js></script>",
        "__out",
    )
    assert value == 42


async def test_exported_function_reads_a_const_initialized_in_the_body():
    value = await _read(
        {
            "/scale.js": "const factor = 2; export function scale(x){return x * factor}",
            "/main.js": "import { scale } from './scale.js'; window.__out = scale(3);",
        },
        "<script type=module src=/main.js></script>",
        "__out",
    )
    assert value == 6


async def test_dynamic_import_returns_namespace_exports():
    value = await _read(
        {"/mod.js": "export const value = 9;"},
        "<script>window.__box = 'pending'; import('/mod.js').then(ns => { window.__box = ns.value; }, err => { window.__box = 'err:' + err; });</script>",
        "__box",
    )
    assert value == 9


async def test_dynamic_import_reuses_namespace_and_awaits_evaluation():
    browser, page = await _open(
        {"/counter.js": "await new Promise(r => setTimeout(r, 10)); "
                        "export let count = 0; export function increment() { count++; }"},
        """<script>
        Promise.all([import('/counter.js'), import('/counter.js')]).then(([a, b]) => {
            a.increment();
            window.result = [a === b, b.count];
        });
        </script>""",
    )
    try:
        await page.wait_for('window.result !== undefined', timeout=3)
        assert page.evaluate('result') == [True, 1]
    finally:
        await browser.close()


async def test_dynamic_import_preserves_network_compile_link_and_evaluation_errors():
    browser, page = await _open(
        {
            '/missing.js': Response('', {'status': 404}),
            '/plain.js': _script('export const value = 1;', mime='text/plain'),
            '/no-mime.js': _script('export const value = 1;', mime=None),
            '/syntax.js': 'export const = 1;',
            '/link.js': "import { absent } from './valid.js';",
            '/valid.js': _script('export const value = 1;', mime='Text/JavaScript; charset=utf-8'),
            '/throw.js': "throw new RangeError('original failure');",
        },
        """<script>
        (async () => {
            const errors = [];
            for (const specifier of ['/missing.js', '/plain.js', '/no-mime.js', '/syntax.js',
                                     '/syntax.js', '/link.js', '/throw.js', 'bare-module']) {
                try { await import(specifier); errors.push(null); }
                catch (error) { errors.push([error.name, error.message, error instanceof Error]); }
            }
            window.result = [errors, (await import('/valid.js')).value];
        })();
        </script>""",
    )
    try:
        await page.wait_for('window.result !== undefined', timeout=3)
        errors, value = page.evaluate('result')
        assert value == 1
        assert [error[0] for error in errors] == [
            'TypeError', 'TypeError', 'TypeError', 'SyntaxError',
            'SyntaxError', 'SyntaxError', 'RangeError', 'TypeError',
        ]
        assert all(error[2] for error in errors)
        assert 'text/plain' in errors[1][1]
        assert errors[3] == errors[4]
        assert 'absent' in errors[5][1]
        assert errors[6][1] == 'original failure'
    finally:
        await browser.close()


async def test_external_module_reports_fetch_and_link_errors_separately():
    browser, page = await _open(
        {
            '/plain.js': _script("events.push('unexpected execution');", mime='text/plain'),
            '/link.js': "import { absent } from './valid.js';",
            '/valid.js': 'export const present = 1;',
        },
        """<script>
            window.events = [];
            addEventListener('error', event => events.push(event.error.name));
        </script>
        <script type=module src=/plain.js
            onload="events.push('plain-load')" onerror="events.push('plain-error')"></script>
        <script type=module src=/link.js
            onload="events.push('link-load')" onerror="events.push('link-error')"></script>""",
    )
    try:
        await page.wait_for_load_state('load', timeout=3)
        assert page.evaluate('events') == ['plain-error', 'SyntaxError', 'link-load']
    finally:
        await browser.close()


@pytest.mark.parametrize('async_script', [False, True])
@pytest.mark.parametrize('bad_mime', [False, True])
async def test_module_element_waits_for_dependency_graph(async_script, bad_mime):
    entered, release = threading.Event(), threading.Event()

    def loader(url, request):
        if url.endswith('/entry.js'):
            return _script("import './dependency.js'; events.push('entry');", url)
        if url.endswith('/dependency.js'):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release the dependency')
            return _script("events.push('dependency');", url,
                           mime='text/plain' if bad_mime else 'text/javascript')
        return Response('', {'url': url})

    async with Browser(resource_loader=loader, threaded_loaders=True) as browser:
        page = browser.new_profile().new_page()
        try:
            async_attr = 'async' if async_script else ''
            await page.set_content(f"""
                <script>
                    window.events = [];
                    addEventListener('DOMContentLoaded', () => events.push('dcl'));
                    addEventListener('load', () => events.push('window-load'));
                </script>
                <script type=module {async_attr} src=/entry.js
                    onload="events.push('element-load')" onerror="events.push('element-error')"></script>
                """, url='http://example.test/', wait_until='commit')
            assert await asyncio.to_thread(entered.wait, 3), 'module did not request its dependency'
            if async_script:
                await page.wait_for_load_state('domcontentloaded', timeout=3)
                assert page.evaluate('events') == ['dcl']
            else:
                assert page.evaluate('events') == []
        finally:
            release.set()
        await page.wait_for_load_state('load', timeout=3)
        expected = ['element-error'] if bad_mime else ['dependency', 'entry', 'element-load']
        expected = ['dcl', *expected] if async_script else [*expected, 'dcl']
        assert page.evaluate('events') == [*expected, 'window-load']


async def test_navigation_drops_an_old_module_graph_completion():
    entered, release, returned = (threading.Event() for _ in range(3))

    def loader(url, request):
        if url.endswith('/entry.js'):
            return _script("import './slow.js'; window.oldModuleRan = true;", url)
        if url.endswith('/slow.js'):
            entered.set()
            try:
                if not release.wait(5):
                    raise TimeoutError('test did not release the dependency')
                return _script('window.oldDependencyRan = true;', url)
            finally:
                returned.set()
        return Response('', {'url': url})

    async with Browser(resource_loader=loader, threaded_loaders=True) as browser:
        page = browser.new_profile().new_page()
        try:
            await page.set_content("""<script type=module src=/entry.js
                onload="window.oldElementLoaded = true"></script>""",
                url='http://example.test/old', wait_until='commit')
            assert await asyncio.to_thread(entered.wait, 3)
            await page.set_content('<title>replacement</title>', url='http://example.test/new',
                                   wait_until='load')
        finally:
            release.set()
        assert await asyncio.to_thread(returned.wait, 3)
        await page.run_until_idle(timeout=1)
        assert page.evaluate("""[
            document.title, document.readyState,
            'oldModuleRan' in window, 'oldDependencyRan' in window, 'oldElementLoaded' in window
        ]""") == ['replacement', 'complete', False, False, False]
