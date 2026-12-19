# routes/admin.py
from flask import Blueprint, render_template, request, redirect, url_for, session, current_app
from runtime_yaml import read_config, save_config
import logging
from config import config
from db import recent_chat_history
from storage_boundary import mode


def visible(config):
    if mode() != 'remote':
        return config
    return {k: config[k] for k in ('alpha', 'top_k', 'max_total_length', 'max_memory_length') if k in config}


admin_bp = Blueprint('admin', __name__)

@admin_bp.route('/admin', methods=['GET', 'POST'])
def admin_page():
    if not session.get('admin_authenticated'):
        return redirect(url_for('auth.admin_login'))

    # 설정 변경 로직
    if request.method == 'POST':
        new_config = request.form.to_dict()

        # 정수로 변환 가능한 값들은 정수로 변환
        for key, value in new_config.items():
            try:
                if value.isdigit():  # 정수인지 확인
                    new_config[key] = int(value)
            except ValueError:
                continue  # 정수가 아닌 경우 그대로 둠

        try:
            new_config = save_config(new_config)
            # 업데이트된 설정을 현재 애플리케이션 설정에 반영
            current_app.config.update(visible(new_config))
            return render_template('admin.html', success='설정이 업데이트되었습니다.', config=visible(new_config))
        except Exception as e:
            logging.error(f"설정 파일 업데이트 중 오류 발생: {e}")
            return render_template('admin.html', error='설정 업데이트 중 오류가 발생했습니다.', config=visible(config))

    return render_template('admin.html', config=visible(read_config()))

@admin_bp.route('/admin/chat_history')
def chat_history_page():
    if not session.get('admin_authenticated'):
        return redirect(url_for('auth.admin_login'))

    page = request.args.get('page', default=1, type=int)
    if not 1 <= page <= 1000000:
        return 'Invalid page', 400
    rows = recent_chat_history((page - 1) * 100)
    return render_template('chat_history.html', chat_logs=rows[:100], page=page, more=len(rows) > 100)
