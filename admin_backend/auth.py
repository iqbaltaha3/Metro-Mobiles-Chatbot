"""Owner password authentication and revocable, server-side sessions."""
import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from dotenv import dotenv_values
from fastapi import HTTPException, Request
from . import store

COOKIE = 'metro_admin'
SESSION_SECONDS = 8 * 60 * 60


def setting(key):
    return os.getenv(key) or dotenv_values(__import__('config').BASE_DIR / '.env').get(key, '')


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return f'scrypt${salt}${digest}'


def configured():
    return bool(setting('ADMIN_USERNAME') and setting('ADMIN_PASSWORD_HASH'))


def check_origin(request: Request):
    origin = request.headers.get('origin')
    # The independent owner frontend and its API intentionally share one origin.
    from urllib.parse import urlsplit
    if origin and urlsplit(origin).netloc != request.headers.get('host'):
        raise HTTPException(403, 'Origin not allowed.')


def require_admin(request: Request):
    if not configured():
        raise HTTPException(503, 'Owner login is not configured. Run python scripts/setup_admin.py on the server.')
    token = request.cookies.get(COOKIE, '')
    if len(token) != 64:
        raise HTTPException(401, 'Please sign in.')
    identifier = hashlib.sha256(token.encode()).hexdigest()
    session = store.read('sessions', identifier)
    if not session or session['expires_at'] < time.time() or session['username'] != setting('ADMIN_USERNAME'):
        raise HTTPException(401, 'Please sign in again.')
    # Changing the configured password invalidates all previous sessions.
    fingerprint = hashlib.sha256(setting('ADMIN_PASSWORD_HASH').encode()).hexdigest()
    if not hmac.compare_digest(session['password_version'], fingerprint):
        raise HTTPException(401, 'Please sign in again.')
    if request.method not in ('GET', 'HEAD'):
        check_origin(request)
        if not hmac.compare_digest(request.headers.get('x-admin-csrf', ''), session['csrf']):
            raise HTTPException(403, 'Refresh the page and try again.')
    return dict(session, identifier=identifier)


def login(username, password, request, response):
    check_origin(request)
    if not configured():
        raise HTTPException(503, 'Owner login is not configured. Run python scripts/setup_admin.py on the server.')
    # A global account limit avoids relying on spoofable forwarded IP headers.
    # Cloud mode uses a transaction so attempts are limited across instances.
    now = time.time()
    def consume(previous):
        recent = [t for t in (previous or {}).get('attempts', []) if t > now - 300]
        if len(recent) >= 8:
            raise HTTPException(429, 'Too many sign-in attempts. Try again in five minutes.')
        return {'attempts': recent + [now]}
    import config
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        from google.cloud import firestore
        ref = database().collection('admin_limits').document('login')
        @firestore.transactional
        def limit(transaction):
            snapshot = ref.get(transaction=transaction)
            transaction.set(ref, consume(snapshot.to_dict() if snapshot.exists else None))
        limit(database().transaction())
    else:
        with store.local_data() as data:
            data.setdefault('limits', {})['login'] = consume(data.get('limits', {}).get('login'))
    stored = setting('ADMIN_PASSWORD_HASH')
    try:
        scheme, salt, _ = stored.split('$')
        matches = scheme == 'scrypt' and hmac.compare_digest(password_hash(password, salt), stored)
    except (ValueError, TypeError):
        matches = False
    if not hmac.compare_digest(username.encode(), setting('ADMIN_USERNAME').encode()) or not matches:
        raise HTTPException(401, 'Incorrect ID or password.')
    token = secrets.token_hex(32)
    session = {'username': username, 'csrf': secrets.token_hex(32), 'expires_at': now + SESSION_SECONDS,
               'password_version': hashlib.sha256(stored.encode()).hexdigest(),
               'expires': datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)}
    # ISO values also work with the local JSON implementation.
    session['expires'] = session['expires'].isoformat()
    store.write('sessions', hashlib.sha256(token.encode()).hexdigest(), session)
    secure = request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https'
    response.set_cookie(COOKIE, token, httponly=True, secure=secure, samesite='strict',
                        path='/api/admin', max_age=SESSION_SECONDS)
    return {'username': username, 'csrf': session['csrf']}
