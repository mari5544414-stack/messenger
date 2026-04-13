from flask import Flask, render_template, request, redirect, url_for, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime
import os
import uuid
import random

UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'static', 'uploads')
ALLOWED_IMAGE = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
ALLOWED_VIDEO = {'mp4', 'webm', 'mov', 'ogg'}
ALLOWED_AUDIO = {'mp3', 'ogg', 'wav', 'webm', 'm4a'}
MAX_FILE_MB = 50

os.makedirs(UPLOAD_FOLDER, exist_ok=True)

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'messenger-secret-key-2024')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///messenger.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['MAX_CONTENT_LENGTH'] = MAX_FILE_MB * 1024 * 1024

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
socketio = SocketIO(app, async_mode='eventlet', cors_allowed_origins='*',
                    max_http_buffer_size=MAX_FILE_MB * 1024 * 1024)

# ─── Models ──────────────────────────────────────────────────────────────────

friendship = db.Table('friendship',
    db.Column('user_id', db.Integer, db.ForeignKey('user.id'), primary_key=True),
    db.Column('friend_id', db.Integer, db.ForeignKey('user.id'), primary_key=True)
)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    avatar_color = db.Column(db.String(7), default='#5b6ef5')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    sent_requests = db.relationship('FriendRequest', foreign_keys='FriendRequest.sender_id', backref='sender', lazy='dynamic')
    received_requests = db.relationship('FriendRequest', foreign_keys='FriendRequest.receiver_id', backref='receiver', lazy='dynamic')
    friends = db.relationship('User', secondary=friendship,
                              primaryjoin=id == friendship.c.user_id,
                              secondaryjoin=id == friendship.c.friend_id,
                              lazy='dynamic')

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def is_friend(self, user):
        return self.friends.filter_by(id=user.id).first() is not None

    def get_friends(self):
        return self.friends.all()

    def to_dict(self):
        return {'id': self.id, 'username': self.username, 'avatar_color': self.avatar_color}


class FriendRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(20), default='pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    text = db.Column(db.Text, nullable=True)
    media_url = db.Column(db.String(300), nullable=True)
    media_type = db.Column(db.String(20), nullable=True)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    is_read = db.Column(db.Boolean, default=False)

    sender = db.relationship('User', foreign_keys=[sender_id])
    receiver = db.relationship('User', foreign_keys=[receiver_id])

    def preview_text(self):
        if self.text:
            return self.text[:40]
        if self.media_type == 'image':
            return '🖼 Фото'
        if self.media_type == 'video':
            return '🎬 Видео'
        if self.media_type == 'audio':
            return '🎤 Голосовое'
        return ''

    def to_dict(self):
        return {
            'id': self.id,
            'sender_id': self.sender_id,
            'receiver_id': self.receiver_id,
            'sender_username': self.sender.username,
            'text': self.text or '',
            'media_url': self.media_url or '',
            'media_type': self.media_type or '',
            'timestamp': self.timestamp.strftime('%H:%M'),
            'date': self.timestamp.strftime('%d %b %Y'),
            'is_read': self.is_read
        }


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


def allowed_file(filename, allowed_set):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in allowed_set


# ─── Auth Routes ─────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if current_user.is_authenticated:
        return redirect(url_for('chat'))
    return redirect(url_for('login'))

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('chat'))
    if request.method == 'POST':
        data = request.get_json()
        username = data.get('username', '').strip()
        password = data.get('password', '')

        if not username or not password:
            return jsonify({'error': 'Заполните все поля'}), 400
        if len(username) < 3:
            return jsonify({'error': 'Имя пользователя — минимум 3 символа'}), 400
        if len(password) < 4:
            return jsonify({'error': 'Пароль — минимум 4 символа'}), 400
        if User.query.filter(User.username.ilike(username)).first():
            return jsonify({'error': f'Имя "{username}" уже занято'}), 400

        colors = ['#5b6ef5', '#e05b7f', '#f5a623', '#2ecc71', '#9b59b6', '#1abc9c', '#e74c3c']
        user = User(username=username, avatar_color=random.choice(colors))
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return jsonify({'redirect': url_for('chat')})

    return render_template('auth.html', mode='register')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('chat'))
    if request.method == 'POST':
        data = request.get_json()
        username = data.get('username', '').strip()
        password = data.get('password', '')
        user = User.query.filter(User.username.ilike(username)).first()
        if not user or not user.check_password(password):
            return jsonify({'error': 'Неверный логин или пароль'}), 401
        login_user(user, remember=True)
        return jsonify({'redirect': url_for('chat')})
    return render_template('auth.html', mode='login')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/chat')
