"""Durable task dispatch. No work is entrusted to post-response background threads."""
import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import config
from .settings import settings


@lru_cache(maxsize=1)
def client():
    from google.cloud import tasks_v2
    from gcp_credentials import credentials
    return tasks_v2.CloudTasksClient(credentials=credentials())


def enqueue(payload, name, delay=0):
    from google.cloud import tasks_v2
    from google.api_core.exceptions import AlreadyExists
    from google.protobuf import duration_pb2, timestamp_pb2
    options = settings()
    parent = client().queue_path(config.GCP_PROJECT, options.location, options.queue)
    request = {'http_method': tasks_v2.HttpMethod.POST,
        'url': options.base_url + '/internal/whatsapp/tasks',
        'headers': {'Content-Type': 'application/json'},
        'body': json.dumps(payload, ensure_ascii=False).encode(),
        'oidc_token': {'service_account_email': options.task_account, 'audience': options.base_url}}
    task = {'name': parent + '/tasks/' + name, 'http_request': request,
            'dispatch_deadline': duration_pb2.Duration(seconds=600)}
    if delay:
        timestamp = timestamp_pb2.Timestamp()
        timestamp.FromDatetime(datetime.now(timezone.utc) + timedelta(seconds=delay))
        task['schedule_time'] = timestamp
    try:
        client().create_task(request={'parent': parent, 'task': task})
    except AlreadyExists:
        pass  # Same deterministic task is already queued, retried or recently completed.
