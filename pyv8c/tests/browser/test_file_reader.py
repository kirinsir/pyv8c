"""FileReader delivers its result on the task after the read call.

A listener attached later in the same turn must still run. The completion
task is what makes that possible: the read itself only enters LOADING.
"""
import pytest

from pyv8c.async_api import Browser


@pytest.fixture
async def page():
    browser = await Browser(stub_logging="off").__aenter__()
    opened = browser.new_profile().new_page()
    await opened.set_content("<p>reader</p>", url="https://reader.test/page", wait_until="commit")
    await opened.run_until_idle(timeout=1)
    try:
        yield opened
    finally:
        await browser.close()


async def test_listener_attached_after_read_in_the_same_turn_receives_the_data_url(page):
    pending = page.evaluate("""(() => {
        const blob = new Blob([new Uint8Array([1, 2, 3])], {type: 'image/png'});
        const reader = new FileReader();
        const log = [];
        reader.readAsDataURL(blob);
        reader.addEventListener('loadstart', () => {
            log.push('loadstart:' + reader.readyState + ':' + String(reader.result));
        });
        reader.addEventListener('progress', (event) => {
            log.push('progress:' + event.loaded + '/' + event.total + ':' + event.lengthComputable);
        });
        reader.addEventListener('load', () => log.push('load:' + reader.result));
        reader.addEventListener('loadend', () => log.push('loadend:' + reader.readyState));
        window.__log = log;
        window.__reader = reader;
        return [reader.readyState, reader.result === null, log.slice(), FileReader.EMPTY, FileReader.LOADING, FileReader.DONE];
    })()""")
    assert pending == [1, True, [], 0, 1, 2]

    await page.run_until_idle(timeout=2)

    assert page.evaluate("window.__log") == [
        "loadstart:1:null",
        "progress:3/3:true",
        "load:data:image/png;base64,AQID",
        "loadend:2",
    ]
    assert page.evaluate("[window.__reader.readyState, window.__reader.result, window.__reader.error === null]") == [
        2, "data:image/png;base64,AQID", True,
    ]


async def test_onload_assigned_after_read_sees_an_empty_type_as_octet_stream(page):
    page.evaluate("""(() => {
        window.__result = null;
        const reader = new FileReader();
        reader.readAsDataURL(new Blob([new Uint8Array([1])]));
        reader.onload = () => { window.__result = reader.result; };
    })()""")
    await page.run_until_idle(timeout=2)
    assert page.evaluate("window.__result") == "data:application/octet-stream;base64,AQ=="


async def test_a_second_read_while_loading_is_invalid_state(page):
    assert page.evaluate("""(() => {
        const reader = new FileReader();
        reader.readAsDataURL(new Blob([new Uint8Array([1])]));
        try {
            reader.readAsText(new Blob(['a']));
            return 'no throw';
        } catch (error) {
            return [error.name, error.message, error.code];
        }
    })()""") == [
        "InvalidStateError",
        "Failed to execute 'readAsText' on 'FileReader': The object is already busy reading Blobs.",
        11,
    ]


async def test_missing_and_non_blob_arguments_are_type_errors(page):
    assert page.evaluate("""(() => {
        const reader = new FileReader();
        const missing = (() => { try { reader.readAsArrayBuffer(); return 'no throw'; }
            catch (error) { return [error.name, error.message]; } })();
        const wrong = (() => { try { reader.readAsDataURL(1); return 'no throw'; }
            catch (error) { return [error.name, error.message]; } })();
        return [missing, wrong];
    })()""") == [
        ["TypeError", "Failed to execute 'readAsArrayBuffer' on 'FileReader': 1 argument required, but only 0 present."],
        ["TypeError", "Failed to execute 'readAsDataURL' on 'FileReader': parameter 1 is not of type 'Blob'."],
    ]