@login_required
def chat():
    return render_template('chat.html', user=current_user)


# ─── Upload Route ─────────────────────────────────────────────────────────────

@app.route('/api/upload', methods=['POST'])
@login_required
def upload_file():
    if 'file' not in request.files:
        return jsonify({'error': 'Файл не найден'}), 400

    file = request.files['file']
    receiver_id = request.form.get('receiver_id', type=int)

    if not file or not file.filename:
        return jsonify({'error': 'Пустой файл'}), 400

    receiver = User.query.get(receiver_id)
    if not receiver or not current_user.is_friend(receiver):
        return jsonify({'error': 'Нет доступа'}), 403

    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''

    if ext in ALLOWED_IMAGE:
        media_type = 'image'
    elif ext in ALLOWED_VIDEO:
        media_type = 'video'
    elif ext in ALLOWED_AUDIO:
        media_type = 'audio'
    else:
        return jsonify({'error': 'Формат не поддерживается'}), 400

    unique_name = f"{uuid.uuid4().hex}.{ext}"
    save_path = os.path.join(UPLOAD_FOLDER, unique_name)
    file.save(save_path)
    media_url = f'/static/uploads/{unique_name}'

    msg = Message(
        sender_id=current_user.id,
        receiver_id=receiver_id,
        text=None,
        media_url=media_url,
        media_type=media_type
    )
    db.session.add(msg)
    db.session.commit()

    msg_data = msg.to_dict()
    socketio.emit('new_message', msg_data, room=f'user_{receiver_id}')
    socketio.emit('new_message', msg_data, room=f'user_{current_user.id}')

    return jsonify({'success': True, 'message': msg_data})


# ─── API Routes ──────────────────────────────────────────────────────────────

@app.route('/api/users/search')
@login_required
def search_users():
    q = request.args.get('q', '').strip()
    if len(q) < 1:
        return jsonify([])
    users = User.query.filter(
        User.username.ilike(f'%{q}%'),
        User.id != current_user.id
    ).limit(10).all()
    result = []
    for u in users:
        is_friend = current_user.is_friend(u)
        pending = FriendRequest.query.filter_by(
            sender_id=current_user.id, receiver_id=u.id, status='pending').first()
        result.append({
            **u.to_dict(),
            'is_friend': is_friend,
            'request_sent': pending is not None
        })
    return jsonify(result)

@app.route('/api/friends')
@login_required
def get_friends():
    friends = current_user.get_friends()
    result = []
    for f in friends:
        unread = Message.query.filter_by(
            sender_id=f.id, receiver_id=current_user.id, is_read=False).count()
        last_msg = Message.query.filter(
            ((Message.sender_id == current_user.id) & (Message.receiver_id == f.id)) |
            ((Message.sender_id == f.id) & (Message.receiver_id == current_user.id))
        ).order_by(Message.timestamp.desc()).first()
        result.append({
            **f.to_dict(),
            'unread': unread,
            'last_message': last_msg.preview_text() if last_msg else '',
            'last_time': last_msg.timestamp.strftime('%H:%M') if last_msg else ''
        })
    result.sort(key=lambda x: x['last_time'], reverse=True)
    return jsonify(result)

@app.route('/api/friend_requests')
@login_required
def get_friend_requests():
    requests_list = FriendRequest.query.filter_by(
        receiver_id=current_user.id, status='pending').all()
    result = []
    for r in requests_list:
        result.append({'id': r.id, 'sender': r.sender.to_dict()})
    return jsonify(result)

