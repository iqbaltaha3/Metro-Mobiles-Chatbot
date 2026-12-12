"""Retailer provenance, private validation, persistent reuse and channel image attachments."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

import agent_tools
import config
import image_store
import llm
import product_images
from agent_state import load_state
from backend.app import app
from test_agent_memory import answer, call
from whatsapp import sender


PHONE = dict(company='Samsung', model='Galaxy M17', ram='6', storage='128', network='5G', colour='')
QUOTE = 'Samsung Galaxy M17 5G (Sapphire Black, 128 GB) (6 GB RAM)'
PHOTO_URL = 'https://rukminim2.flixcart.com/image/1500/1500/phone.jpeg'
PAGE = dict(url='https://www.flipkart.com/samsung-galaxy-m17/p/itm12345', title=QUOTE,
    text=QUOTE + '\nProduct specifications', images=[PHOTO_URL], retailer='Flipkart')


class ImageToolTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(); self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        p = patch.multiple(config, DATA_STORE='local', IMAGE_CACHE_DIR=root / 'photos', AGENT_STATE_FILE=root / 'state.json')
        p.start(); self.addCleanup(p.stop)
        p = patch.object(agent_tools, '_tavily_api_key', return_value='not-a-real-key')
        p.start(); self.addCleanup(p.stop)
        p = patch.object(llm, 'get_access_token', return_value='dummy')
        p.start(); self.addCleanup(p.stop)
        p = patch.object(product_images, 'retailer_pages', side_effect=lambda phone, name, domain, key: [PAGE] if domain == 'flipkart.com' else [])
        self.pages = p.start(); self.addCleanup(p.stop)
        buffer = io.BytesIO(); Image.new('RGB', (300, 400), '#aabbee').save(buffer, 'JPEG')
        self.data = buffer.getvalue()
        p = patch.object(product_images, 'download_image', return_value=(self.data, 'image/jpeg', 300, 400))
        self.download = p.start(); self.addCleanup(p.stop)
        p = patch.object(product_images, 'verify_photo', return_value={'identity_quote': QUOTE, 'colour': 'Sapphire Black'})
        self.verify = p.start(); self.addCleanup(p.stop)
        self.client = TestClient(app)
        self.client.get('/api/session')

    def test_repeat_fetch_reuses_persistent_cache_across_company_aliases(self):
        first = agent_tools.fetch_image(**PHONE)
        second = agent_tools.fetch_image(**dict(PHONE, company='SAMSUNG MOBILE'))
        self.assertEqual(first['status'], 'ready')
        self.assertTrue(second['cache_hit'])
        self.assertEqual(first['image'], second['image'])
        self.assertEqual(self.pages.call_count, 2)  # One lookup of each retailer, first request only.
        self.download.assert_called_once(); self.verify.assert_called_once()
        self.assertTrue((config.IMAGE_CACHE_DIR / 'bytes' / first['image']['id']).exists())
        self.assertTrue(list((config.IMAGE_CACHE_DIR / 'queries').glob('*.json')))

    def test_downloaded_file_is_private_until_approved_and_served_unchanged(self):
        meta = image_store.cache_bytes(self.data, 'image/jpeg', 300, 400, PHOTO_URL)
        path = '/api/images/' + meta['id']
        self.assertEqual(self.client.get(path).status_code, 404)
        image_store.approve(meta['id'])
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, self.data)
        self.assertEqual(response.headers['content-type'], 'image/jpeg')
        self.assertEqual(response.headers['x-content-type-options'], 'nosniff')
        self.assertIn('immutable', response.headers['cache-control'])
        self.assertEqual(self.client.head(path).headers['content-length'], str(len(self.data)))
        self.assertEqual(self.client.get('/api/images/not-an-image-id').status_code, 404)

    def test_failed_validation_never_exposes_photo_and_is_not_repeated_immediately(self):
        self.verify.return_value = None
        first = agent_tools.fetch_image(**PHONE)
        second = agent_tools.fetch_image(**PHONE)
        self.assertEqual(first['status'], 'unavailable'); self.assertTrue(second['cache_hit'])
        self.download.assert_called_once()
        self.assertEqual(self.client.get('/api/images/' + image_store.digest(self.data)).status_code, 404)
        # Another variant can reuse privately cached bytes, while still needing its own validation.
        agent_tools.fetch_image(**dict(PHONE, ram='8'))
        self.download.assert_called_once()

    def test_invalid_variant_and_untrusted_hosts_do_not_fetch(self):
        self.assertIn('error', agent_tools.fetch_image(**dict(PHONE, ram='6+6')))
        self.pages.assert_not_called()
        for url in ('http://m.media-amazon.com/phone.jpg', 'https://evil.example/phone.jpg',
                    'https://m.media-amazon.com.evil.example/phone.jpg', 'https://user@m.media-amazon.com/phone.jpg'):
            self.assertFalse(product_images.image_url_allowed(url))
        self.assertFalse(product_images.retailer_url('https://www.amazon.in/s?k=phone', 'amazon.in'))
        self.assertFalse(product_images.retailer_url('https://www.flipkart.com/search?q=phone', 'flipkart.com'))
        self.assertFalse(product_images.retailer_url('https://evil.example/p/itm12345', 'flipkart.com'))

    def test_candidate_filter_skips_navigation_and_tiny_images(self):
        photo = 'https://m.media-amazon.com/images/I/71Phone._AC_SL1000_.jpg'
        urls = ['https://m.media-amazon.com/images/G/31/nav.png',
            'https://m.media-amazon.com/images/I/21Thumb._SL75_.jpg', photo]
        self.assertEqual(product_images.photo_candidates(urls, 'amazon.in'), [photo])

    def test_tavily_uses_only_extracted_images_from_direct_product_pages(self):
        implementation = RETAILER_PAGES
        with patch.object(agent_tools, '_tavily', side_effect=[
            {'results': [{'url': PAGE['url'], 'title': QUOTE}], 'images': ['https://evil.example/global.jpg']},
            {'results': [{'url': PAGE['url'], 'raw_content': QUOTE, 'images': [PHOTO_URL]}]}]) as tavily:
            pages = implementation(PHONE, 'Flipkart', 'flipkart.com', 'key')
        self.assertEqual(pages[0]['images'], [PHOTO_URL])
        self.assertTrue(tavily.call_args_list[1].args[1]['include_images'])

    def test_download_decodes_actual_images_and_rejects_html_and_redirects(self):
        with patch.object(product_images.urllib.request, 'build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.url = PHOTO_URL; response.headers = {'Content-Length': str(len(self.data))}
            response.read.return_value = self.data
            data, mime, width, height = DOWNLOAD_IMAGE(PHOTO_URL)
            self.assertEqual((data, mime, width, height), (self.data, 'image/jpeg', 300, 400))
            response.read.return_value = b'<html>not an image</html>'
            with self.assertRaises(OSError): DOWNLOAD_IMAGE(PHOTO_URL)
        with self.assertRaises(ValueError):
            product_images.SafeImageRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.example/image.jpg')

    def test_visual_verifier_requires_literal_identity_evidence(self):
        implementation = VERIFY_PHOTO
        decisions = dict(listing_matches=True, photo_matches=True, identity_quote=QUOTE, colour='Sapphire Black')
        def result(decision): return {'parts': [{'text': json.dumps(decision)}]}
        with patch.object(llm, 'get_access_token', return_value='dummy'), patch.object(llm, '_generate', return_value=result(decisions)) as model:
            self.assertIsNotNone(implementation(PHONE, PAGE, self.data, 'image/jpeg'))
            self.assertIn('inlineData', str(model.call_args.args[0]['contents']))
            self.assertIsNone(implementation(dict(PHONE, ram='8'), PAGE, self.data, 'image/jpeg'))
            self.assertIsNone(implementation(dict(PHONE, model='Galaxy M17e'), PAGE, self.data, 'image/jpeg'))
            self.assertIsNone(implementation(dict(PHONE, network='4G'), PAGE, self.data, 'image/jpeg'))
            model.return_value = result(dict(decisions, identity_quote='An invented quote containing 6 GB RAM and 128 GB storage'))
            self.assertIsNone(implementation(PHONE, PAGE, self.data, 'image/jpeg'))
            model.return_value = result(dict(decisions, photo_matches=False))
            self.assertIsNone(implementation(PHONE, PAGE, self.data, 'image/jpeg'))

    def test_web_chat_restores_photo_but_does_not_repeat_it_on_next_turn(self):
        photo = agent_tools.fetch_image(**PHONE)['image']
        outputs = iter([call('fetch_image', **PHONE), answer('Here is the selected phone. You can see it at Metro Mobile.')])
        with patch.object(llm, 'get_available_companies', return_value=['Samsung']), \
                patch.object(llm, '_generate', side_effect=lambda payload, token: next(outputs)):
            response = self.client.post('/api/chat', json={'message': 'Show me Samsung Galaxy M17 6/128 5G'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['images'], [photo])
        restored = self.client.get('/api/session').json()
        self.assertEqual(restored['messages'][-1]['images'], [photo])
        def follow_up(payload, token):
            self.assertTrue(all('images' not in message for message in payload['contents']))
            return answer('It has 6GB physical RAM and 128GB internal storage.')
        with patch.object(llm, 'get_available_companies', return_value=['Samsung']), patch.object(llm, '_generate', side_effect=follow_up):
            response = self.client.post('/api/chat', json={'message': 'What was its RAM?'})
        self.assertEqual(response.json()['images'], [])
        self.download.assert_called_once()

    def test_whatsapp_sender_uses_cached_image_endpoint(self):
        options = MagicMock(base_url='https://backend.example', access_token='dummy', phone_number_id='1234567890', graph_version='v27.0')
        with patch.object(sender, 'settings', return_value=options), patch.object(sender.urllib.request, 'urlopen') as send:
            send.return_value.__enter__.return_value.read.return_value = b'{"messages":[{"id":"sent.image"}]}'
            self.assertEqual(sender.send_image('919999999999', 'a' * 64, 'Samsung photo'), 'sent.image')
            body = json.loads(send.call_args.args[0].data)
        self.assertEqual(body['type'], 'image')
        self.assertEqual(body['image']['link'], 'https://backend.example/api/images/' + 'a' * 64)


RETAILER_PAGES = product_images.retailer_pages
VERIFY_PHOTO = product_images.verify_photo
DOWNLOAD_IMAGE = product_images.download_image


if __name__ == '__main__':
    unittest.main()