async def test_abort_drops_the_queued_load(page):
    page.evaluate("""(() => {
        window.__log = [];
        const reader = new FileReader();
        window.__reader = reader;
        reader.addEventListener('loadstart', () => {
            __log.push('loadstart:' + reader.readyState);
            reader.abort();
            __log.push('aborted:' + reader.readyState + ':' + reader.error.name
                + ':' + reader.error.message + ':' + String(reader.result));
        });
        reader.addEventListener('abort', () => __log.push('abort'));
        reader.addEventListener('load', () => __log.push('load'));
        reader.addEventListener('loadend', () => __log.push('loadend:' + reader.readyState));
        reader.readAsDataURL(new Blob([new Uint8Array([1, 2, 3])], {type: 'image/png'}));
    })()""")
    await page.run_until_idle(timeout=2)
    assert page.evaluate("window.__log") == [
        "loadstart:1",
        "abort",
        "loadend:2",
        "aborted:2:AbortError:The user aborted a request.:null",
    ]
    assert page.evaluate("window.__reader.error.name") == "AbortError"


async def test_abort_while_idle_does_nothing(page):
    assert page.evaluate("""(() => {
        const reader = new FileReader();
        let fired = false;
        reader.onabort = () => { fired = true; };
        reader.abort();
        return [reader.readyState, reader.result === null, reader.error === null, fired];
    })()""") == [0, True, True, False]


async def test_abort_handler_that_starts_another_read_owns_loadend(page):
    page.evaluate("""(() => {
        window.__log = [];
        const reader = new FileReader();
        let started = false;
        reader.addEventListener('loadstart', () => {
            if (started) return;
            started = true;
            reader.abort();
        });
        reader.addEventListener('abort', () => {
            __log.push('abort');
            reader.readAsText(new Blob(['Z']));
            __log.push('restart:' + reader.readyState);
        });
        reader.addEventListener('load', () => __log.push('load:' + reader.result));
        reader.addEventListener('loadend', () => __log.push('loadend:' + reader.readyState + ':' + String(reader.result)));
        reader.readAsDataURL(new Blob([new Uint8Array([1, 2, 3])], {type: 'image/png'}));
    })()""")
    await page.run_until_idle(timeout=2)
    assert page.evaluate("window.__log") == [
        "abort",
        "restart:1",
        "load:Z",
        "loadend:2:Z",
    ]


async def test_array_buffer_binary_string_and_text(page):
    page.evaluate("""(() => {
        window.__out = null;
        const parts = {};
        let left = 4;
        const finish = () => { if (--left === 0) window.__out = parts; };
        const file = new File([new Uint8Array([1, 2, 3])], 'a.png', {type: 'image/png'});
        const buffer = new FileReader();
        buffer.onload = () => {
            const view = new Uint8Array(buffer.result);
            parts.buffer = [buffer.result instanceof ArrayBuffer, view[0], view[1], view[2]];
            parts.file = buffer.result.byteLength;
            finish();
        };
        buffer.readAsArrayBuffer(file);
        const binary = new FileReader();
        binary.onload = () => {
            parts.binary = [...binary.result].map((ch) => ch.charCodeAt(0));
            finish();
        };
        binary.readAsBinaryString(new Blob([new Uint8Array([0, 255, 65])]));
        const text = new FileReader();
        text.onload = () => { parts.text = text.result; finish(); };
        text.readAsText(new Blob([new Uint8Array([0xEF, 0xBB, 0xBF, 0x41, 0x42])]));
        const fallback = new FileReader();
        fallback.onload = () => { parts.fallback = fallback.result; finish(); };
        fallback.readAsText(new Blob([new Uint8Array([65])]), 'not-a-real-encoding');
    })()""")
    await page.run_until_idle(timeout=2)
    assert page.evaluate("window.__out") == {
        "buffer": [True, 1, 2, 3],
        "file": 3,
        "binary": [0, 255, 65],
        "text": "AB",
        "fallback": "A",
    }
