"""Loopback-only web and mTLS storage integration using disposable fixtures."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tests'))
from storage_fixtures import certificates, identity, fingerprint


def isolated(event, args):
    if event in {'socket.bind', 'socket.connect', 'socket.sendto'} and args[1][0] != '127.0.0.1':
        raise AssertionError('Only loopback sockets allowed')
    if event == 'socket.getaddrinfo' and args[0] not in ('127.0.0.1', None):
        raise AssertionError('No DNS')


def run(folder, payload, archives):
    import requests
    from werkzeug.serving import make_server, WSGIRequestHandler
    receiver = archives/'storage-peer.pyz' if archives else ROOT/'storage_peer.py'
    checker = archives/'check-peer.pyz' if archives else ROOT/'check_peer.py'
    host, client = folder/'store', folder/'web'
    host.mkdir()
    client.mkdir()
    os.chdir(client)
    certificates(folder)
    base = dict(os.environ)
    server = dict(base, GUMINAI_STORAGE_MODE='existing', GUMINAI_STORAGE_ACCESS='probe',
                  GUMINAI_STORAGE_CLIENT_DNS='app.invalid', **identity(folder,'store'),
                  GUMINAI_STORAGE_CLIENT_SHA256=fingerprint(folder,'app'))
    path = host/'chat_history.db'
    # Only the generated fixture may create a database.
    init = "from flask import Flask\nimport db\nwith Flask('fixture').app_context(): assert db.init_db()"
    subprocess.run([sys.executable,'-B','-c',init], cwd=host, check=True, timeout=8,
                   env={**base,'PYTHONPATH':str(ROOT)+os.pathsep+base['PYTHONPATH']})
    before = sha256(path.read_bytes()).digest()
    events = []
    class Receiver(socketserver.BaseRequestHandler):
        def handle(self):
            assert self.client_address[0] == '127.0.0.1'
            result = subprocess.run([sys.executable,'-B',receiver],
                                    stdin=self.request, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    env=server.copy(), cwd=host, timeout=9)
            events.append(result.returncode)

    class Silent(WSGIRequestHandler):
        def log(self, *args): pass

    with socketserver.TCPServer(('127.0.0.1',0), Receiver) as listener:
        worker = threading.Thread(target=listener.serve_forever, daemon=True)
        worker.start()
        try:
            origin = 'https://127.0.0.1:' + str(listener.server_address[1])
            os.environ.update(GUMINAI_STORAGE_MODE='remote', GUMINAI_STORAGE_ORIGIN=origin,
                              GUMINAI_CONFIG_DIR=str(client), GUMINAI_DATA_DIR=str(client),
                              GUMINAI_YAML_FILE=str(client/'config.yaml'), **identity(folder,'app'),
                              SECRET_KEY='synthetic-only', ADMIN_PASSWORD='fixture-admin', CHAT_PASSWORD='fixture-guest')
            sys.path.insert(0,str(payload))
            import storage_boundary as boundary
            assert Path(boundary.__file__).resolve().parent == payload
            def probe(expected, **extra):
                result = subprocess.run([sys.executable, '-B', checker], env={**os.environ, **extra},
                                        capture_output=True, cwd=client, timeout=8)
                assert result.returncode == expected and not result.stderr
                assert bool(result.stdout) == (expected == 0)
            probe(0)
            probe(1, **identity(folder,'replacement'))
            with patch.dict(server, GUMINAI_STORAGE_CLIENT_SHA256=fingerprint(folder,'other')):
                probe(1, **identity(folder,'other'))
            with patch.dict(server, GUMINAI_STORAGE_CLIENT_SHA256=fingerprint(folder,'replacement')):
                probe(0, **identity(folder,'replacement'))
                probe(1)
            with patch.dict(server):
                del server['GUMINAI_STORAGE_ACCESS']
                probe(1)
            for name, fields in [('ready',{}),('recent_chat_history',{'offset':0}),
                                 ('save_chat_history',{'user_message':'never','bot_response':'never'})]:
                try:
                    boundary.call(name,fields)
                except boundary.Unavailable:
                    pass
                else:
                    raise AssertionError('probe unexpectedly granted data operation')
            with patch.dict(server, GUMINAI_SQLITE_PATH=str(path)):
                probe(1)
            with patch.dict(server, GUMINAI_STORAGE_ACCESS='invalid'):
                probe(1)
            with patch.dict(server, GUMINAI_STORAGE_CLIENT_SHA256=''):
                probe(1)
            assert sha256(path.read_bytes()).digest() == before
            print('PASS loopback TCP + mTLS probe without DB path; data calls and mixed mode denied; same DNS replacement and other identity refused',flush=True)
            server.update(GUMINAI_SQLITE_PATH=str(path),GUMINAI_STORAGE_ACCESS='active')
            probe(1)
            (client/'config.yaml').write_text('top_k: 5\nlog_level: CRITICAL\n')
            (client/'model_presets.json').write_text('{"model1":{"display_name":"fixture"}}')
            (client/'example_questions.json').write_text('{"questions":[]}')
            for name,key in [('vector_store.index','GUMINAI_INDEX_SHA256'),('docstore.pkl','GUMINAI_DOCSTORE_SHA256')]:
                (client/name).write_bytes(b'fixture-only')
                os.environ[key]=sha256(b'fixture-only').hexdigest()
            sys.modules['faiss']=SimpleNamespace()
            sys.modules['models.vector_store_manager']=SimpleNamespace(VectorStoreManager=Mock())
            from f1_wsgi import application
            assert Path(sys.modules['app'].__file__).resolve().parent == payload
            application.config['CONTEXT_PROVIDER'].generate_chat_context=Mock(return_value='')
            application.config['LLM_CLIENT'].generate=Mock(return_value='generated-fixture')
            with make_server('127.0.0.1',0,application,request_handler=Silent,
                             ssl_context=(str(folder/'store.crt'),str(folder/'store.key'))) as web:
                http=threading.Thread(target=web.serve_forever,daemon=True)
                http.start()
                try:
                    base_url='https://127.0.0.1:'+str(web.server_port)
                    with requests.Session() as session:
                        session.trust_env=False
                        def call(method,route,status,**kwargs):
                            r=session.request(method,base_url+route,allow_redirects=False,timeout=9,
                                              verify=str(folder/'ca.crt'),**kwargs)
                            assert r.status_code==status,(route,r.status_code,status)
                            return r
                        call('GET','/healthz',200)
                        call('GET','/community/posts',401)
                        login=call('POST','/',302,data={'password':'fixture-guest'})
                        assert all(x in login.headers['Set-Cookie'] for x in ('HttpOnly','Secure','SameSite=Lax'))
                        call('GET','/admin/chat_history',302)
                        reply=call('POST','/chat_api',200,json={'message':'local-test'})
                        assert reply.json()['answer']=='generated-fixture'
                        call('POST','/admin/login',302,data={'password':'fixture-admin'})
                        assert b'generated-fixture' in call('GET','/admin/chat_history',200).content
                        with patch.dict(server,GUMINAI_STORAGE_CLIENT_SHA256=fingerprint(folder,'replacement')):
                            call('GET','/healthz',503)
                            call('POST','/chat_api',503,json={'message':'must-not-persist'})
                        with patch.dict(server,GUMINAI_SQLITE_PATH=str(host/'absent.db')):
                            call('GET','/healthz',503)
                        call('GET','/healthz',200)
                        assert b'generated-fixture' in call('GET','/admin/chat_history',200).content
                finally:
                    web.shutdown()
                    http.join(3)
        finally:
            listener.shutdown()
            worker.join(3)
    assert not (host/'absent.db').exists() and not list(client.glob('*.db*'))
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as con:
        assert con.execute('PRAGMA integrity_check').fetchall()==[('ok',)]
        assert con.execute('SELECT user_message,bot_response FROM chat_history').fetchall()==[('local-test','generated-fixture')]
    print('PASS packaged WSGI HTTPS + real stdin storage peer; guest/admin isolation, Secure session, one chat persisted, 200 -> 503 -> 200, no fallback')
    print('PASS private one-shot storage processes',len(events),'SQLite integrity ok, only synthetic fixture data')


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    sys.addaudithook(isolated)
    os.umask(0o077)
    payload=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT
    with tempfile.TemporaryDirectory() as temp:
        with patch.dict(os.environ,{'PATH':os.defpath,'HOME':temp,'PYTHONPATH':os.environ.get('PYTHONPATH',''),
                                   'PYTHON_DOTENV_DISABLED':'1'},clear=True):
            run(Path(temp),payload,Path(sys.argv[2]).resolve() if len(sys.argv)>2 else None)
