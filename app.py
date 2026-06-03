import os
from datetime import datetime, date
from functools import wraps

from flask import (
    Flask, render_template, request, redirect,
    url_for, flash, session, jsonify, g
)
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3

app = Flask(__name__)

# 生产环境用环境变量中的 SECRET_KEY，本地开发用随机值
app.secret_key = os.environ.get('SECRET_KEY', os.urandom(24))

# 数据库路径：Render 上使用 /data 目录（持久化磁盘挂载点）
# 本地开发时使用项目目录
if os.path.exists('/data'):
    DATA_DIR = '/data'
else:
    DATA_DIR = os.path.dirname(os.path.abspath(__file__))

DATABASE = os.path.join(DATA_DIR, 'weight_tracker.db')


# ──────────────────────────────────────────────
# Database helpers
# ──────────────────────────────────────────────
def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            username    TEXT    UNIQUE NOT NULL,
            password    TEXT    NOT NULL,
            created_at  TEXT    DEFAULT (datetime('now','localtime'))
        );
        CREATE TABLE IF NOT EXISTS weight_records (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            weight      REAL    NOT NULL,
            record_date TEXT    NOT NULL,
            created_at  TEXT    DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (user_id) REFERENCES users(id),
            UNIQUE(user_id, record_date)
        );
    ''')
    db.commit()


with app.app_context():
    init_db()


# ──────────────────────────────────────────────
# Auth decorator
# ──────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash('请先登录', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


# ──────────────────────────────────────────────
# Routes: Auth
# ──────────────────────────────────────────────
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        if not username or not password:
            flash('用户名和密码不能为空', 'error')
            return render_template('register.html')

        if len(password) < 6:
            flash('密码长度至少为6位', 'error')
            return render_template('register.html')

        db = get_db()
        try:
            db.execute(
                'INSERT INTO users (username, password) VALUES (?, ?)',
                (username, generate_password_hash(password))
            )
            db.commit()
            flash('注册成功，请登录', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('用户名已存在', 'error')

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

        db = get_db()
        user = db.execute(
            'SELECT * FROM users WHERE username = ?', (username,)
        ).fetchone()

        if user and check_password_hash(user['password'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            flash(f'欢迎回来，{username}！', 'success')
            return redirect(url_for('dashboard'))

        flash('用户名或密码错误', 'error')

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('已退出登录', 'info')
    return redirect(url_for('login'))


# ──────────────────────────────────────────────
# Routes: Dashboard
# ──────────────────────────────────────────────
@app.route('/dashboard')
@login_required
def dashboard():
    db = get_db()
    records = db.execute(
        '''SELECT weight, record_date FROM weight_records
           WHERE user_id = ? ORDER BY record_date DESC''',
        (session['user_id'],)
    ).fetchall()
    return render_template('dashboard.html', records=records, today=date.today().isoformat())


@app.route('/add_weight', methods=['POST'])
@login_required
def add_weight():
    weight = request.form.get('weight', type=float)
    record_date = request.form.get('record_date', date.today().isoformat())

    if weight is None or weight <= 0 or weight > 500:
        flash('请输入有效的体重（0-500 kg）', 'error')
        return redirect(url_for('dashboard'))

    db = get_db()
    try:
        db.execute(
            '''INSERT INTO weight_records (user_id, weight, record_date)
               VALUES (?, ?, ?)''',
            (session['user_id'], weight, record_date)
        )
        db.commit()
        flash('体重记录已保存', 'success')
    except sqlite3.IntegrityError:
        db.execute(
            '''UPDATE weight_records SET weight = ?
               WHERE user_id = ? AND record_date = ?''',
            (weight, session['user_id'], record_date)
        )
        db.commit()
        flash('该日期的体重记录已更新', 'info')

    return redirect(url_for('dashboard'))


@app.route('/delete_weight/<record_date>', methods=['POST'])
@login_required
def delete_weight(record_date):
    db = get_db()
    db.execute(
        'DELETE FROM weight_records WHERE user_id = ? AND record_date = ?',
        (session['user_id'], record_date)
    )
    db.commit()
    flash('记录已删除', 'info')
    return redirect(url_for('dashboard'))


# ──────────────────────────────────────────────
# Routes: Compare
# ──────────────────────────────────────────────
@app.route('/compare')
@login_required
def compare():
    db = get_db()
    users = db.execute(
        'SELECT id, username FROM users WHERE id != ? ORDER BY username',
        (session['user_id'],)
    ).fetchall()
    return render_template('compare.html', users=users)


# ──────────────────────────────────────────────
# API endpoints (for charts)
# ──────────────────────────────────────────────
@app.route('/api/my_weights')
@login_required
def api_my_weights():
    db = get_db()
    records = db.execute(
        '''SELECT weight, record_date FROM weight_records
           WHERE user_id = ? ORDER BY record_date''',
        (session['user_id'],)
    ).fetchall()
    return jsonify([{'weight': r['weight'], 'date': r['record_date']} for r in records])


@app.route('/api/user_weights/<int:user_id>')
@login_required
def api_user_weights(user_id):
    db = get_db()
    records = db.execute(
        '''SELECT weight, record_date FROM weight_records
           WHERE user_id = ? ORDER BY record_date''',
        (user_id,)
    ).fetchall()
    user = db.execute('SELECT username FROM users WHERE id = ?', (user_id,)).fetchone()
    return jsonify({
        'username': user['username'] if user else 'Unknown',
        'records': [{'weight': r['weight'], 'date': r['record_date']} for r in records]
    })


@app.route('/api/leaderboard')
@login_required
def api_leaderboard():
    db = get_db()
    rows = db.execute('''
        SELECT u.username, u.id,
               (SELECT w.weight FROM weight_records w
                WHERE w.user_id = u.id ORDER BY w.record_date DESC LIMIT 1) as latest_weight,
               (SELECT w.record_date FROM weight_records w
                WHERE w.user_id = u.id ORDER BY w.record_date DESC LIMIT 1) as latest_date
        FROM users u
        ORDER BY latest_weight ASC
    ''').fetchall()
    return jsonify([{
        'username': r['username'],
        'user_id': r['id'],
        'latest_weight': r['latest_weight'],
        'latest_date': r['latest_date']
    } for r in rows if r['latest_weight'] is not None])


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)
