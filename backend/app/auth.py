import hashlib
import hmac
import secrets
import time
from fastapi import Depends, HTTPException, Request, Response
from . import db
from .config import settings

COOKIE = 'tingxu_session'


def hash_password(password):
    salt = secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return f'scrypt${salt}${value}'


def check_password(password, stored):
    _, salt, expected = stored.split('$')
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(expected, actual)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def find_user(token):
    if not token:
        return None
    return db.one('SELECT u.id,u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?', (token_hash(token), time.time()))


def current_user(request: Request):
    user = find_user(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, '请先登录后再继续。')
    return user


def new_session(user, response: Response):
    token = secrets.token_urlsafe(48)
    ttl = settings().session_days * 86400
    db.execute('INSERT INTO sessions VALUES (?,?,?)', (token_hash(token), user['id'], time.time() + ttl))
    response.set_cookie(COOKIE, token, max_age=ttl, httponly=True, secure=settings().cookie_secure, samesite='lax', path='/')


def rate_limit(request: Request):
    # The container is only reachable through the trusted Nginx gateway in production.
    key = request.client.host if request.client else 'unknown'
    now = time.time()
    with db.connect() as conn:
        conn.execute('INSERT INTO auth_attempts(key,count,reset_at) VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=CASE WHEN reset_at<? THEN 1 ELSE count+1 END, reset_at=CASE WHEN reset_at<? THEN ? ELSE reset_at END', (key, now + 900, now, now, now + 900))
        count = conn.execute('SELECT count FROM auth_attempts WHERE key=?', (key,)).fetchone()[0]
    if count > 30:
        raise HTTPException(429, '登录或注册过于频繁，请 15 分钟后再试。')
