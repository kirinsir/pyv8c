from pyv8c import pyv8


def test_dynamic_import_routes_to_context_on_shared_isolate():
    isolate = pyv8.Isolate()
    queue = pyv8.MicrotaskQueue(isolate)

    def create_context(value):
        def load(specifier, referrer):
            assert specifier == './dep.js'
            assert referrer == 'https://example.test/entry.js'
            resolver = pyv8.PromiseResolver(context)
            resolver.resolve(value)
            return resolver.promise()

        context = pyv8.Context(None, isolate=isolate, microtask_queue=queue, dynamic_import=load)
        return context

    left = create_context('left')
    right = create_context('right')
    try:
        for context in (left, right):
            context.exec_js("import('./dep.js').then(value => globalThis.result = value)",
                            'https://example.test/entry.js')
        queue.checkpoint()
        assert left.exec_js('result') == 'left'
        assert right.exec_js('result') == 'right'
        left.close()
        right.exec_js("import('./dep.js').then(value => globalThis.afterClose = value)",
                      'https://example.test/entry.js')
        queue.checkpoint()
        assert right.exec_js('afterClose') == 'right'
    finally:
        left.close()
        right.close()
        queue.close()
        isolate.close()


def test_module_links_native_live_bindings():
    context = pyv8.Context(None)
    try:
        dependency, _ = context.compile_module(
            'export let count = 0; export function increment() { count++; }',
            'https://example.test/dependency.js',
        )
        entry, requests = context.compile_module(
            'export { count, increment } from "./dependency.js";',
            'https://example.test/entry.js',
        )
        assert requests == ('./dependency.js',)
        _, namespace = context.evaluate_module(entry, {entry: {requests[0]: dependency}})
        assert namespace.count == 0
        namespace.increment()
        assert namespace.count == 1
    finally:
        context.close()
