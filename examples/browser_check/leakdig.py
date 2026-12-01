"""打开 LeakDig，摘出分数和标成异常的行。"""
import re

from common import TEXT_REPORT, collect_page, open_page, run_main

READY = "document.body && document.body.innerText.length > 400"
INTERESTING = re.compile(
    r'leak|score|分|异常|风险|检测|不一致|webrtc|webgl|canvas|时区|语言|指纹|%',
    re.I,
)


def findings(text):
    pending = '分析中' in text or '检测中' in text
    percents = [] if pending else re.findall(r'\d+(?:\.\d+)?\s*%', text)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and INTERESTING.search(stripped):
            lines.append(stripped[:240])
        if len(lines) >= 60:
            break
    return {'complete': not pending, 'percents': percents[:12], 'lines': lines}


async def run(*, proxy, timeout):
    async with open_page(proxy=proxy) as page:
        collected = await collect_page(
            page,
            'https://www.leakdig.com/',
            name='leakdig',
            ready=READY,
            script=TEXT_REPORT,
            timeout=timeout,
            settle=30,
        )
    text = ((collected.get('report') or {}).get('text')) or ''
    return {
        'site': 'leakdig',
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
    raise SystemExit(run_main('读取 LeakDig 结果', run, 120))
