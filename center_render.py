"""Production entry point for the center attendance app on Render."""
import logging
import os
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from urllib.parse import urlsplit

from center_attendance_mobile import App


DISK = Path('/var/data')
DEFAULT_DB = DISK / 'center_attendance.sqlite3'


def plain(start, status, body, head=False):
    start(status, [('Content-Type', 'text/plain; charset=utf-8'),
                   ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                   ('X-Content-Type-Options', 'nosniff'),
                   ('X-Robots-Tag', 'noindex, nofollow')])
    return [b'' if head else body]


def make_app():
    from reportlab.graphics.barcode import qrencoder
    base = (os.environ.get('CENTER_PUBLIC_URL') or os.environ.get('RENDER_EXTERNAL_URL', '')).strip().rstrip('/')
    url = urlsplit(base)
    if (url.scheme != 'https' or not re.fullmatch(r'[a-z0-9][a-z0-9.-]*\.[a-z0-9]+', url.netloc)
            or url.path or url.query or url.fragment):
        raise RuntimeError('Set a public HTTPS origin (no path) or use the Render default URL.')
    password = os.environ.get('CENTER_ADMIN_PASSWORD', '')
    if not 16 <= len(password) <= 128:
        raise RuntimeError('Set a dedicated CENTER_ADMIN_PASSWORD with 16–128 characters.')
    db = Path(os.environ.get('CENTER_DB', str(DEFAULT_DB)))
    if db.resolve() != DEFAULT_DB or not DISK.is_dir() or not os.access(DISK, os.W_OK):
        raise RuntimeError('Attach a writable persistent disk at /var/data and keep CENTER_DB at its configured path.')
    os.umask(0o077)
    app = App(str(db), password, base,
              os.environ.get('CENTER_TELEGRAM_TOKEN', ''), os.environ.get('CENTER_TELEGRAM_CHAT_ID', ''))

    def application(env, start):
        if env.get('PATH_INFO') == '/healthz' and env.get('REQUEST_METHOD') in ('GET', 'HEAD'):
            head = env.get('REQUEST_METHOD') == 'HEAD'
            try:
                with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=1)) as cn:
                    ready = cn.execute("SELECT 1 FROM meta WHERE key='next_report'").fetchone()
                if ready:
                    return plain(start, '200 OK', b'ok\n', head)
            except sqlite3.Error:
                pass
            return plain(start, '503 Service Unavailable', b'not ready\n', head)
        host = env.get('HTTP_HOST', '').lower()
        if host not in (url.netloc, url.netloc + ':443'):
            return plain(start, '400 Bad Request', b'Use the configured web address.\n')

        def start_private(status, headers, exc_info=None):
            return start(status, headers + [('X-Robots-Tag', 'noindex, nofollow')], exc_info)

        return app(env, start_private)

    return application


if __name__ == '__main__':
    from waitress import serve

    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
    serve(make_app(), host='0.0.0.0', port=int(os.environ.get('PORT', '10000')),
          threads=4, max_request_body_size=16384, max_request_header_size=32768,
          channel_timeout=35, clear_untrusted_proxy_headers=True)