@app.route('/api/friend_request/send', methods=['POST'])
@login_required
def send_friend_request():
    data = request.get_json()
    receiver_id = data.get('user_id')
    receiver = User.query.get(receiver_id)
    if not receiver:
        return jsonify({'error': 'Пользователь не найден'}), 404
    if current_user.is_friend(receiver):
        return jsonify({'error': 'Уже в друзьях'}), 400
    existing = FriendRequest.query.filter_by(
        sender_id=current_user.id, receiver_id=receiver_id, status='pending').first()
    if existing:
        return jsonify({'error': 'Запрос уже отправлен'}), 400

    fr = FriendRequest(sender_id=current_user.id, receiver_id=receiver_id)
    db.session.add(fr)
    db.session.commit()
    socketio.emit('friend_request', {'id': fr.id, 'sender': current_user.to_dict()},
                  room=f'user_{receiver_id}')
    return jsonify({'success': True})

@app.route('/api/friend_request/accept', methods=['POST'])
@login_required
def accept_friend_request():
    data = request.get_json()
    req_id = data.get('request_id')
    fr = FriendRequest.query.get(req_id)
    if not fr or fr.receiver_id != current_user.id:
        return jsonify({'error': 'Запрос не найден'}), 404
    fr.status = 'accepted'
    sender = User.query.get(fr.sender_id)
    current_user.friends.append(sender)
    sender.friends.append(current_user)
    db.session.commit()
    socketio.emit('friend_accepted', {'friend': current_user.to_dict()},
                  room=f'user_{sender.id}')
    return jsonify({'success': True, 'friend': sender.to_dict()})

@app.route('/api/friend_request/decline', methods=['POST'])
@login_required
def decline_friend_request():
    data = request.get_json()
    req_id = data.get('request_id')
    fr = FriendRequest.query.get(req_id)
    if not fr or fr.receiver_id != current_user.id:
        return jsonify({'error': 'Запрос не найден'}), 404
    fr.status = 'declined'
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/messages/<int:friend_id>')
@login_required
def get_messages(friend_id):
    friend = User.query.get(friend_id)
    if not friend or not current_user.is_friend(friend):
        return jsonify({'error': 'Нет доступа'}), 403
    Message.query.filter_by(
        sender_id=friend_id, receiver_id=current_user.id, is_read=False
    ).update({'is_read': True})
    db.session.commit()
    messages = Message.query.filter(
        ((Message.sender_id == current_user.id) & (Message.receiver_id == friend_id)) |
        ((Message.sender_id == friend_id) & (Message.receiver_id == current_user.id))
    ).order_by(Message.timestamp.asc()).all()
    return jsonify([m.to_dict() for m in messages])

@app.route('/api/me')
@login_required
def get_me():
    return jsonify(current_user.to_dict())


# ─── Socket.IO Events ────────────────────────────────────────────────────────

@socketio.on('connect')
def on_connect():
    if current_user.is_authenticated:
        join_room(f'user_{current_user.id}')

@socketio.on('disconnect')
def on_disconnect():
    if current_user.is_authenticated:
        leave_room(f'user_{current_user.id}')

@socketio.on('send_message')
def handle_message(data):
    if not current_user.is_authenticated:
        return
    receiver_id = data.get('receiver_id')
    text = data.get('text', '').strip()
    if not text or not receiver_id:
        return
    receiver = User.query.get(receiver_id)
    if not receiver or not current_user.is_friend(receiver):
        return
    msg = Message(sender_id=current_user.id, receiver_id=receiver_id, text=text)
    db.session.add(msg)
    db.session.commit()
    msg_data = msg.to_dict()
    emit('new_message', msg_data, room=f'user_{receiver_id}')
    emit('new_message', msg_data, room=f'user_{current_user.id}')

@socketio.on('typing')
def handle_typing(data):
    if not current_user.is_authenticated:
        return
    receiver_id = data.get('receiver_id')
    emit('typing', {'sender_id': current_user.id, 'username': current_user.username},
         room=f'user_{receiver_id}')

@socketio.on('stop_typing')
def handle_stop_typing(data):
    if not current_user.is_authenticated:
        return
    receiver_id = data.get('receiver_id')
    emit('stop_typing', {'sender_id': current_user.id}, room=f'user_{receiver_id}')


# ─── Init ─────────────────────────────────────────────────────────────────────

with app.app_context():
    db.create_all()

application = app

if __name__ == '__main__':
    socketio.run(application, host='0.0.0.0', port=5000)
