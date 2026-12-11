"""Create a local owner login. Secrets stay in .env and ignored output, never Git."""
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dotenv import dotenv_values, set_key
from admin_backend.auth import password_hash

root = Path(__file__).resolve().parents[1]
env = root / '.env'
values = dotenv_values(env)
if values.get('ADMIN_USERNAME') and values.get('ADMIN_PASSWORD_HASH'):
    raise SystemExit('Owner login already exists. Its password hash was not changed.')
path = root / 'output' / 'admin_credentials.txt'
if path.exists():
    raise SystemExit('A private credential file already exists. Move it before creating a replacement login.')
username = 'owner'
password = secrets.token_urlsafe(24)
set_key(env, 'ADMIN_USERNAME', username)
set_key(env, 'ADMIN_PASSWORD_HASH', password_hash(password))
os.chmod(env, 0o600)
path.parent.mkdir(parents=True, exist_ok=True)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as file:
    file.write('Metro Mobiles owner login\nURL: http://127.0.0.1:8010/showmemore\nID: ' + username + '\nPassword: ' + password + '\n\nKeep this file private. It is excluded from Git.\n')
print('Owner login created. Read output/admin_credentials.txt for the ID and password.')
