"""WhatsApp webhook security, durable retries and private in-chat visit collection."""
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

import config
import llm
import agent_tools
from backend.app import app
from agent_state import load_state
from whatsapp import messages, router, sender, store, worker
from whatsapp.settings import Settings

OPTIONS = Settings(True, 'not-a-real-token', '1234567890', 'test-app-secret', 'test-verify-token', 'v27.0', 'https://backend.test', 'worker@test-project.iam.gserviceaccount.com', 'queue', 'asia-south1')


def notification(text='Hello', identifier='wamid.1', phone='1234567890', kind='text'):
    return {'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {
        'metadata': {'phone_number_id': phone}, 'messages': [{'id': identifier, 'from': '919999999999',
        'timestamp': str(int(time.time())), 'type': kind, 'text': {'body': text}}]}}]}]}


class WhatsAppTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        p = patch.multiple(config, DATA_STORE='local', OUTPUT_FILE=root / 'catalog',
            AGENT_STATE_FILE=root / 'agent.json', NEW_CUSTOMERS_DIR=root / 'customers')
        p.start(); self.addCleanup(p.stop)
        for target, value in [('whatsapp.router.settings', OPTIONS), ('whatsapp.sender.settings', OPTIONS)]:
            p = patch(target, return_value=value); p.start(); self.addCleanup(p.stop)
        p = patch('whatsapp.tasks.enqueue'); self.enqueue = p.start(); self.addCleanup(p.stop)
        p = patch('whatsapp.sender.send_text', return_value='sent.test'); self.send = p.start(); self.addCleanup(p.stop)
        p = patch.object(llm, 'get_access_token', return_value='dummy'); p.start(); self.addCleanup(p.stop)
        p = patch.object(llm, 'get_available_companies', return_value=['SAMSUNG MOBILE']); p.start(); self.addCleanup(p.stop)
        self.client = TestClient(app)
        self.counter = 0

    def event(self, text, timestamp=None):
        self.counter += 1
        data = notification(text, identifier='wamid.' + str(self.counter))
        event = messages.incoming_messages(data, OPTIONS.phone_number_id, time.time())[0]
        if timestamp is not None:
            event['timestamp'] = timestamp
        return event

    def turn(self, text):
        event = self.event(text)
        previous = store.read('contacts', event['contact_id'])
        if previous:
            store.patch_contact(event['contact_id'], last_sent_at=0)
        worker.ingest([event]); worker.process(event['id'])
        return event

    def signed_post(self, data, signature=None):
        raw = json.dumps(data).encode()
        signature = signature or 'sha256=' + hmac.new(OPTIONS.app_secret.encode(), raw, hashlib.sha256).hexdigest()
        return self.client.post('/webhook', content=raw, headers={'Content-Type': 'application/json', 'X-Hub-Signature-256': signature})

    def test_verification_and_signature(self):
        q = {'hub.mode': 'subscribe', 'hub.verify_token': OPTIONS.verify_token, 'hub.challenge': '1234'}
        self.assertEqual(self.client.get('/webhook', params=q).text, '1234')
        q['hub.verify_token'] = 'wrong'
        self.assertEqual(self.client.get('/webhook', params=q).status_code, 403)
        self.assertEqual(self.signed_post(notification(), 'sha256=wrong').status_code, 403)
        self.enqueue.assert_not_called()

    def test_webhook_queues_without_running_agent_and_ignores_receipts(self):
        with patch.object(llm, 'reply') as model:
            self.assertEqual(self.signed_post(notification()).status_code, 200)
            first_name = self.enqueue.call_args.args[1]
            self.assertEqual(self.signed_post(notification()).status_code, 200)
            self.assertEqual(self.enqueue.call_args.args[1], first_name)
            model.assert_not_called()
        self.assertEqual(self.enqueue.call_args.args[0]['kind'], 'ingest')
        calls = self.enqueue.call_count
        self.assertEqual(self.signed_post(notification(phone='99999999')).status_code, 200)
        receipt = {'object': 'whatsapp_business_account', 'entry': [{'changes': [{'field': 'messages', 'value': {'statuses': [{'id': 'sent.test'}]}}]}]}
        self.assertEqual(self.signed_post(receipt).status_code, 200)
        self.assertEqual(self.enqueue.call_count, calls)

    def test_task_requires_allowed_google_identity(self):
        item = {'kind': 'process', 'event_id': 'a' * 64}
        self.assertEqual(self.client.post('/internal/whatsapp/tasks', json=item).status_code, 401)
        with patch('google.oauth2.id_token.verify_oauth2_token', return_value={'email': 'attacker@test', 'email_verified': True}):
            self.assertEqual(self.client.post('/internal/whatsapp/tasks', json=item, headers={'Authorization': 'Bearer dummy'}).status_code, 403)
        with patch('google.oauth2.id_token.verify_oauth2_token', return_value={'email': OPTIONS.task_account, 'email_verified': True}):
            self.assertEqual(self.client.post('/internal/whatsapp/tasks', json=item, headers={'Authorization': 'Bearer dummy'}).status_code, 200)

    def test_duplicate_inbox_and_task_only_generate_and_send_once(self):
        event = self.event('Hello')
        with patch.object(llm, 'reply', return_value='Hello! I can help.') as model:
            worker.ingest([event, event]); worker.process(event['id']); worker.process(event['id'])
            model.assert_called_once()
        self.send.assert_called_once()
        self.assertEqual(store.read('contacts', event['contact_id'])['pending_keys'], [])

    def test_flow_is_whatsapp_only_and_address_never_enters_agent_state(self):
        def generate(payload, token):
            self.assertIn('WhatsApp', str(payload['systemInstruction']))
            return {'role': 'model', 'parts': [{'functionCall': {'name': 'collect_visit_form', 'args': {'company': 'Samsung', 'model': 'F70e 4/128', 'language': 'english'}}}]}
        with patch.object(llm, '_generate', side_effect=generate) as model:
            first = self.turn('main Samsung F70e mein interested hoon')
            self.assertIn('haan', self.send.call_args.args[1].lower())
            self.turn('haan'); self.assertIn('naam', self.send.call_args.args[1].lower())
            self.turn('Test Customer'); self.assertIn('address', self.send.call_args.args[1].lower())
            self.turn('PRIVATE WHATSAPP ADDRESS')
            self.assertIn('PRIVATE WHATSAPP ADDRESS', self.send.call_args.args[1])
            last = self.turn('haan')
            self.assertIn('schedule', self.send.call_args.args[1])
            self.assertEqual(model.call_count, 1)
        state = load_state(config.AGENT_STATE_FILE, 'wa_' + first['contact_id'])
        self.assertNotIn('PRIVATE WHATSAPP ADDRESS', json.dumps(state))
        self.assertIsNone(state['pending_visit'])
        records = list(config.NEW_CUSTOMERS_DIR.glob('*.json'))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text())
        self.assertEqual(record['address'], 'PRIVATE WHATSAPP ADDRESS')
        self.assertEqual(record['source'], 'whatsapp')
        self.assertEqual(record['communication_language'], 'hinglish')
        calls = self.send.call_count; worker.process(last['id'])
        self.assertEqual(self.send.call_count, calls)

    def test_cancel_form_does_not_save_customer(self):
        content = {'role': 'model', 'parts': [{'functionCall': {'name': 'collect_visit_form', 'args': {'company': 'Samsung', 'model': 'F70e'}}}]}
        with patch.object(llm, '_generate', return_value=content):
            event = self.turn('I want to buy Samsung F70e')
            self.turn('no')
        self.assertFalse(config.NEW_CUSTOMERS_DIR.exists())
        self.assertIsNone(store.read('flows', event['contact_id']))

    def test_window_and_ordering(self):
        expired = self.event('Old message', int(time.time()) - 86401)
        worker.ingest([expired]); worker.process(expired['id'])
        self.send.assert_not_called()
        self.assertEqual(store.read('messages', expired['id'])['status'], 'expired')
        first, second = self.event('one'), self.event('two')
        worker.ingest([first, second])
        with self.assertRaises(worker.RetryLater): worker.process(second['id'])

    def test_stop_and_start(self):
        with patch.object(llm, 'reply', return_value='A phone suggestion.') as model:
            first = self.turn('STOP')
            self.assertTrue(store.read('contacts', first['contact_id'])['opted_out'])
            self.turn('Tell me about a phone')
            model.assert_not_called()
            self.turn('START')
            self.assertFalse(store.read('contacts', first['contact_id'])['opted_out'])
            self.turn('Samsung price?'); model.assert_called_once()

    def test_retryable_delivery_uses_prepared_reply(self):
        event = self.event('Samsung price?')
        worker.ingest([event])
        self.send.side_effect = [sender.Rejected(429, True), 'sent.ok']
        with patch.object(llm, 'reply', return_value='The selling price is 100.') as model:
            with self.assertRaises(worker.RetryLater): worker.process(event['id'])
            worker.process(event['id']); self.assertEqual(model.call_count, 1)
        self.assertEqual(store.read('messages', event['id'])['status'], 'done')

    def test_stop_keeps_previous_hinglish_language(self):
        content = {'role': 'model', 'parts': [{'text': 'Main aapki help kar sakta hoon.'}]}
        with patch.object(llm, '_generate', return_value=content):
            self.turn('mujhe Samsung phone chahiye')
            self.turn('STOP')
        self.assertIn('Mainne', self.send.call_args.args[1])

    def test_hinglish_stop_command_without_history(self):
        self.turn('band karo')
        self.assertIn('Mainne', self.send.call_args.args[1])

    def test_every_chunk_is_delivered_without_repeating_inference(self):
        event = self.event('Show all phones')
        answer = '\n\n'.join('Phone ' + str(i) + ' costs ₹12345.' for i in range(400))
        with patch.object(llm, 'reply', return_value=answer) as model:
            worker.ingest([event])
            worker.process(event['id'])
            while store.read('messages', event['id'])['status'] != 'done':
                store.patch_contact(event['contact_id'], last_sent_at=0)
                worker.process(event['id'])
            model.assert_called_once()
        self.assertEqual([call.args[1] for call in self.send.call_args_list], messages.format_reply(answer))

    def photo_turn(self):
        photo = {'id': 'a' * 64, 'url': '/api/images/' + 'a' * 64,
            'label': 'Samsung M17 6/128', 'retailer': 'Flipkart', 'source_url': 'https://www.flipkart.com/phone/p/itm12345'}
        outputs = iter([
            {'role': 'model', 'parts': [{'functionCall': {'name': 'fetch_image', 'args': {
                'company': 'Samsung', 'model': 'Galaxy M17', 'ram': '6', 'storage': '128', 'network': '5G'}}}]},
            {'role': 'model', 'parts': [{'text': 'Yeh phone ki tasveer hai. Metro Mobile par aakar ise dekh lijiye.'}]}])
        with patch.object(agent_tools, 'fetch_image', return_value={'status': 'ready', 'image': photo}) as fetch, \
                patch.object(llm, '_generate', side_effect=lambda payload, token: next(outputs)):
            event = self.turn('mujhe Samsung M17 6/128 5G ki photo dikhao')
            fetch.assert_called_once()
        return event

    def test_photo_delivery_is_paced_and_retries_without_refetching(self):
        event = self.photo_turn()
        self.assertEqual(store.read('messages', event['id'])['chunk_index'], 1)
        with patch.object(sender, 'send_image', side_effect=[sender.Rejected(429, True), 'sent.image']) as image, \
                patch.object(llm, 'reply') as model:
            with self.assertRaises(worker.RetryLater): worker.process(event['id'])  # Six-second pacing.
            image.assert_not_called()
            store.patch_contact(event['contact_id'], last_sent_at=0)
            with self.assertRaises(worker.RetryLater): worker.process(event['id'])  # Meta rate limit.
            worker.process(event['id']); worker.process(event['id'])
            self.assertEqual(image.call_count, 2)
            self.assertIn('Tasveer: Flipkart', image.call_args.args[2])
            model.assert_not_called()
        self.assertEqual(store.read('messages', event['id'])['status'], 'done')

    def test_stop_suppresses_photo_already_queued_after_text(self):
        event = self.photo_turn()
        worker.ingest([self.event('STOP')])
        with patch.object(sender, 'send_image') as image:
            worker.process(event['id'])
            image.assert_not_called()
        self.assertEqual(store.read('messages', event['id'])['status'], 'opted_out')

    def test_enqueue_failure_requests_meta_retry(self):
        self.enqueue.side_effect = RuntimeError('queue unavailable')
        self.assertEqual(self.signed_post(notification()).status_code, 503)

    def test_ambiguous_delivery_is_not_blindly_duplicated(self):
        self.send.side_effect = sender.Uncertain('unknown')
        event = self.event('Hello')
        with patch.object(llm, 'reply', return_value='Hello!'):
            worker.ingest([event]); worker.process(event['id']); worker.process(event['id'])
        self.send.assert_called_once()
        self.assertEqual(store.read('messages', event['id'])['status'], 'delivery_uncertain')

    def test_chunking_preserves_every_option(self):
        text = '\n\n'.join('Phone ' + str(i) + ' is available at ₹12345.' for i in range(400))
        chunks = messages.format_reply(text)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(len(part) <= 3500 for part in chunks))
        self.assertEqual(' '.join(text.split()), ' '.join(' '.join(chunks).split()))

    def test_reply_retry_marker_prevents_repeated_inference(self):
        content = {'role': 'model', 'parts': [{'text': 'Hello from Metro Mobile.'}]}
        with patch.object(llm, '_generate', return_value=content) as model:
            first = llm.reply('Hi', 'wa-test', event_id='one')
            second = llm.reply('Hi', 'wa-test', event_id='one')
        self.assertEqual(first, second)
        self.assertEqual(model.call_count, 1)


if __name__ == '__main__':
    unittest.main()
