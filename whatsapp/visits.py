"""Name/address collection inside WhatsApp, kept outside agent conversation context."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from uuid import uuid4

import config
import llm
from agent_io import use_interaction
from agent_state import load_state, save_state
from agent_tools import collect_visit_form
from business_settings import get_settings
from . import store
from .messages import YES, NO, command


class WhatsAppInteraction:
    channel_instruction = (
        'The customer is chatting inside WhatsApp. Replies use plain text with optional verified photo attachments from fetch_image. '
        'The channel sends successful image results as WhatsApp photo messages automatically; do not print image paths. '
        'The visit tool starts a conversation asking consent, name and address, then confirmation. '
        'Do not send a browser form or website link for booking, and do not ask for private form fields '
        'as tool arguments. Do not mention a CLI, webpage, terminal or files. Keep the existing '
        'English/Hinglish, first-person, selling-price and store-visit rules.')

    def tool_started(self, name):
        pass

    def tool_completed(self, name, result):
        pass

    def collect_visit(self, company, model, language, suggested_at):
        return {'pending': {'request_id': uuid4().hex, 'company': company, 'model': model,
            'language': language, 'channel': 'whatsapp', 'suggested_visit_at': suggested_at,
            'delay_minutes': get_settings()['visit_delay_minutes'],
            'expires_at': (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()}}

    def pending_visit_prompt(self, pending):
        when = datetime.fromisoformat(pending['suggested_visit_at']).astimezone(ZoneInfo(config.STORE_TIMEZONE)).strftime('%d %b, %I:%M %p IST')
        minutes = pending['delay_minutes']
        if pending['language'] == 'hinglish':
            return (f'Aap Metro Mobile par {minutes} minutes baad, lagbhag {when}, aaiye aur amazing in-store offers explore kijiye. '
                'Main aapki visit ke liye isi WhatsApp chat mein aapka naam aur address save kar sakta hoon. '
                'Kya aap visit schedule karna chahenge? Haan ya nahi likhiye. Koi payment zaroori nahi hai.')
        return (f'I invite you to Metro Mobile after {minutes} minutes, around {when}, to explore amazing in-store offers. '
            'I can save your name and address here in WhatsApp to schedule your visit. '
            'Would you like to continue? Reply yes or no. No payment is needed.')


class CompletedVisit(WhatsAppInteraction):
    def __init__(self, flow, sender):
        self.flow, self.sender = flow, sender

    def collect_visit(self, company, model, language, suggested_at):
        return {'consent': True, 'name': self.flow['name'], 'address': self.flow['address'],
                '_visit_id': self.flow['request_id'], 'channel': 'whatsapp', 'phone_number': self.sender}


def question(flow):
    hi = flow['language'] == 'hinglish'
    if flow['step'] == 'consent':
        return WhatsAppInteraction().pending_visit_prompt(flow)
    if flow['step'] == 'name':
        return 'Aapka poora naam kya hai? Cancel karne ke liye cancel likhiye.' if hi else 'What is your full name? You can type cancel at any time.'
    if flow['step'] == 'address':
        return 'Please apna address text mein bhejiye. Cancel karne ke liye cancel likhiye.' if hi else 'Please send your address as a text message. You can type cancel at any time.'
    delay = get_settings()['visit_delay_minutes']
    if hi:
        return (f'Please details confirm kijiye:\nNaam: {flow["name"]}\nAddress: {flow["address"]}\n'
            f'Main confirmation ke {delay} minutes baad aapki visit schedule karunga. Confirm karne ke liye haan, ya cancel karne ke liye nahi likhiye.')
    return (f'Please confirm your details:\nName: {flow["name"]}\nAddress: {flow["address"]}\n'
        f'I will schedule your visit {delay} minutes after confirmation. Reply yes to confirm or no to cancel.')


def close_pending(state, status):
    state['pending_visit'] = None
    for entry in state.get('tool_memory', {}).values():
        if entry.get('result', {}).get('status') == 'awaiting_form':
            entry['result'] = {'status': status, 'form_saved': False}


def remember_completion(session_id, event_id, text, result=None, flow=None):
    state = load_state(config.AGENT_STATE_FILE, session_id)
    close_pending(state, 'closed')
    hi = (flow or {}).get('language') == 'hinglish'
    marker = 'Visit form submit ya cancel kar diya hai.' if hi else 'Visit form submitted or declined through WhatsApp.'
    state.setdefault('messages', []).extend([
        {'role': 'user', 'parts': [{'text': marker}]}, {'role': 'model', 'parts': [{'text': text}]}])
    if result and flow:
        args = {key: flow[key] for key in ('company', 'model', 'language')}
        key = json.dumps(['collect_visit_form', args], sort_keys=True)
        state.setdefault('tool_memory', {})[key] = {'name': 'collect_visit_form', 'arguments': args,
            'result': result, 'saved_at': datetime.now(timezone.utc).isoformat(), 'revision': None}
    state['last_channel_event'] = event_id
    state['last_channel_reply'] = text  # Completion/decline text never includes the private address.
    save_state(config.AGENT_STATE_FILE, session_id, state)


def respond(contact_id, event, session_id):
    """Return None for normal agent chat, or a deterministic in-WhatsApp form reply."""
    flow = store.read('flows', contact_id)
    state = load_state(config.AGENT_STATE_FILE, session_id)
    if state.get('last_channel_event') == event['id']:
        return state['last_channel_reply']
    if not flow:
        return None
    if flow.get('last_event') == event['id']:
        return flow['last_reply']
    if datetime.fromisoformat(flow['expires_at']) < datetime.now(timezone.utc):
        store.write('flows', contact_id, None)
        close_pending(state, 'expired')
        save_state(config.AGENT_STATE_FILE, session_id, state)
        return None
    text, cmd = event['text'].strip(), command(event['text'])
    if cmd in {'english', 'reply in english', 'hinglish', 'reply in hinglish'}:
        flow['language'] = 'hinglish' if 'hinglish' in cmd else 'english'
        reply = question(flow)
        flow.update(last_event=event['id'], last_reply=reply)
        store.write('flows', contact_id, flow)
        return reply
    hi = flow['language'] == 'hinglish'
    if cmd in NO:
        reply = 'Koi baat nahi. Aap phir bhi Metro Mobile par offers explore karne aa sakte hain.' if hi else "No problem. You're still welcome to visit Metro Mobile and explore the offers."
        result = {'status': 'declined', 'form_saved': False}
        remember_completion(session_id, event['id'], reply, result, flow)
        store.write('flows', contact_id, None)
        return reply
    if flow['step'] == 'consent':
        if cmd in YES:
            flow['step'] = 'name'
        else:
            return question(flow)
    elif flow['step'] == 'name':
        if not text or len(text) > 150:
            return 'Please naam 150 characters ke andar bhejiye.' if hi else 'Please send a name within 150 characters.'
        flow.update(name=text, step='address')
    elif flow['step'] == 'address':
        if not text or len(text) > 1000:
            return 'Please address 1,000 characters ke andar bhejiye.' if hi else 'Please send an address within 1,000 characters.'
        flow.update(address=text, step='confirm')
    elif flow['step'] == 'confirm':
        if cmd not in YES:
            return question(flow)
        with use_interaction(CompletedVisit(flow, event['sender'])):
            result = collect_visit_form(flow['company'], flow['model'], flow['language'])
        if not result.get('form_saved'):
            raise ValueError('Visit could not be saved; retry the task.')
        when = datetime.fromisoformat(result['scheduled_visit_at']).astimezone(ZoneInfo(config.STORE_TIMEZONE)).strftime('%d %b, %I:%M %p IST')
        reply = (f'Thank you! Mainne aapki Metro Mobile visit {when} ke liye schedule kar di hai. Aapse milkar mujhe khushi hogi. Store par aaiye aur amazing offers explore kijiye!'
            if hi else f"Thank you! I've scheduled your Metro Mobile visit for {when}. I look forward to seeing you and helping you explore amazing in-store offers.")
        remember_completion(session_id, event['id'], reply, result, flow)
        store.write('flows', contact_id, None)
        return reply
    reply = question(flow)
    flow.update(last_event=event['id'], last_reply=reply)
    store.write('flows', contact_id, flow)
    return reply
