"""Public signed Meta webhook and Google-authenticated Cloud Tasks endpoint."""
import hashlib
import hmac
import json
import logging
import time
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from cloud_store import SessionBusy
from . import tasks, worker
from .messages import incoming_messages
from .settings import settings

router = APIRouter()
logger = logging.getLogger(__name__)


class Event(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    message_id: str = Field(min_length=1, max_length=512)
    contact_id: str = Field(pattern=r'^[a-f0-9]{64}$')
    sender: str = Field(pattern=r'^[0-9]{5,20}$')
    timestamp: int = Field(ge=0)
    kind: str = Field(max_length=60)
    text: str = Field(max_length=8000)


class Work(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['ingest', 'process']
    event_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    events: list[Event] = Field(default_factory=list, max_length=1000)


@router.get('/webhook')
def verify(request: Request):
    options = settings()
    q = request.query_params
    if (options.enabled and options.verify_token and q.get('hub.mode') == 'subscribe'
            and hmac.compare_digest(q.get('hub.verify_token', ''), options.verify_token)
            and q.get('hub.challenge')):
        return Response(q['hub.challenge'], media_type='text/plain')
    raise HTTPException(403, 'Webhook verification failed.')


@router.post('/webhook')
async def incoming(request: Request):
    options = settings()
    if not options.ready():
        raise HTTPException(503, 'WhatsApp channel is not configured.')
    parts, total = [], 0
    async for part in request.stream():
        total += len(part)
        if total > 900000:
            raise HTTPException(413, 'Webhook payload is too large.')
        parts.append(part)
    raw = b''.join(parts)
    expected = 'sha256=' + hmac.new(options.app_secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get('X-Hub-Signature-256', ''), expected):
        raise HTTPException(403, 'Invalid webhook signature.')
    try:
        data = json.loads(raw)
        events = incoming_messages(data, options.phone_number_id, time.time())
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(400, 'Invalid webhook notification.') from None
    if events:
        try:
            batch_id = hashlib.sha256(raw).hexdigest()
            for offset in range(0, len(events), 100):
                tasks.enqueue({'kind': 'ingest', 'events': events[offset:offset + 100]}, f'wa-ingest-{batch_id}-{offset // 100}')
        except Exception as error:
            logger.error('WhatsApp enqueue failed: %s', type(error).__name__)
            raise HTTPException(503, 'Please retry this notification.') from None
    # Delivery/read receipts and messages for other configured numbers do not invoke the agent.
    return {'status': 'ok'}


@lru_cache(maxsize=1)
def auth_transport():
    from google.auth.transport.requests import Request as GoogleRequest
    return GoogleRequest()


def authorize_task(request):
    options = settings()
    authorization = request.headers.get('authorization', '')
    if not options.ready() or not authorization.startswith('Bearer '):
        raise HTTPException(401, 'Task authentication required.')
    from google.oauth2 import id_token
    try:
        claims = id_token.verify_oauth2_token(authorization[7:], auth_transport(), audience=options.base_url)
    except Exception:
        raise HTTPException(401, 'Invalid task identity.') from None
    if claims.get('email') != options.task_account or claims.get('email_verified') is not True:
        raise HTTPException(403, 'Task identity is not allowed.')


@router.post('/internal/whatsapp/tasks')
def task(item: Work, request: Request):
    authorize_task(request)
    try:
        if item.kind == 'ingest':
            worker.ingest([event.model_dump() for event in item.events])
        elif item.event_id:
            worker.process(item.event_id)
        else:
            raise HTTPException(422, 'Missing event reference.')
    except HTTPException:
        raise
    except (worker.RetryLater, SessionBusy):
        raise HTTPException(503, 'Retry this task shortly.', headers={'Retry-After': '6'}) from None
    except Exception as error:
        logger.error('WhatsApp task failed: %s', type(error).__name__)
        raise HTTPException(503, 'Task could not complete; retry later.') from None
    return {'status': 'ok'}
