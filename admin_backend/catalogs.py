"""Stage, review and publish immutable catalogs without importing a chat frontend."""
import csv
import hashlib
import importlib.util
import io
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import config
from business_settings import BusinessSettings, calculated_columns, get_settings
from catalog_store import catalog_paths, current_manifest, invalidate
from . import store

COLUMNS = ['company', 'model name', 'ram', 'storage', 'price', 'accessories if included']
OUTPUT_COLUMNS = COLUMNS + ['discounted price', 'category']
MAX_ROWS = 10000


def updater():
    spec = importlib.util.spec_from_file_location('catalog_update', Path(__file__).resolve().parents[1] / '01-catalog_update.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def source_rows(content, kind):
    if kind == 'text':
        import llm
        return updater().extract_rows(content, config.MODEL, llm.get_access_token(), config.TIMEOUT)
    reader = csv.DictReader(io.StringIO(content.lstrip('\ufeff')), strict=True)
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or not set(COLUMNS).issubset(reader.fieldnames):
        raise ValueError('CSV must contain: ' + ', '.join(COLUMNS))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COLUMNS)
    count = 0
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError('CSV contains an incomplete or malformed row.')
        writer.writerow([row[key] for key in COLUMNS])
        count += 1
        if count > MAX_ROWS:
            raise ValueError('Catalog is limited to 10,000 rows.')
    return updater().validate_csv(buffer.getvalue())


def current_rows():
    path, _ = catalog_paths()
    if not path.exists():
        return []
    return source_rows(path.read_text(encoding='utf-8-sig'), 'csv')


def revision():
    path, _ = catalog_paths()
    return hashlib.sha256(path.read_bytes() + str(current_manifest().get('version', '')).encode()).hexdigest() if path.exists() else 'empty'


def output_rows(rows, settings):
    return [row + list(calculated_columns(row[4], settings)) for row in rows]


def csv_text(rows):
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(OUTPUT_COLUMNS)
    writer.writerows(rows)
    return buffer.getvalue()


def preview(rows, settings, previous):
    def key(row):
        return tuple(row[:4]) + (row[5],)
    old = Counter(tuple(row) for row in previous)
    new = Counter(tuple(row) for row in rows)
    old_keys, new_keys = {key(row) for row in previous}, {key(row) for row in rows}
    missing = sum(any(not value for value in row[:5]) for row in rows)
    return {'row_count': len(rows), 'company_count': len({row[0] for row in rows if row[0]}),
        'missing_fields': missing, 'added': len(new_keys - old_keys), 'removed': len(old_keys - new_keys),
        'changed_rows': sum((new - old).values()),
        'columns': OUTPUT_COLUMNS, 'rows': output_rows(rows, settings),
        'settings': settings}


def create_draft(rows, settings, username, source='upload'):
    settings = BusinessSettings.model_validate(settings).model_dump(mode='json')
    if not rows or len(rows) > MAX_ROWS:
        raise ValueError('Catalog needs between 1 and 10,000 rows.')
    previous = current_rows()
    identifier = uuid4().hex
    # Avoid Firestore document limits: store draft rows as CSV in private object storage.
    draft = {'id': identifier, 'timestamp': datetime.now(timezone.utc).isoformat(),
        'base_revision': revision(), 'base_version': current_manifest().get('version'), 'settings': settings, 'username': username, 'source': source,
        'row_count': len(rows), 'status': 'draft'}
    content = csv_text(output_rows(rows, settings))
    if config.DATA_STORE == 'firestore':
        bucket().blob(f'admin/drafts/{identifier}.csv').upload_from_string(content, content_type='text/csv')
    else:
        path = store.root() / 'drafts' / (identifier + '.csv')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    store.write('drafts', identifier, draft)
    return dict(preview(rows, settings, previous), draft_id=identifier)


def bucket():
    from google.cloud import storage
    from gcp_credentials import credentials
    name = config.CATALOG_BUCKET or config.GCP_PROJECT + '-metro-mobile-catalog'
    return storage.Client(project=config.GCP_PROJECT, credentials=credentials()).bucket(name)


def publish(identifier, username):
    draft = store.read('drafts', identifier)
    if not draft or draft['status'] != 'draft':
        raise ValueError('Draft is missing or already published. Create a new preview.')
    age = datetime.now(timezone.utc) - datetime.fromisoformat(draft['timestamp'])
    if age.total_seconds() > 86400:
        raise ValueError('Draft expired. Create a new preview.')
    invalidate()
    if revision() != draft['base_revision']:
        raise ValueError('The active catalog changed. Create a new preview before publishing.')
    if config.DATA_STORE == 'firestore':
        target_bucket = bucket()
        pointer = target_bucket.blob('catalogs/current.json')
        try:
            pointer.reload()
            generation = pointer.generation
            active = json.loads(pointer.download_as_text(if_generation_match=generation))
            if active.get('version') != draft.get('base_version'):
                raise ValueError('The active catalog changed. Create a new preview.')
        except __import__('google.api_core.exceptions', fromlist=['NotFound']).NotFound:
            generation = 0
        content = target_bucket.blob(f'admin/drafts/{identifier}.csv').download_as_text()
    else:
        content = (store.root() / 'drafts' / (identifier + '.csv')).read_text()
    previous = current_manifest()
    if previous.get('version'):
        store.write('versions', previous['version'], dict(previous, timestamp=previous.get('published_at', datetime.now(timezone.utc).isoformat())))
    rows = source_rows(content, 'csv')
    calculated = output_rows(rows, draft['settings'])
    version = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + identifier[:12]
    grouped = {}
    filenames = set()
    for row in calculated:
        grouped.setdefault(row[0], []).append(row)
    files = {'catalog.csv': csv_text(calculated)}
    for company, products in grouped.items():
        stem = re.sub(r'[^a-z0-9]+', '_', company.casefold()).strip('_') or 'unknown_company'
        name, suffix = stem + '.csv', 2
        while name in filenames:
            name = f'{stem}_{suffix}.csv'
            suffix += 1
        filenames.add(name)
        files['companies/' + name] = csv_text(products)
    manifest = {'version': version, 'companies': sorted(filenames), 'settings_version': version,
        'published_at': datetime.now(timezone.utc).isoformat(), 'published_by': username,
        'row_count': len(rows)}
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        database().collection('business_settings_versions').document(version).set({'settings': draft['settings']})
        for name, text in files.items():
            target_bucket.blob(f'catalogs/{version}/{name}').upload_from_string(text, content_type='text/csv')
        # Do not overwrite a catalog published concurrently by another owner request.
        pointer.upload_from_string(json.dumps(manifest), content_type='application/json', if_generation_match=generation)
    else:
        (store.root() / 'settings').mkdir(exist_ok=True)
        store.atomic_json(store.root() / 'settings' / (version + '.json'), draft['settings'])
        for name, text in files.items():
            path = store.root() / 'catalogs' / version / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        store.atomic_json(store.root() / 'catalogs' / 'current.json', manifest)
    draft.update(status='published', published_version=version)
    store.write('drafts', identifier, draft)
    store.write('versions', version, dict(manifest, timestamp=manifest['published_at']))
    store.write('activity', uuid4().hex, {'timestamp': manifest['published_at'], 'username': username,
        'action': 'Published ' + draft['source'], 'version': version, 'row_count': len(rows)})
    invalidate()
    return manifest
