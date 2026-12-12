"""Text-only outbound sender. Graph errors never include access tokens in logs."""
import json
import re
import urllib.error
import urllib.request
from .settings import settings


class Rejected(Exception):
    def __init__(self, code, retryable=False):
        super().__init__('Meta rejected the message (code ' + str(code) + ').')
        self.retryable = retryable


class Uncertain(Exception):
    """A request may have reached Meta; blindly repeating it could duplicate a reply."""


def send_text(recipient, text):
    options = settings()
    if not re.fullmatch(r'[0-9]{5,20}', recipient) or not re.fullmatch(r'[0-9]{5,32}', options.phone_number_id):
        raise ValueError('Invalid WhatsApp recipient or Phone Number ID.')
    if not re.fullmatch(r'v[0-9]+\.0', options.graph_version):
        raise ValueError('Invalid Graph API version.')
    if not text or len(text) > 4096:
        raise ValueError('Invalid WhatsApp text size.')
    request = urllib.request.Request(
        'https://graph.facebook.com/' + options.graph_version + '/' + options.phone_number_id + '/messages',
        data=json.dumps({'messaging_product': 'whatsapp', 'recipient_type': 'individual',
            'to': recipient, 'type': 'text', 'text': {'preview_url': False, 'body': text}}).encode(),
        headers={'Authorization': 'Bearer ' + options.access_token, 'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
        identifier = result.get('messages', [{}])[0].get('id')
        if not identifier:
            raise Uncertain('Meta accepted a request without a message reference.')
        return identifier
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        raise Rejected(status, status == 429 or status >= 500) from None
    except (OSError, ValueError, KeyError, IndexError) as error:
        raise Uncertain('Message delivery could not be confirmed.') from None
