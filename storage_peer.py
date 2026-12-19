"""Private SQLite peer. Accepts a connected socket only, never opens a listening port."""
from http.server import BaseHTTPRequestHandler
import hashlib
import inspect
import json
import os
import ssl

from flask import Flask
import db
from storage_boundary import ENDPOINT, MAX_REQUEST, MAX_RESPONSE, mode, tls_context, valid_fields

store = Flask(__name__)
store.teardown_appcontext(db.close_db)
OPERATIONS = {fn.__name__: fn for fn in (
    db.ready, db.save_chat_history, db.recent_chat_history, db.get_recent_community_posts,
    db.get_community_post, db.save_community_post, db.increment_community_post_view,
    db.vote_community_post, db.save_agent, db.get_agent, db.get_agents_by_batch,
    db.get_all_agents, db.save_agent_relation, db.get_agent_relation,
)}


def access():
    value = os.environ.get('GUMINAI_STORAGE_ACCESS')
    if (value not in ('probe', 'active') or mode() != 'existing'
            or (value == 'probe' and 'GUMINAI_SQLITE_PATH' in os.environ)
            or (value == 'active' and not os.environ.get('GUMINAI_SQLITE_PATH'))):
        raise ValueError('Storage role not configured')
    return value


def dispatch(body):
    request = json.loads(body)
    if not isinstance(request, list) or len(request) != 2 or mode() != 'existing':
        raise ValueError
    name, fields = request
    if access() == 'probe':
        if name != 'probe' or fields != {}:
            raise ValueError
        return b'{"result":{"protocol":"guminai-storage-v1","access":"probe"}}'
    fn = OPERATIONS.get(name)
    if fn is None or not valid_fields(fields) or set(fields) != set(inspect.signature(fn).parameters):
        raise ValueError
    with store.app_context():
        value = fn(**fields)
    result = json.dumps({'result': value}, ensure_ascii=False, allow_nan=False).encode()
    if len(result) > MAX_RESPONSE:
        raise ValueError
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.close_connection = True
        try:
            if (self.path != ENDPOINT or self.headers.get_all('Content-Type') != ['application/json']
                    or self.headers.get_all('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) != 1):
                raise ValueError
            length = int(self.headers['Content-Length'])
            if not 0 < length <= MAX_REQUEST:
                raise ValueError
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError
            data = dispatch(body)
        except Exception:
            self.send_error(503, 'Unavailable')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def handle_connection(raw):
    """Called only by a private, separately approved socket provider."""
    with raw:
        access()
        identity = os.environ['GUMINAI_STORAGE_CLIENT_DNS']
        expected = os.environ['GUMINAI_STORAGE_CLIENT_SHA256']
        if not identity or '*' in identity:
            raise ValueError
        raw.settimeout(5)
        with tls_context(server=True).wrap_socket(raw, server_side=True) as conn:
            names = conn.getpeercert().get('subjectAltName', ())
            if (('DNS', identity) not in names or
                    hashlib.sha256(conn.getpeercert(binary_form=True)).hexdigest() != expected):
                raise ssl.SSLError('Unexpected client')
            Handler(conn, ('private', 0), None)


if __name__ == '__main__':
    # One already-accepted stream on stdin. No listener, shell or path arguments.
    import socket
    try:
        handle_connection(socket.socket(fileno=0))
    except (OSError, ValueError, KeyError, RuntimeError):
        raise SystemExit('Private storage connection refused') from None
