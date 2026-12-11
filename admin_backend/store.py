"""Private owner documents, in Firestore or an atomic local JSON store."""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

import config

_lock = RLock()


def root():
    return Path(config.OUTPUT_FILE).parent / 'admin'


@contextmanager
def local_data():
    import fcntl
    root().mkdir(parents=True, exist_ok=True)
    with _lock, (root() / 'data.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = root() / 'data.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        yield data
        atomic_json(path, data)


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as file:
            json.dump(data, file, ensure_ascii=False)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read(collection, identifier):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        doc = database().collection('admin_' + collection).document(identifier).get()
        return doc.to_dict() if doc.exists else None
    with local_data() as data:
        return data.get(collection, {}).get(identifier)


def write(collection, identifier, value):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        ref = database().collection('admin_' + collection).document(identifier)
        if value is None:
            ref.delete()
        else:
            ref.set(value)
    else:
        with local_data() as data:
            values = data.setdefault(collection, {})
            if value is None:
                values.pop(identifier, None)
            else:
                values[identifier] = value


def list_documents(collection, limit=30):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        return [doc.to_dict() for doc in database().collection('admin_' + collection).order_by('timestamp', direction='DESCENDING').limit(limit).stream()]
    with local_data() as data:
        return sorted(data.get(collection, {}).values(), key=lambda d: d.get('timestamp', ''), reverse=True)[:limit]
