"""F1 entry point. Fail before loading the model if the data authority is unavailable."""
import hashlib
import os
from pathlib import Path

from runtime_paths import runtime_path
from runtime_yaml import read_config
from storage_boundary import mode
from db import ready


def preflight():
    required = ('SECRET_KEY', 'ADMIN_PASSWORD', 'CHAT_PASSWORD', 'GUMINAI_DATA_DIR',
                'GUMINAI_CONFIG_DIR', 'GUMINAI_YAML_FILE', 'GUMINAI_STORAGE_ORIGIN',
                'GUMINAI_STORAGE_CA', 'GUMINAI_STORAGE_CERT', 'GUMINAI_STORAGE_KEY')
    if (mode() != 'remote' or 'GUMINAI_SQLITE_PATH' in os.environ
            or not all(os.environ.get(key) for key in required)):
        raise RuntimeError('Incomplete F1 runtime settings')
    if ready() is not True:
        raise RuntimeError('Storage unavailable')
    # Use approved read-only artifacts. Do not rebuild or unpickle an unchecked cache.
    config = read_config()
    for name, key in ((config.get('vector_store_path', 'vector_store.index'), 'GUMINAI_INDEX_SHA256'),
                      ('docstore.pkl', 'GUMINAI_DOCSTORE_SHA256')):
        path = Path(runtime_path(name))
        if not path.is_file():
            raise RuntimeError('Missing search artifact')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != os.environ.get(key):
                raise RuntimeError('Unverified search artifact')


preflight()
from app import app as application
application.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                          SESSION_COOKIE_SAMESITE='Lax')
