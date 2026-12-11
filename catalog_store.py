"""Read local catalogs in development and versioned private GCS catalogs in Cloud Run."""

import json
import re
import tempfile
import threading
import time
from pathlib import Path

import config

_lock = threading.RLock()
_cached = None
_checked_at = 0
_manifest = {}


def catalog_paths():
    global _cached, _checked_at, _manifest
    if config.DATA_STORE != "firestore":
        pointer = Path(config.OUTPUT_FILE).parent / 'admin' / 'catalogs' / 'current.json'
        with _lock:
            _manifest = json.loads(pointer.read_text()) if pointer.exists() else {}
            if _manifest:
                version = _manifest['version']
                if not re.fullmatch(r'[a-zA-Z0-9_-]+', version):
                    raise ValueError('Invalid catalog version.')
                directory = pointer.parent / version
                return directory / 'catalog.csv', directory / 'companies'
            return Path(config.CHAT_CATALOG_FILE), Path(config.COMPANY_OUTPUT_DIR)
    with _lock:
        if _cached and time.monotonic() - _checked_at < config.CATALOG_CACHE_SECONDS:
            return _cached
        from google.cloud import storage
        if not config.CATALOG_BUCKET:
            raise ValueError("CATALOG_BUCKET must be configured.")
        from gcp_credentials import credentials
        bucket = storage.Client(project=config.GCP_PROJECT, credentials=credentials()).bucket(config.CATALOG_BUCKET)
        manifest = json.loads(bucket.blob("catalogs/current.json").download_as_text())
        version = manifest["version"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", version):
            raise ValueError("Invalid catalog version.")
        directory = Path(tempfile.gettempdir()) / "metro_catalogs" / version
        if not (directory / ".ready").exists():
            (directory / "companies").mkdir(parents=True, exist_ok=True)
            bucket.blob(f"catalogs/{version}/catalog.csv").download_to_filename(directory / "catalog.csv")
            for filename in manifest["companies"]:
                if Path(filename).name != filename or not filename.endswith(".csv"):
                    raise ValueError("Invalid company catalog filename.")
                bucket.blob(f"catalogs/{version}/companies/{filename}").download_to_filename(directory / "companies" / filename)
            (directory / ".ready").touch()
        _manifest = manifest
        _cached = directory / "catalog.csv", directory / "companies"
        _checked_at = time.monotonic()
        return _cached


def current_manifest():
    return dict(_manifest)


def invalidate():
    global _cached, _checked_at
    with _lock:
        _cached = None
        _checked_at = 0
