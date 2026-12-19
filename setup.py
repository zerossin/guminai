# setup.py
import os
import shutil
import json
import logging
from pathlib import Path

def setup_files():
    templates = {
        'example_questions.json': 'example_questions.template.json',
        'model_presets.json': 'model_presets.template.json'
    }
    for target, template in templates.items():
        if not os.path.exists(target):
            if os.path.exists(template):
                shutil.copy(template, target)
                logging.info(f"{target} 파일이 생성되었습니다. 원하는 설정으로 수정해주세요.")
            else:
                logging.error(f"{template} 파일이 존재하지 않습니다.")

def load_json(file_path, default):
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        logging.warning(f"{file_path} 파일이 없으므로 기본값을 반환합니다.")
        return default
    except json.JSONDecodeError:
        logging.error(f"{file_path} 파일이 유효한 JSON 형식이 아닙니다.")
        return default

def initialize():
    config_dir = os.environ.get('GUMINAI_CONFIG_DIR')
    if config_dir:
        root = Path(config_dir)
        if not root.is_absolute() or not root.is_dir():
            raise ValueError('GUMINAI_CONFIG_DIR must be an existing absolute directory')
        root = root.resolve()

        def config_file(name):
            override = root / f'{name}.json'
            if override.resolve().parent != root:
                raise ValueError(f'Config path escapes GUMINAI_CONFIG_DIR: {name}')
            if override.exists():
                return override
            return Path(__file__).resolve().parent / f'{name}.template.json'
    else:
        setup_files()

        def config_file(name):
            return f'{name}.json'

    all_example_questions = load_json(config_file('example_questions'), {}).get('questions', [])
    model_presets = load_json(config_file('model_presets'), {})
    return all_example_questions, model_presets
