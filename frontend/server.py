"""Small standalone server for the customer frontend; no agent or cloud credentials."""
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
FILES = {'/': 'index.html', '/index.html': 'index.html', '/app.js': 'app.js', '/config.js': 'config.js', '/styles.css': 'styles.css'}

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/health':
            body = json.dumps({'status': 'ok', 'service': 'metro-customer-web'}).encode()
            content_type = 'application/json'
        elif path in FILES:
            file = ROOT / FILES[path]
            body = file.read_bytes()
            content_type = (mimetypes.guess_type(file.name)[0] or 'text/plain') + '; charset=utf-8'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' https://metro-mobile-api-915050457198.asia-south1.run.app; img-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    do_HEAD = do_GET

if __name__ == '__main__':
    ThreadingHTTPServer(('0.0.0.0', int(os.getenv('PORT', '8080'))), Handler).serve_forever()
