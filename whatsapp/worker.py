"""Process one ordered inbox event, then send paced reply chunks with retry markers."""
import logging
import math
import time

import config
import llm
from agent_io import use_interaction
from agent_state import load_state, save_state
from image_store import reply_images
from . import sender, store, tasks, visits
from .messages import STOP, START, command, format_reply, inside_window

logger = logging.getLogger(__name__)
TERMINAL = {'done', 'failed', 'expired', 'opted_out', 'delivery_uncertain'}


class RetryLater(Exception):
    pass


def language(event, session_id):
    if command(event['text']) == 'band karo':
        return 'hinglish'
    history = load_state(config.AGENT_STATE_FILE, session_id).get('messages', [])
    if event['text'] and command(event['text']) not in STOP | START:
        history = history + [{'role': 'user', 'parts': [{'text': event['text']}]}]
    return llm._conversation_language(history)


def clear_form(contact_id, session_id):
    store.write('flows', contact_id, None)
    state = load_state(config.AGENT_STATE_FILE, session_id)
    visits.close_pending(state, 'declined')
    save_state(config.AGENT_STATE_FILE, session_id, state)


def generate_reply(event, contact, session_id):
    cmd = command(event['text'])
    hi = language(event, session_id) == 'hinglish'
    if cmd in STOP:
        clear_form(event['contact_id'], session_id)
        return ('Mainne WhatsApp replies band kar diye hain. Dobara shuru karne ke liye START likhiye.' if hi else
            "I've stopped WhatsApp replies. Send START if you'd like to chat again.")
    if cmd in START:
        store.patch_contact(event['contact_id'], opted_out=False)
        return ('Main phir se aapki help ke liye ready hoon. Aapko kaunsa phone chahiye?' if hi else
            "I'm ready to help again. What phone are you looking for?")
    if event['kind'] != 'text':
        if event['kind'] == 'too_long':
            return 'Please apna message chhote parts mein bhejiye.' if hi else 'Please send your message in smaller parts.'
        return 'Main abhi text messages mein help kar sakta hoon. Please apna sawaal ya address type kijiye.' if hi else 'I can help with text messages for now. Please type your question or address.'
    answer = visits.respond(event['contact_id'], event, session_id)
    if answer is not None:
        return answer
    with use_interaction(visits.WhatsAppInteraction()):
        answer = llm.reply(event['text'], session_id=session_id, event_id=event['id'])
    state = load_state(config.AGENT_STATE_FILE, session_id)
    pending = state.get('pending_visit')
    if pending and pending.get('channel') == 'whatsapp':
        previous = store.read('flows', event['contact_id'])
        if not previous or previous['request_id'] != pending['request_id']:
            store.write('flows', event['contact_id'], dict(pending, step='consent'))
    return answer


def ingest(events):
    for event in events:
        status = store.accept(event)
        if status not in TERMINAL:
            tasks.enqueue({'kind': 'process', 'event_id': event['id']}, 'wa-event-' + event['id'])


def process(key):
    event = store.read('messages', key)
    if event is None or event['status'] in TERMINAL:
        return
    contact_id = event['contact_id']
    with store.lease(contact_id):
        event = store.read('messages', key)
        if event['status'] in TERMINAL:
            return
        contact = store.read('contacts', contact_id)
        if not contact.get('pending_keys') or contact['pending_keys'][0] != key:
            raise RetryLater('An earlier customer message is still being processed.')
        if not inside_window(contact):
            store.finish(key, 'expired', 'Customer service window closed; no free-form send attempted.')
            return
        cmd = command(event['text'])
        resume_allowed = cmd in START and contact.get('stop_key') not in contact.get('pending_keys', [])
        if contact.get('opted_out') and cmd not in STOP and not resume_allowed:
            store.finish(key, 'opted_out')
            return
        session_id = 'wa_' + contact_id
        if 'chunks' not in event:
            text = generate_reply(event, contact, session_id)
            state = load_state(config.AGENT_STATE_FILE, session_id)
            images = reply_images(state, text) if state.get('last_channel_event') == event['id'] else []
            chunks = format_reply(text)
            outbox = [{'type': 'text', 'text': part} for part in chunks]
            source_label = 'Tasveer' if language(event, session_id) == 'hinglish' else 'Photo'
            outbox.extend({'type': 'image', 'image_id': image['id'],
                'caption': (image['label'] + '\n' + source_label + ': ' + image['retailer'])[:1024]} for image in images)
            event = store.update_message(key, chunks=chunks, outbox=outbox, chunk_index=0, delivery_state='ready',
                allow_opted_out=cmd in STOP)
        if event.get('delivery_state') == 'sending':
            # The previous worker may have stopped after Meta accepted the request.
            # Do not automatically duplicate an unconfirmed send.
            logger.error('WhatsApp delivery outcome is uncertain for event %s', key)
            store.finish(key, 'delivery_uncertain', 'Unconfirmed previous send; manual review required.')
            return
        index = event['chunk_index']
        # Continue old in-flight text-only events without resetting their send position.
        outbox = event.get('outbox', [{'type': 'text', 'text': part} for part in event['chunks']])
        if index >= len(outbox):
            store.finish(key)
            return
        contact = store.read('contacts', contact_id)
        if not inside_window(contact) or (contact.get('opted_out') and not event.get('allow_opted_out')):
            store.finish(key, 'expired' if not inside_window(contact) else 'opted_out')
            return
        # Space chunks and successive replies to the same customer by at least six seconds.
        wait = max(0, math.ceil(contact.get('last_sent_at', 0) + 6 - time.time()))
        if wait:
            raise RetryLater('Customer send pacing is active.')
        store.update_message(key, delivery_state='sending')
        try:
            item = outbox[index]
            message_id = (sender.send_image(event['sender'], item['image_id'], item['caption'])
                if item['type'] == 'image' else sender.send_text(event['sender'], item['text']))
        except sender.Rejected as error:
            store.update_message(key, delivery_state='ready')
            if error.retryable:
                raise RetryLater('Meta temporarily rejected delivery.') from None
            logger.error('WhatsApp send rejected for event %s: %s', key, error)
            store.finish(key, 'failed', str(error))
            return
        except sender.Uncertain:
            logger.error('WhatsApp delivery outcome is uncertain for event %s', key)
            store.finish(key, 'delivery_uncertain', 'Network outcome unknown; automatic resend suppressed.')
            return
        sent = event.get('sent_message_ids', []) + [message_id]
        store.patch_contact(contact_id, last_sent_at=time.time())
        store.update_message(key, chunk_index=index + 1, sent_message_ids=sent, delivery_state='ready')
        if index + 1 < len(outbox):
            tasks.enqueue({'kind': 'process', 'event_id': key}, f'wa-send-{key}-{index+1}', delay=6)
        else:
            store.finish(key)
