"""Narrow GuminAI storage operations. No SQL, paths, or arbitrary method names on the wire."""
from functools import wraps
from http.client import HTTPSConnection, HTTPException
import inspect
import json
import math
import os
from pathlib import Path
import sqlite3
import ssl
from urllib.parse import urlsplit

ENDPOINT = '/v1/guminai'
MAX_REQUEST = 256 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
SCHEMA = {
    'chat_history': 'id user_message bot_response timestamp',
    'community_posts': 'id board author_name title content source_topic flair upvote_count downvote_count view_count created_at',
    'agents': 'id nickname region_code citizen_type sumin_job influence activity_freq active_start active_end status persona_json batch_id created_from created_at updated_at',
    'agent_relations': 'source_id target_id relation_type affinity_score reason created_at',
}


class Unavailable(RuntimeError):
    def __init__(self):
        super().__init__('Storage unavailable')


def mode():
    value = os.environ.get('GUMINAI_STORAGE_MODE', 'legacy')
    if value not in ('legacy', 'existing', 'remote'):
        raise Unavailable()
    return value


def existing_connection():
    """Open only a pre-existing local file. Never create or migrate the authority."""
    path = Path(os.environ.get('GUMINAI_SQLITE_PATH', ''))
    if (mode() != 'existing' or not path.is_absolute() or not path.is_file()
            or path.resolve(strict=True) != path or path.stat().st_nlink != 1):
        raise Unavailable()
    conn = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=2)
    try:
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
        tables = dict(conn.execute("SELECT name,type FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"))
        if tables != dict.fromkeys(SCHEMA, 'table'):
            raise Unavailable()
        for table, fields in SCHEMA.items():
            info = conn.execute('SELECT name,pk,hidden FROM pragma_table_xinfo(?) ORDER BY cid', (table,)).fetchall()
            key = ['source_id', 'target_id'] if table == 'agent_relations' else ['id']
            if ([r[0] for r in info] != fields.split() or any(r[2] for r in info)
                    or [r[0] for r in sorted(info, key=lambda r: r[1]) if r[1]] != key):
                raise Unavailable()
        fks = {(row[2], row[3], row[4]) for row in conn.execute('PRAGMA foreign_key_list(agent_relations)')}
        if fks != {('agents', 'source_id', 'id'), ('agents', 'target_id', 'id')}:
            raise Unavailable()
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        conn.close()
        raise


def tls_context(server=False):
    purpose = ssl.Purpose.CLIENT_AUTH if server else ssl.Purpose.SERVER_AUTH
    ctx = ssl.create_default_context(purpose, cafile=os.environ['GUMINAI_STORAGE_CA'])
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_cert_chain(os.environ['GUMINAI_STORAGE_CERT'], os.environ['GUMINAI_STORAGE_KEY'],
                        password=lambda: b'')
    return ctx


def call(name, fields):
    """One HTTPS request. Never follow redirects, retry uncertain writes, or fall back locally."""
    conn = None
    try:
        url = urlsplit(os.environ['GUMINAI_STORAGE_ORIGIN'])
        if (mode() != 'remote' or url.scheme != 'https' or not url.hostname or url.username is not None
                or url.password is not None or url.path not in ('', '/') or url.query or url.fragment):
            raise Unavailable()
        body = json.dumps([name, fields], allow_nan=False, ensure_ascii=False).encode()
        if len(body) > MAX_REQUEST:
            raise Unavailable()
        conn = HTTPSConnection(url.hostname, url.port or 443, timeout=5, context=tls_context())
        conn.request('POST', ENDPOINT, body, {'Content-Type': 'application/json', 'Connection': 'close'})
        response = conn.getresponse()
        if response.status != 200 or response.getheader('Content-Type') != 'application/json':
            raise Unavailable()
        raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise Unavailable()
        return json.loads(raw)['result']
    except (KeyError, ValueError, TypeError, OSError, HTTPException):
        raise Unavailable() from None
    finally:
        if conn is not None:
            conn.close()


def operation(func):
    signature = inspect.signature(func)

    @wraps(func)
    def invoke(*args, **kwargs):
        if mode() != 'remote':
            return func(*args, **kwargs)
        values = signature.bind(*args, **kwargs)
        values.apply_defaults()
        return call(func.__name__, values.arguments)

    return invoke


def valid_fields(fields):
    if not isinstance(fields, dict):
        return False
    for key, value in fields.items():
        if key in ('post_id', 'limit', 'offset', 'status', 'relation_type', 'region_code', 'citizen_type'):
            if type(value) is not int or not 0 <= value < 2**63:
                return False
            if key == 'limit' and not 1 <= value <= 200:
                return False
        elif key == 'affinity_score':
            if type(value) not in (float, int) or not math.isfinite(value):
                return False
        elif key == 'vote_type':
            if value not in ('up', 'down'):
                return False
        elif key == 'sort':
            if value not in ('latest', 'best'):
                return False
        elif value is None and key in ('source_topic', 'board', 'batch_id', 'reason'):
            continue
        elif not isinstance(value, str):
            return False
    return True
