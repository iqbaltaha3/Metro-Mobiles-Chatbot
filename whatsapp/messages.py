"""Verified inbound normalization and plain-text WhatsApp output."""
import hashlib
import re
from datetime import datetime, timezone

STOP = {'stop', 'unsubscribe', 'stop messages', 'band karo'}
START = {'start', 'subscribe', 'resume'}
YES = {'yes', 'y', 'haan', 'han', 'ha', 'ji', 'okay', 'ok', 'sure', 'bilkul', 'theek', 'confirm'}
NO = {'no', 'n', 'nahi', 'nahin', 'cancel', 'not now', 'abhi nahi'}


def command(text):
    return text.strip().casefold().strip('.!? ')


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def incoming_messages(data, phone_number_id, received_at):
    result = []
    if data.get('object') != 'whatsapp_business_account':
        return result
    for entry in data.get('entry', []):
        for change in entry.get('changes', []):
            value = change.get('value', {})
            if change.get('field') != 'messages' or value.get('metadata', {}).get('phone_number_id') != phone_number_id:
                continue
            for message in value.get('messages', []):
                sender, identifier = message.get('from', ''), message.get('id', '')
                if not re.fullmatch(r'[0-9]{5,20}', sender) or not isinstance(identifier, str) or not 1 <= len(identifier) <= 512:
                    continue
                try:
                    timestamp = min(int(message['timestamp']), int(received_at))
                except (TypeError, ValueError, KeyError):
                    continue
                if timestamp < 0:
                    continue
                text = message.get('text', {}).get('body', '') if message.get('type') == 'text' else ''
                if not isinstance(text, str):
                    continue
                kind = message.get('type', 'unsupported')
                if len(text) > 8000:
                    kind, text = 'too_long', ''
                key = digest(phone_number_id + ':' + identifier)
                contact = digest(phone_number_id + ':' + sender)
                result.append({'id': key, 'message_id': identifier, 'contact_id': contact, 'sender': sender,
                    'timestamp': timestamp, 'kind': kind, 'text': text})
    return result


def format_reply(text, limit=3500):
    """Preserve all matches, split at paragraph/word boundaries, never drop rows."""
    text = re.sub(r'!\[([^\]]*)\]\((https?://[^\s)]+)\)', r'\1: \2', text)
    text = re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)', r'\1: \2', text)
    text = re.sub(r'^\s{0,3}#{1,6}\s+', '', text, flags=re.M)
    text = re.sub(r'\*\*(.*?)\*\*', r'*\1*', text, flags=re.S).strip()
    chunks = []
    while len(text) > limit:
        cut = max(text.rfind('\n\n', 0, limit + 1), text.rfind('\n', 0, limit + 1))
        if cut < limit // 3:
            cut = text.rfind(' ', 0, limit + 1)
        if cut <= 0:
            cut = limit
        chunks.append(text[:cut].strip())
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def inside_window(contact, now=None):
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    return now - contact.get('last_customer_message_at', 0) < 24 * 60 * 60
