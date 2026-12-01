"""打开 deviceandbrowserinfo 的 bot 检测页，读判定和原因。"""
import re

from common import TEXT_REPORT, collect_page, open_page, run_main

READY = "document.body && document.body.innerText.length > 300"


def verdict(text):
    if re.search(r'you are not a bot|❌?\s*not a bot', text, re.I):
        return 'not_bot'
    if re.search(r'you are a bot', text, re.I):
        return 'bot'
    return 'unknown'


def true_flags(text):
    block = re.search(r'\{\s*"isBot"\s*:.+?\n\}', text, re.S)
    source = block.group(0) if block else ''
    return re.findall(r'"([^"]+)"\s*:\s*true', source)


async def run(*, proxy, timeout):
    async with open_page(proxy=proxy) as page:
        collected = await collect_page(
            page,
            'https://deviceandbrowserinfo.com/are_you_a_bot',
            name='are_you_a_bot',
            ready=READY,
            script=TEXT_REPORT,
            timeout=timeout,
            settle=3,
        )
    text = ((collected.get('report') or {}).get('text')) or ''
    return {
        'site': 'are_you_a_bot',
        'verdict': verdict(text),
        'true_flags': true_flags(text),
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
    raise SystemExit(run_main('读取 are_you_a_bot 判定', run, 75))
