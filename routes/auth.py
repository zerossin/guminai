# routes/auth.py
from flask import Blueprint, render_template, request, redirect, url_for, session
from config import CHAT_PASSWORD, ADMIN_PASSWORD

auth_bp = Blueprint('auth', __name__)

@auth_bp.route('/', methods=['GET', 'POST'])
def index():
    if session.get('authenticated'):
        return redirect(url_for('community.community_page'))

    if request.method == 'POST':
        password = request.form.get('password')
        if CHAT_PASSWORD and password == CHAT_PASSWORD:
            session['authenticated'] = True
            return redirect(url_for('community.community_page'))
        else:
            return render_template('index.html', error='비밀번호가 올바르지 않습니다.')
    return render_template('index.html')

@auth_bp.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if not session.get('admin_authenticated'):
        if request.method == 'POST':
            password = request.form.get('password')
            if ADMIN_PASSWORD and password == ADMIN_PASSWORD:
                session['admin_authenticated'] = True
                return redirect(url_for('admin.admin_page'))
            else:
                return render_template('admin.html', error='비밀번호가 올바르지 않습니다.')
        return render_template('admin.html')
    return redirect(url_for('admin.admin_page'))
