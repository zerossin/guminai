"""Offline Linux integration. Only generated certificates, fixtures, and socket pairs."""
import json
import os
from pathlib import Path
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def no_network(event, args):
    if event in {'socket.connect', 'socket.bind', 'socket.getaddrinfo', 'socket.sendto'}:
        raise AssertionError('Live network not allowed')


sys.addaudithook(no_network)


def certificates(folder):
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.now(timezone.utc)
    for i, name in enumerate(('ca', 'store', 'app', 'other'), start=1):
        key = ec.generate_private_key(ec.SECP256R1())
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name + '.invalid')])
        if name == 'ca':
            issuer, signer = subject, key
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
                   .public_key(key.public_key()).serial_number(i)
                   .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(hours=1))
                   .add_extension(x509.BasicConstraints(ca=name == 'ca', path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False))
        if name != 'ca':
            usage = ExtendedKeyUsageOID.SERVER_AUTH if name == 'store' else ExtendedKeyUsageOID.CLIENT_AUTH
            builder = (builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name+'.invalid')]), False)
                       .add_extension(x509.ExtendedKeyUsage([usage]), False))
            (folder / (name+'.key')).write_bytes(key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        else:
            builder = builder.add_extension(x509.KeyUsage(True, False, False, False, False, True, True,
                                                         False, False), critical=True)
        (folder / (name+'.crt')).write_bytes(builder.sign(signer, hashes.SHA256()).public_bytes(
            serialization.Encoding.PEM))


def identity(folder, name):
    return dict(GUMINAI_STORAGE_CA=str(folder/'ca.crt'), GUMINAI_STORAGE_CERT=str(folder/(name+'.crt')),
                GUMINAI_STORAGE_KEY=str(folder/(name+'.key')))


def peer(fd):
    from storage_peer import handle_connection
    with socket.socket(fileno=fd) as channel:
        while True:
            data, fds, _, _ = socket.recv_fds(channel, 1, 1)
            if not data:
                break
            try:
                handle_connection(socket.socket(fileno=fds[0]))
            except (ssl.SSLError, ConnectionError):
                pass


def fixture(folder):
    from flask import Flask
    import db
    os.chdir(folder)
    with Flask(__name__).app_context():
        assert db.init_db()
    return folder/'chat_history.db'


def run(folder):
    from contextlib import contextmanager, closing
    import storage_boundary as boundary
    import hashlib
    import runpy
    import db
    folder = Path(folder)
    host = folder/'authority'
    client = folder/'candidate'
    host.mkdir()
    client.mkdir()
    certificates(folder)
    path = fixture(host)
    os.chdir(client)
    (client/'config.yaml').write_text('top_k: 5\nlog_level: CRITICAL\n')
    (client/'model_presets.json').write_text('{"model1":{"display_name":"fixture"}}')
    (client/'example_questions.json').write_text('{"questions":[]}')
    os.environ.update(GUMINAI_STORAGE_MODE='remote', GUMINAI_STORAGE_ORIGIN='https://store.invalid',
                      GUMINAI_CONFIG_DIR=str(client), GUMINAI_DATA_DIR=str(client),
                      GUMINAI_YAML_FILE=str(client/'config.yaml'), **identity(folder,'app'),
                      SECRET_KEY='synthetic-only', ADMIN_PASSWORD='fixture-admin', CHAT_PASSWORD='fixture-guest')
    sys.modules['faiss'] = SimpleNamespace()
    sys.modules['models.vector_store_manager'] = SimpleNamespace(VectorStoreManager=Mock())
    from app import app
    app.config.update(TESTING=True)
    app.config['CONTEXT_PROVIDER'].generate_chat_context = Mock(return_value='')
    app.config['LLM_CLIENT'].generate = Mock(return_value='synthetic-answer')
    http = app.test_client()
    control = None
    calls = []

    def connection(request):
        address = (request.host, request.port)
        assert address[0] in ('store.invalid', 'wrong.invalid')
        calls.append(address[0])
        a, b = socket.socketpair()
        with b:
            socket.send_fds(control, [b'x'], [b.fileno()])
        a.settimeout(5)
        request.sock = a

    @contextmanager
    def running(dbpath):
        nonlocal control
        control, child = socket.socketpair()
        env = dict(PATH=os.defpath, HOME=str(host), PYTHONPATH=os.environ.get('PYTHONPATH', ''),
                   PYTHONNOUSERSITE='1', GUMINAI_STORAGE_MODE='existing', GUMINAI_SQLITE_PATH=str(dbpath),
                   GUMINAI_STORAGE_CLIENT_DNS='app.invalid', **identity(folder, 'store'))
        with subprocess.Popen([sys.executable, "-B", str(ROOT / "tests/storage_flow.py"), 'peer', str(child.fileno())],
                              cwd=host, env=env, pass_fds=(child.fileno(),)) as proc:
            child.close()
            try:
                with patch('http.client.HTTPConnection.connect', connection):
                    yield
            finally:
                control.close()
                assert proc.wait(timeout=10) == 0

    def denied(name, args):
        before = len(calls)
        try:
            boundary.call(name, args)
        except boundary.Unavailable:
            assert len(calls) == before + 1
            return
        raise AssertionError('unexpected operation')

    before = path.read_bytes()
    with running(path):
        for name, key in [('vector_store.index', 'GUMINAI_INDEX_SHA256'), ('docstore.pkl', 'GUMINAI_DOCSTORE_SHA256')]:
            (client/name).write_bytes(b'fixture-only')
            os.environ[key] = hashlib.sha256(b'fixture-only').hexdigest()
        def check_start():
            return runpy.run_path(str(ROOT/'f1_wsgi.py'))['application']
        for override in (dict(GUMINAI_STORAGE_MODE='legacy'), dict(GUMINAI_SQLITE_PATH='unexpected'),
                         dict(GUMINAI_DOCSTORE_SHA256='mismatch'), dict(SECRET_KEY='')):
            with patch.dict(os.environ, override):
                try:
                    check_start()
                except RuntimeError:
                    pass
                else:
                    raise AssertionError('Unsafe startup')
        assert check_start() is app and app.config['SESSION_COOKIE_SECURE']
        print('PASS F1 entrypoint, missing settings, local fallback and unverified cache rejected')
        assert db.ready() is True
        assert http.get('/healthz').status_code == 200
        assert path.read_bytes() == before
        assert http.get('/community/posts').status_code == 401
        assert http.get('/admin/chat_history').status_code == 302
        with patch.dict(os.environ, identity(folder,'other')):
            assert http.get('/healthz').status_code == 503
        with patch.dict(os.environ, GUMINAI_STORAGE_ORIGIN='https://wrong.invalid'):
            assert http.get('/healthz').status_code == 503
        with patch.dict(os.environ, GUMINAI_STORAGE_ORIGIN='http://store.invalid'):
            n = len(calls)
            assert http.get('/healthz').status_code == 503 and n == len(calls)
        denied('sql', {'query':'SELECT 1'})
        denied('delete_agents_by_batch', {'batch_id':'fixture'})
        denied('get_recent_community_posts', dict(limit=-1, board=None, sort='best'))
        denied('get_community_post', dict(post_id=1, path='other'))
        assert before == path.read_bytes()
        print('PASS mTLS, identity and hostname rejection, HTTP blocked, 4 disallowed operations, no DB changes')
        assert http.post('/', data={'password':'fixture-guest'}).status_code == 302
        response = http.post('/chat_api', json={'message':'synthetic-question'})
        assert response.status_code == 200 and response.json['answer'] == 'synthetic-answer'
        agents = app.config['AGENT_REPOSITORY']
        a,b = [agents.save_agent(name, 1, 2, 'sample', '{}', 'fixture') for name in ('a','b')]
        assert a and b and agents.save_agent_relation(a,b,1,0.5,'fixture')
        assert len(agents.get_agents_by_batch('fixture')) == 2
        assert len(http.get('/community/agents').json['agents']) == 2
        app.config['LLM_CLIENT'].generate.return_value='제목: fixture-post\n본문: fixture-body'
        reply = http.post('/community/run_once',json=dict(agent_id=a,board='자유',topic='fixture'))
        assert reply.status_code == 200 and reply.json['post']['id'] == 1
        post = http.get('/community/posts').json['posts'][0]
        assert http.get('/community/post/1').status_code == 200
        updated = http.post('/community/post/1/vote',json={'vote_type':'up'}).json['post']
        assert updated['upvote_count'] == post['upvote_count']+1
        assert updated['view_count'] == post['view_count']+1
        assert http.get('/admin/chat_history').status_code == 302
        assert http.post('/admin/login', data={'password':'fixture-admin'}, follow_redirects=True).status_code == 200
        assert b'synthetic-answer' in http.get('/admin/chat_history').data
        assert b'synthetic-answer' not in http.get('/admin/chat_history?page=2').data
        assert http.post('/admin',data={'top_k':'9'}).status_code == 200
        settings = (client/'config.yaml').read_bytes()
        assert b'top_k: 9' in settings
        http.post('/admin',data={'vector_store_path':'forbidden'})
        assert (client/'config.yaml').read_bytes() == settings
        print('PASS guest and admin separation, chat, posts, view, vote, two agents, relationship')
    # Recover from one official online backup with a live WAL and an uncommitted change.
    recovery = folder/'restore'
    recovery.mkdir()
    restored = recovery/'copy.db'
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
        writer.execute('UPDATE community_posts SET view_count=view_count+1 WHERE id=1')
        writer.commit()
        updated['view_count'] += 1
        writer.execute('DELETE FROM chat_history')
        assert Path(str(path)+'-wal').stat().st_size > 0
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as origin, \
                closing(sqlite3.connect(restored)) as target:
            origin.backup(target)
            assert target.execute('PRAGMA journal_mode=DELETE').fetchone() == ('delete',)
        writer.rollback()
    assert list(recovery.iterdir()) == [restored]
    path.rename(host/'unavailable.source')
    assert not path.exists()
    with running(restored):
        assert http.get('/community/posts').json['posts'][0] == updated
        assert agents.get_agent_relation(a,b)['relation_type'] == 1
        assert len(db.recent_chat_history()) == 1
    with closing(sqlite3.connect(restored.as_uri()+'?mode=ro',uri=True)) as check:
        assert check.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert not check.execute('PRAGMA foreign_key_check').fetchall()
        assert [check.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in boundary.SCHEMA] == [1,1,2,1]
    print('PASS standalone online WAL backup, original absent, fresh storage process, preserved counts 1/1/2/1, integrity and foreign keys')
    missing = host/'absent.db'
    with running(missing):
        assert http.get('/healthz').status_code == 503
        assert http.post('/community/post/1/vote', json={'vote_type':'up'}).status_code == 503
    assert not missing.exists()
    bad = host/'incompatible.db'
    with closing(sqlite3.connect(bad)) as con:
        con.execute('CREATE TABLE agents (id INTEGER)')
    original = bad.read_bytes()
    with running(bad):
        assert http.get('/healthz').status_code == 503
    assert bad.read_bytes() == original
    assert not list(client.glob('*.db*'))
    print('PASS missing and incompatible DB fail closed, no local fallback or schema mutation')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'peer':
        peer(int(sys.argv[2]))
    else:
        os.umask(0o077)
        with tempfile.TemporaryDirectory() as sandbox:
            with patch.dict(os.environ, {'PATH':os.defpath, 'HOME':sandbox,
                                        'PYTHONPATH':os.environ.get('PYTHONPATH',''),
                                        'PYTHON_DOTENV_DISABLED':'1'}, clear=True):
                run(sandbox)
