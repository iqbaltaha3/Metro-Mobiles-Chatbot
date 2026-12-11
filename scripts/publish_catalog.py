"""Publish only catalog CSVs. Run after 01-catalog_update.py to update the cloud catalog."""
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
from google.cloud import storage
from google.oauth2.credentials import Credentials


def main():
    master = config.CHAT_CATALOG_FILE
    companies = sorted(config.COMPANY_OUTPUT_DIR.glob("*.csv"))
    if not master.is_file() or not companies:
        raise SystemExit("Generate the full and company CSVs first.")
    token = subprocess.check_output([config.GCLOUD_COMMAND, "auth", "print-access-token", "--account=" + config.GCP_ACCOUNT], text=True).strip()
    client = storage.Client(project=config.GCP_PROJECT, credentials=Credentials(token))
    bucket = client.bucket(config.CATALOG_BUCKET or config.GCP_PROJECT + "-metro-mobile-catalog")
    digest = hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in [master, *companies])).hexdigest()[:12]
    version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + digest
    bucket.blob(f"catalogs/{version}/catalog.csv").upload_from_filename(master, content_type="text/csv")
    for path in companies:
        bucket.blob(f"catalogs/{version}/companies/{path.name}").upload_from_filename(path, content_type="text/csv")
    bucket.blob("catalogs/current.json").upload_from_string(json.dumps({"version": version, "companies": [p.name for p in companies]}), content_type="application/json")
    print(f"Published catalog {version}: {len(companies)} companies. No customer or session files uploaded.")


if __name__ == "__main__":
    main()
