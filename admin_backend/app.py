"""Owner API and its independent frontend. Customer chat is a separate service."""
import csv
import io
import json
import logging
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

import config
from business_settings import BusinessSettings, get_settings
from catalog_store import catalog_paths, current_manifest, invalidate
from . import auth, catalogs, store

app = FastAPI(title='Metro Mobiles owner', docs_url=None, redoc_url=None, openapi_url=None)
logger = logging.getLogger(__name__)
_frontend = Path(__file__).resolve().parents[1] / 'admin_frontend'
_publish_lock = Lock()


@app.middleware('http')
async def headers(request, call_next):
    length = request.headers.get('content-length', '0')
    if length.isdigit() and int(length) > 2200000:
        return Response('Upload is too large (maximum 2 MB).', status_code=413)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'same-origin'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    return response


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Login(Input):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


class Upload(Input):
    kind: Literal['csv', 'text']
    content: str = Field(min_length=1, max_length=2000000)


class Identifier(Input):
    draft_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class VisitStatus(Input):
    status: Literal['visit_scheduled', 'visited', 'cancelled']


@contextmanager
def publishing():
    if config.DATA_STORE == 'firestore':
        from cloud_store import SessionBusy, session_lease
        try:
            with session_lease('admin_catalog_publish'):
                yield
        except SessionBusy:
            raise HTTPException(409, 'Another publication is running. Try again shortly.') from None
    else:
        if not _publish_lock.acquire(blocking=False):
            raise HTTPException(409, 'Another publication is running.')
        try:
            yield
        finally:
            _publish_lock.release()


@app.post('/api/admin/login')
def login(item: Login, request: Request, response: Response):
    return auth.login(item.username, item.password, request, response)


@app.get('/api/admin/session')
def session(user=Depends(auth.require_admin)):
    return {'username': user['username'], 'csrf': user['csrf'], 'storage': config.DATA_STORE}


@app.post('/api/admin/logout')
def logout(response: Response, user=Depends(auth.require_admin)):
    store.write('sessions', user['identifier'], None)
    response.delete_cookie(auth.COOKIE, path='/api/admin')
    return {'ok': True}


@app.get('/api/admin/catalog')
def catalog(user=Depends(auth.require_admin)):
    rows = catalogs.current_rows()
    return dict(catalogs.preview(rows, get_settings(), rows), version=current_manifest().get('version', 'local-default'))


@app.post('/api/admin/catalog/preview')
def preview(item: Upload, user=Depends(auth.require_admin)):
    try:
        rows = catalogs.source_rows(item.content, item.kind)
        return catalogs.create_draft(rows, get_settings(), user['username'])
    except (ValueError, csv.Error) as error:
        raise HTTPException(422, str(error)[:300]) from None
    except Exception as error:
        logger.error('Catalog preview failed: %s', type(error).__name__)
        raise HTTPException(503, 'Catalog processing failed. The active catalog was not changed.') from None


@app.post('/api/admin/settings/preview')
def settings_preview(item: BusinessSettings, user=Depends(auth.require_admin)):
    try:
        return catalogs.create_draft(catalogs.current_rows(), item.model_dump(mode='json'), user['username'], source='settings')
    except ValueError as error:
        raise HTTPException(422, str(error)[:300]) from None


@app.get('/api/admin/settings')
def settings(user=Depends(auth.require_admin)):
    return get_settings()


@app.post('/api/admin/catalog/publish')
def publish(item: Identifier, user=Depends(auth.require_admin)):
    try:
        with publishing():
            return catalogs.publish(item.draft_id, user['username'])
    except ValueError as error:
        raise HTTPException(409, str(error)[:300]) from None
    except HTTPException:
        raise
    except Exception as error:
        logger.error('Catalog publication failed: %s', type(error).__name__)
        raise HTTPException(503, 'Publication could not be confirmed. Refresh the active catalog before retrying.') from None


@app.get('/api/admin/versions')
def versions(user=Depends(auth.require_admin)):
    return store.list_documents('versions')


@app.post('/api/admin/versions/{version}/activate')
def activate(version: str, user=Depends(auth.require_admin)):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', version):
        raise HTTPException(422, 'Invalid version.')
    manifest = store.read('versions', version)
    if not manifest:
        raise HTTPException(404, 'Version not found.')
    with publishing():
        if config.DATA_STORE == 'firestore':
            pointer = catalogs.bucket().blob('catalogs/current.json')
            pointer.reload()
            pointer.upload_from_string(json.dumps(manifest), content_type='application/json', if_generation_match=pointer.generation)
        else:
            store.atomic_json(store.root() / 'catalogs' / 'current.json', manifest)
        store.write('activity', uuid4().hex, {'timestamp': datetime.now(timezone.utc).isoformat(),
            'username': user['username'], 'action': 'Restored catalog version', 'version': version})
        invalidate()
    return {'version': version}


def customer_records():
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        return [dict(d.to_dict(), customer_id=d.id) for d in database().collection('customers').order_by('timestamp', direction='DESCENDING').limit(1000).stream()]
    result = []
    for path in Path(config.NEW_CUSTOMERS_DIR).glob('*.json'):
        result.append(json.loads(path.read_text()))
    return sorted(result, key=lambda d: d.get('timestamp', ''), reverse=True)[:1000]


@app.get('/api/admin/visits')
def visits(user=Depends(auth.require_admin)):
    return {'visits': customer_records(), 'limit': 1000}


@app.get('/api/admin/visits/export')
def export(user=Depends(auth.require_admin)):
    columns = ['customer_id', 'name', 'address', 'timestamp', 'scheduled_visit_at', 'interested_company', 'interested_model', 'communication_language', 'status']
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for record in customer_records():
        values = [str(record.get(key, '')) for key in columns]
        writer.writerow(["'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value for value in values])
    return Response('\ufeff' + buffer.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="metro-visits.csv"'})


@app.post('/api/admin/visits/{identifier}')
def update_visit(identifier: str, item: VisitStatus, user=Depends(auth.require_admin)):
    if not re.fullmatch(r'[a-f0-9]{32}', identifier):
        raise HTTPException(422, 'Invalid visit.')
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        from google.api_core.exceptions import NotFound
        try:
            database().collection('customers').document(identifier).update({'status': item.status})
        except NotFound:
            raise HTTPException(404, 'Visit not found.') from None
    else:
        for path in Path(config.NEW_CUSTOMERS_DIR).glob('*.json'):
            record = json.loads(path.read_text())
            if record.get('customer_id') == identifier:
                record['status'] = item.status
                store.atomic_json(path, record)
                break
        else:
            raise HTTPException(404, 'Visit not found.')
    store.write('activity', uuid4().hex, {'timestamp': datetime.now(timezone.utc).isoformat(),
        'username': user['username'], 'action': 'Visit marked ' + item.status, 'visit_id': identifier})
    return {'status': item.status}


@app.get('/api/admin/activity')
def activity(user=Depends(auth.require_admin)):
    return store.list_documents('activity', 50)


@app.get('/api/health')
def health():
    return {'status': 'ok', 'service': 'metro-owner'}


@app.get('/')
def index():
    return RedirectResponse('/showmemore')


@app.get('/showmemore')
@app.get('/showmemore/')
def owner_page():
    return FileResponse(_frontend / 'index.html')


app.mount('/assets', StaticFiles(directory=_frontend), name='admin-assets')
