"""打开 bot.sannysoft.com，统计表格里失败的检测项。"""
from common import TABLE_REPORT, classify_rows, collect_page, open_page, run_main

READY = "document.querySelectorAll('table tr td').length > 5"


async def run(*, proxy, timeout):
    async with open_page(proxy=proxy) as page:
        collected = await collect_page(
            page,
            'https://bot.sannysoft.com/',
            name='sannysoft',
            ready=READY,
            script=TABLE_REPORT,
            timeout=timeout,
            settle=2,
        )
    report = collected.get('report') or {}
    counts = classify_rows(report)
    blank = [
        cells[0].get('text', '')
        for cells in report.get('rows') or []
        if cells and not (cells[-1].get('text') or '').strip()
    ]
    return {
        'site': 'sannysoft',
        'passed': counts['passed'],
        'failed': counts['failed'],
        'failed_rows': counts['failed_rows'],
        'blank_rows': blank,
        'signals': collected.get('signals'),
        'ready': collected['ready'],
        'navigation_error': collected['navigation_error'],
        'read_error': collected['read_error'],
        'html': collected.get('html'),
        'html_error': collected.get('html_error'),
        'elapsed': collected['elapsed'],
    }


if __name__ == '__main__':
    raise SystemExit(run_main('统计 sannysoft 失败项', run, 90))
