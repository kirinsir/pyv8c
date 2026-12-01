"""打开 BrowserScan 中文页，摘出机器人分数和异常行。"""
import re

from common import TEXT_REPORT, collect_page, open_page, run_main

READY = "document.body && document.body.innerText.length > 800"
INTERESTING = re.compile(
    r'bot|score|指纹|机器人|检测|异常|不一致|真实|虚假|webgl|webrtc|时区|语言|%',
    re.I,
)


def findings(text):
    pending = '---.---' in text or 'AI 检测' in text
    percents = [] if pending else re.findall(r'\d+(?:\.\d+)?\s*%', text)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and INTERESTING.search(stripped):
            lines.append(stripped[:240])
        if len(lines) >= 40:
            break
    return {'complete': not pending, 'percents': percents[:12], 'lines': lines}


async def run(*, proxy, timeout):
    async with open_page(proxy=proxy) as page:
        collected = await collect_page(
            page,
            'https://www.browserscan.net/zh',
            name='browserscan',
            ready=READY,
            script=TEXT_REPORT,
            timeout=timeout,
            settle=50,
        )
    text = ((collected.get('report') or {}).get('text')) or ''
    return {
        'site': 'browserscan',
        'findings': findings(text),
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
    raise SystemExit(run_main('读取 BrowserScan 中文结果', run, 150))
