"""六个指纹站共用的启动方式：Mac 档案、GeoIP、本机代理。"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'pyv8c'))

from loguru import logger
from pyv8c.async_api import Browser
from pyv8c.foundation import profile_path

DEFAULT_PROXY = 'http://127.0.0.1:7890'
DEFAULT_TIMEOUT = 120
HERE = Path(__file__).resolve().parent
HTML_DIR = HERE / 'html'
_PAGE_NAME = re.compile(r'[a-z0-9][a-z0-9_-]*')

# 本地打开时不要再跑检测脚本，否则结果会被清掉。base 让相对地址仍指向原站。
SNAPSHOT = """(() => {
  const root = document.documentElement.cloneNode(true);
  root.querySelectorAll('script').forEach((node) => node.remove());
  root.querySelectorAll('base').forEach((node) => node.remove());
  let head = root.querySelector('head');
  if (!head) {
    head = document.createElement('head');
    root.insertBefore(head, root.firstChild);
  }
  const base = document.createElement('base');
  base.setAttribute('href', location.href);
  head.insertBefore(base, head.firstChild);
  return '<!DOCTYPE html>\\n' + root.outerHTML;
})()"""

SIGNALS = """(() => {
  const canvas = document.createElement('canvas');
  let webgl = false;
  let webglVendor = '';
  try {
    const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl');
    webgl = Boolean(gl);
    if (gl) {
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      webglVendor = ext ? String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL)) : '';
    }
  } catch (error) {
    webglVendor = String(error);
  }
  return {
    userAgent: navigator.userAgent,
    platform: navigator.platform,
    language: navigator.language,
    languages: Array.from(navigator.languages || []),
    webdriver: navigator.webdriver,
    hardwareConcurrency: navigator.hardwareConcurrency,
    deviceMemory: navigator.deviceMemory,
    vendor: navigator.vendor,
    plugins: navigator.plugins ? navigator.plugins.length : 0,
    webgl: webgl,
    webglVendor: webglVendor,
    date: String(Date()),
  };
})()"""

TEXT_REPORT = """(() => {
  const text = document.body ? document.body.innerText : '';
  return {
    title: document.title,
    text: text.slice(0, 8000),
  };
})()"""

TABLE_REPORT = """(() => {
  const rows = [];
  for (const tr of document.querySelectorAll('tr')) {
    const cells = [];
    for (const el of tr.children) {
      if (el.tagName !== 'TD' && el.tagName !== 'TH') continue;
      cells.push({
        text: (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 400),
        cls: String(el.className || ''),
      });
    }
    if (cells.length >= 2 && cells[0].text) rows.push(cells);
    if (rows.length >= 100) break;
  }
  const text = document.body ? document.body.innerText : '';
  return { title: document.title, rows: rows, text: text.slice(0, 2500) };
})()"""


def proxy_value(raw):
    if raw is None or str(raw).strip().lower() in {'none', ''}:
        return None
    return str(raw)


def argument_parser(description, default_timeout=DEFAULT_TIMEOUT):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--proxy', default=DEFAULT_PROXY, help='代理地址；传 none 表示直连')
    parser.add_argument('--timeout', type=float, default=default_timeout)
    return parser


def configure_logging():
    logger.remove()
    logger.add(sys.stdout, level='INFO')


@asynccontextmanager
async def open_page(*, proxy):
    """打开一个已经完成 GeoIP 的页面。调用方负责关闭浏览器。"""
    async with Browser(
        environment=profile_path('darwin'),
        geoip=True,
        cache=False,
        threaded_loaders=True,
        proxy=proxy,
        http_engine='curl_cffi',
        http_options={'impersonate': 'chrome150', 'timeout': 30, 'retry': 3},
    ) as browser:
        page = (await browser.new_profile_async()).new_page()
        yield page


async def wait_ready(page, expression, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if page.evaluate(expression):
                return True
        except Exception as error:
            logger.info('页面还不能读：{}', error)
        await page.sleep(1)
    return False


def evaluate_data(page, script):
    value = page.evaluate(script)
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {'text': value}
    return value


def write_page_html(page, name):
    if not isinstance(name, str) or _PAGE_NAME.fullmatch(name) is None:
        raise ValueError(f'页面名不合法：{name!r}')
    markup = page.evaluate(SNAPSHOT, timeout=60)
    if not isinstance(markup, str) or not markup.startswith('<!DOCTYPE html>'):
        raise RuntimeError('页面没有返回 HTML 字符串')
    HTML_DIR.mkdir(parents=True, exist_ok=True)
    path = HTML_DIR / f'{name}.html'
    path.write_text(markup, encoding='utf-8')
    logger.info('已保存 {}', path)
    return path.relative_to(HERE).as_posix()


async def collect_page(page, url, *, name, ready, script, timeout, settle=3):
    started = time.monotonic()
    navigation_error = None
    try:
        await page.goto(url, wait_until='domcontentloaded', timeout=min(60, timeout))
    except Exception as error:
        navigation_error = f'{type(error).__name__}: {error}'
        logger.error('打开 {} 失败：{}', url, navigation_error)
    remaining = max(0.0, timeout - (time.monotonic() - started))
    ready_ok = False
    if navigation_error is None and remaining > 0:
        ready_ok = await wait_ready(page, ready, remaining)
        if ready_ok and settle > 0:
            await page.sleep(settle)
    report = None
    signals = None
    read_error = None
    try:
        report = evaluate_data(page, script)
        signals = evaluate_data(page, SIGNALS)
    except Exception as error:
        read_error = f'{type(error).__name__}: {error}'
        logger.error('读取 {} 失败：{}', url, read_error)
    html_file = None
    html_error = None
    try:
        html_file = write_page_html(page, name)
    except Exception as error:
        html_error = f'{type(error).__name__}: {error}'
        logger.error('保存 {} 失败：{}', name, html_error)
    return {
        'url': url,
        'ready': ready_ok,
        'navigation_error': navigation_error,
        'read_error': read_error,
        'signals': signals,
        'report': report,
        'html': html_file,
        'html_error': html_error,
        'elapsed': round(time.monotonic() - started, 2),
    }


def classify_rows(report):
    """把表格行分成 passed / failed / other。分类依据是单元格的 class。"""
    failed = []
    passed = []
    other = []
    for cells in (report or {}).get('rows') or []:
        name = cells[0].get('text', '')
        last = cells[-1]
        blob = ' '.join(f"{cell.get('cls', '')} {cell.get('text', '')}" for cell in cells)
        item = {
            'name': name,
            'value': last.get('text', ''),
            'cls': last.get('cls', ''),
        }
        lowered = blob.lower()
        if 'failed' in lowered or ' warn' in f' {lowered}':
            failed.append(item)
        elif 'passed' in lowered:
            passed.append(item)
        else:
            other.append(item)
    return {'passed': len(passed), 'failed': len(failed), 'failed_rows': failed, 'other_rows': other}


def emit(result):
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write('\n')


def run_main(description, runner, default_timeout=DEFAULT_TIMEOUT):
    parser = argument_parser(description, default_timeout)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('--timeout 必须为正数')
    configure_logging()
    try:
        result = asyncio.run(runner(proxy=proxy_value(args.proxy), timeout=args.timeout))
    except Exception as error:
        logger.error('检测失败：{}: {}', type(error).__name__, error)
        return 1
    emit(result)
    return 0
