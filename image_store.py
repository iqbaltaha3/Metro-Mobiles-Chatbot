"""Persistent product-photo cache. Only approved, content-addressed assets are public."""
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import config
from cloud_store import SessionBusy


def digest(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()


def _valid_id(key):
    if not isinstance(key, str) or not re.fullmatch(r'[a-f0-9]{64}', key):
        raise ValueError('Invalid image reference.')


def read(collection, key):
    _valid_id(key)
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        doc = database().collection('product_image_' + collection).document(key).get()
        return doc.to_dict() if doc.exists else None
    path = Path(config.IMAGE_CACHE_DIR) / collection / (key + '.json')
    return json.loads(path.read_text()) if path.exists() else None


def write(collection, key, value):
    _valid_id(key)
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        database().collection('product_image_' + collection).document(key).set(value)
        return
    directory = Path(config.IMAGE_CACHE_DIR) / collection
    directory.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, 'w') as file:
            json.dump(value, file, ensure_ascii=False)
        os.replace(filename, directory / (key + '.json'))
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


@contextmanager
def lease(key):
    _valid_id(key)
    if config.DATA_STORE == 'firestore':
        from cloud_store import session_lease
        with session_lease('product_image_' + key):
            yield
        return
    import fcntl
    directory = Path(config.IMAGE_CACHE_DIR) / 'locks'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / key).open('a') as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SessionBusy('Image lookup is already running.') from None
        yield


@lru_cache(maxsize=1)
def bucket():
    from google.cloud import storage
    from gcp_credentials import credentials
    if not config.CATALOG_BUCKET:
        raise ValueError('CATALOG_BUCKET must be configured for the cloud photo cache.')
    return storage.Client(project=config.GCP_PROJECT, credentials=credentials()).bucket(config.CATALOG_BUCKET)


def cache_bytes(data, mime_type, width, height, image_url):
    with lease(digest('asset:' + digest(data))):
        return _cache_bytes(data, mime_type, width, height, image_url)


def _cache_bytes(data, mime_type, width, height, image_url):
    """Cache original bytes once, privately, before visual approval."""
    key = digest(data)
    metadata = read('assets', key)
    if metadata is None:
        metadata = {'id': key, 'mime_type': mime_type, 'width': width, 'height': height,
                    'size': len(data), 'approved': False, 'blob': 'product-images/' + key}
        if config.DATA_STORE == 'firestore':
            from google.api_core.exceptions import PreconditionFailed
            try:
                bucket().blob(metadata['blob']).upload_from_string(data, content_type=mime_type, if_generation_match=0)
            except PreconditionFailed:
                pass  # Immutable content hash already exists; never overwrite it.
        else:
            directory = Path(config.IMAGE_CACHE_DIR) / 'bytes'
            directory.mkdir(parents=True, exist_ok=True)
            fd, filename = tempfile.mkstemp(dir=directory)
            try:
                with os.fdopen(fd, 'wb') as file:
                    file.write(data)
                os.replace(filename, directory / key)
            finally:
                if os.path.exists(filename):
                    os.unlink(filename)
        write('assets', key, metadata)
    write('urls', digest(image_url), {'asset_id': key})
    return metadata


def load_bytes(key, approved_only=True):
    metadata = read('assets', key)
    if not metadata or (approved_only and not metadata.get('approved')):
        raise FileNotFoundError('Product photo unavailable.')
    if config.DATA_STORE == 'firestore':
        data = bucket().blob(metadata['blob']).download_as_bytes()
    else:
        data = (Path(config.IMAGE_CACHE_DIR) / 'bytes' / key).read_bytes()
    if len(data) > config.IMAGE_MAX_BYTES or digest(data) != key:
        raise ValueError('Cached photo failed its integrity check.')
    return data, metadata


def approve(key):
    metadata = read('assets', key)
    if not metadata:
        raise ValueError('Unknown product photo.')
    write('assets', key, dict(metadata, approved=True))


def public_image(record):
    """Expose a stable cached image path and retailer attribution, never storage details."""
    phone = record['variant']
    label = f'{phone["company"]} {phone["model"]} · {phone["ram"]}GB RAM / {phone["storage"]}GB'
    if record.get('colour'):
        label += ' · ' + record['colour']
    return {'id': record['asset_id'], 'url': '/api/images/' + record['asset_id'], 'label': label,
            'alt': label + ' — product photo', 'source_url': record['source_url'], 'retailer': record['retailer']}


def reply_images(state, text):
    """Only media attached to this exact completed assistant reply can be delivered."""
    messages = state.get('messages', [])
    if not messages or messages[-1].get('role') != 'model':
        return []
    last = messages[-1]
    visible = ''.join(part.get('text', '') for part in last.get('parts', []) if not part.get('thought')).strip()
    return last.get('images', []) if visible == text else []
