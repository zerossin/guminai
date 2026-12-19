import os
import tempfile
from pathlib import Path

import yaml


def config_path():
    configured = os.environ.get('GUMINAI_YAML_FILE')
    if not configured:
        return Path('config.yaml')
    path = Path(configured)
    if not path.is_absolute() or not path.parent.is_dir():
        raise ValueError('GUMINAI_YAML_FILE requires an absolute path in an existing directory')
    if path.is_symlink() or not path.is_file():
        raise ValueError('GUMINAI_YAML_FILE must be an initialized regular file')
    return path


def read_config():
    with config_path().open(encoding='utf-8') as handle:
        config = yaml.safe_load(handle)
    if not isinstance(config, dict):
        raise ValueError('Configuration must be a YAML mapping')
    return config


def save_config(values):
    path = config_path()
    if not os.environ.get('GUMINAI_YAML_FILE'):
        with path.open('w', encoding='utf-8') as handle:
            yaml.dump(values, handle, allow_unicode=True)
        return values
    if os.environ.get('GUMINAI_STORAGE_MODE') == 'remote':
        permitted = {'alpha', 'top_k', 'max_total_length', 'max_memory_length'}
        if not values or values.keys() - permitted or any(type(v) is not int or v <= 0 for v in values.values()):
            raise ValueError('Unsupported numeric setting')
    current = read_config()
    if values.keys() - current.keys():
        raise ValueError('Unknown configuration keys')
    updated = current | values
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.guminai-', delete=False) as handle:
            tmp = Path(handle.name)
            yaml.safe_dump(updated, handle, allow_unicode=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return updated
