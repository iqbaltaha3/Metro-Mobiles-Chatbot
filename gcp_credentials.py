"""ADC in Cloud Run; the configured gcloud account for local cloud administration."""
import os
import subprocess
from functools import lru_cache
from datetime import datetime, timedelta, timezone

import config


@lru_cache(maxsize=1)
def credentials():
    if os.getenv('K_SERVICE') or os.getenv('GOOGLE_APPLICATION_CREDENTIALS'):
        return None  # Let the Google client use Application Default Credentials.
    from google.oauth2.credentials import Credentials

    def refresh(scopes, request):
        token = subprocess.check_output(
            [config.GCLOUD_COMMAND, 'auth', 'print-access-token', '--account=' + config.GCP_ACCOUNT, '--quiet'],
            text=True, timeout=60).strip()
        return token, (datetime.now(timezone.utc) + timedelta(minutes=45)).replace(tzinfo=None)

    # Fetch before opening a gRPC channel, rather than forking gcloud from a
    # gRPC authentication callback on the first connection.
    token, expiry = refresh(None, None)
    return Credentials(token, expiry=expiry,
                       refresh_handler=lambda request, scopes=None: refresh(scopes, request))
