"""Private WhatsApp inbox, delivery progress and visit fields, separate from LLM memory."""
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import config
from cloud_store import SessionBusy
from .messages import STOP, command

_guard = threading.RLock()
_leases = {}


@contextmanager
def local_data():
    import fcntl
    directory = Path(config.OUTPUT_FILE).parent / 'whatsapp'
    directory.mkdir(parents=True, exist_ok=True)
    with _guard, (directory / 'store.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / 'store.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        yield data
        fd, name = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, 'w') as file:
                json.dump(data, file, ensure_ascii=False)
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)


def read(collection, key):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        snapshot = database().collection('wa_' + collection).document(key).get()
        return snapshot.to_dict() if snapshot.exists else None
    with local_data() as data:
        return data.get(collection, {}).get(key)


def write(collection, key, value):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        ref = database().collection('wa_' + collection).document(key)
        if value is None:
            ref.delete()
        else:
            ref.set(value)
    else:
        with local_data() as data:
            if value is None:
                data.setdefault(collection, {}).pop(key, None)
            else:
                data.setdefault(collection, {})[key] = value


def update_message(key, **values):
    previous = read('messages', key)
    if previous is None:
        raise ValueError('Unknown WhatsApp event.')
    previous.update(values)
    write('messages', key, previous)
    return previous


def _atomic(event, operation):
    key, contact_id = event['id'], event['contact_id']
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        from google.cloud import firestore
        contact_ref = database().collection('wa_contacts').document(contact_id)
        event_ref = database().collection('wa_messages').document(key)
        @firestore.transactional
        def transact(transaction):
            contact = contact_ref.get(transaction=transaction)
            message = event_ref.get(transaction=transaction)
            result, next_contact, next_message = operation(contact.to_dict() if contact.exists else {}, message.to_dict() if message.exists else None)
            if next_contact is not None:
                transaction.set(contact_ref, next_contact)
            if next_message is not None:
                transaction.set(event_ref, next_message)
            return result
        return transact(database().transaction())
    with local_data() as data:
        result, contact, message = operation(data.get('contacts', {}).get(contact_id, {}), data.get('messages', {}).get(key))
        if contact is not None:
            data.setdefault('contacts', {})[contact_id] = contact
        if message is not None:
            data.setdefault('messages', {})[key] = message
        return result


def accept(event):
    def operation(contact, previous):
        if previous:
            return previous['status'], None, None
        pending = contact.get('pending_keys', [])
        if len(pending) >= 100:
            raise ValueError('Contact inbox is full; retry later.')
        contact.update(sender=event['sender'], last_customer_message_at=max(contact.get('last_customer_message_at', 0), event['timestamp']),
                       pending_keys=pending + [event['id']])
        if command(event['text']) in STOP:
            contact['opted_out'] = True
            contact['stop_key'] = event['id']
        message = dict(event, status='pending')
        return 'pending', contact, message
    return _atomic(event, operation)


def finish(key, status='done', reason=''):
    event = read('messages', key)
    def operation(contact, current):
        current.update(status=status, reason=reason)
        contact['pending_keys'] = [value for value in contact.get('pending_keys', []) if value != key]
        return None, contact, current
    _atomic(event, operation)


@contextmanager
def lease(contact_id):
    if config.DATA_STORE == 'firestore':
        from cloud_store import session_lease
        with session_lease('wa_' + contact_id):
            yield
        return
    with _guard:
        lock = _leases.setdefault(contact_id, threading.Lock())
    if not lock.acquire(blocking=False):
        raise SessionBusy('A WhatsApp request is already running.')
    try:
        yield
    finally:
        lock.release()


def patch_contact(contact_id, **values):
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        database().collection('wa_contacts').document(contact_id).set(values, merge=True)
    else:
        with local_data() as data:
            data.setdefault('contacts', {}).setdefault(contact_id, {}).update(values)
