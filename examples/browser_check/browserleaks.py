"""打开 BrowserLeaks 的 javascript、canvas、webgl、webrtc 四页。

这四页没有 failed/passed 标记。记下和指纹一致性有关的格子，以及页面正文里的警告句。
"""
from common import TABLE_REPORT, collect_page, open_page, run_main

PAGES = (
    ('javascript', 'https://browserleaks.com/javascript', "document.querySelectorAll('tr').length > 5",
     ('Screen Resolution', 'locale', 'timeZone', 'language', 'languages', 'platformVersion', 'downlinkMax')),
    ('canvas', 'https://browserleaks.com/canvas', "document.querySelectorAll('tr').length > 3",
     ('Signature', 'Uniqueness', 'Number of Colors', 'File Size')),
    ('webgl', 'https://browserleaks.com/webgl', "document.querySelectorAll('tr').length > 3",
     ('Unmasked Vendor', 'Unmasked Renderer', 'WebGL Report Hash', 'WebGL Image Hash')),
    ('webrtc', 'https://browserleaks.com/webrtc', "document.body && document.body.innerText.length > 200",
     ('IPv4 Address', 'Public IP Address', 'WebRTC Leak Test', 'Local IP Address')),
)


def picked(report, names):
    found = {}
    for cells in (report or {}).get('rows') or []:
        name = cells[0].get('text', '')
        if name in names and name not in found:
            found[name] = cells[1].get('text', '') if len(cells) > 1 else ''
    return found


def warnings(report):
    kept = []
    for line in ((report or {}).get('text') or '').splitlines():
        stripped = line.strip()
        if "doesn't match" in stripped or stripped.startswith('!'):
            kept.append(stripped[:240])
        if len(kept) >= 12:
            break
    return kept


async def run(*, proxy, timeout):
    pages = []
    async with open_page(proxy=proxy) as page:
        for name, url, ready, names in PAGES:
            collected = await collect_page(
                page,
                url,
                name=f'browserleaks-{name}',
                ready=ready,
                script=TABLE_REPORT,
                timeout=timeout,
                settle=4,
            )
            report = collected.get('report') or {}
            pages.append({
                'name': name,
                'url': url,
                'fields': picked(report, names),
                'warnings': warnings(report),
                'ready': collected['ready'],
                'navigation_error': collected['navigation_error'],
                'read_error': collected['read_error'],
                'html': collected.get('html'),
                'html_error': collected.get('html_error'),
                'elapsed': collected['elapsed'],
                'signals': collected.get('signals'),
            })
    return {'site': 'browserleaks', 'pages': pages}


if __name__ == '__main__':
    raise SystemExit(run_main('读取 BrowserLeaks 四个子页', run, 60))
