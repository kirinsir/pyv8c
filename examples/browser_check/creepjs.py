"""打开 CreepJS。当前页面没有 trust score 这一行，改记比例和被标 blocked 的项。"""
import re

from common import TEXT_REPORT, collect_page, open_page, run_main

READY = "document.body && document.body.innerText.length > 5000"
NOTE = re.compile(
    r'\d+\s*%|blocked|unsupported|like headless|headless:|stealth:|canvas|gpu',
    re.I,
)


def notes(text):
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and NOTE.search(stripped):
            kept.append(stripped[:180])
        if len(kept) >= 40:
            break
    return kept


def percent(text, label):
    found = re.search(label + r'\s*([0-9]+%)', text, re.I)
    return found.group(1) if found else None


async def run(*, proxy, timeout):
    async with open_page(proxy=proxy) as page:
        collected = await collect_page(
            page,
            'https://abrahamjuliot.github.io/creepjs/',
            name='creepjs',
            ready=READY,
            script=TEXT_REPORT,
            timeout=timeout,
            settle=12,
        )
    text = ((collected.get('report') or {}).get('text')) or ''
    return {
        'site': 'creepjs',
        'like_headless': percent(text, 'like headless:'),
        'headless': percent(text, 'headless:'),
        'stealth': percent(text, 'stealth:'),
        'notes': notes(text),
        'title': (collected.get('report') or {}).get('title'),
        'signals': collected.get('signals'),
        'ready': collected['ready'],
        'navigation_error': collected['navigation_error'],
        'read_error': collected['read_error'],
        'html': collected.get('html'),
        'html_error': collected.get('html_error'),
        'elapsed': collected['elapsed'],
    }


if __name__ == '__main__':
    raise SystemExit(run_main('读取 CreepJS 的比例和 blocked 项', run, 90))
