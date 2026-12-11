"""Publish the generated master catalog using the owner's active pricing rules."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('METRO_DATA_STORE', 'firestore')
os.environ.setdefault('CATALOG_BUCKET', 'inspired-answer-453914-e8-metro-mobile-catalog')
import config
from admin_backend.catalogs import source_rows, create_draft, publish
from business_settings import get_settings


def main():
    path = config.CHAT_CATALOG_FILE
    if not path.is_file():
        raise SystemExit('Generate output/catalog.csv first.')
    rows = source_rows(path.read_text(encoding='utf-8-sig'), 'csv')
    draft = create_draft(rows, get_settings(), config.GCP_ACCOUNT, source='command line catalog')
    result = publish(draft['draft_id'], config.GCP_ACCOUNT)
    print(f"Published catalog {result['version']}: {len(result['companies'])} companies. No customer or session files uploaded.")


if __name__ == '__main__':
    main()
