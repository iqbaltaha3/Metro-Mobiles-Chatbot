"""WhatsApp channel settings. Tokens are supplied by the environment/Secret Manager."""
import os
from dataclasses import dataclass
from dotenv import dotenv_values
import config


@dataclass(frozen=True)
class Settings:
    enabled: bool
    access_token: str
    phone_number_id: str
    app_secret: str
    verify_token: str
    graph_version: str
    base_url: str
    task_account: str
    queue: str
    location: str

    def ready(self):
        return self.enabled and all((self.access_token, self.phone_number_id, self.app_secret, self.verify_token, self.task_account))


def settings():
    local = dotenv_values(config.BASE_DIR / '.env')
    def get(name, default=''):
        return os.getenv(name, local.get(name) or default)
    return Settings(
        enabled=get('WA_ENABLED', 'false').lower() == 'true',
        access_token=get('WA_ACCESS_TOKEN', get('WHATSAPP_API_KEY')), phone_number_id=get('WA_PHONE_NUMBER_ID', get('PHONE_NUMBER_ID')),
        app_secret=get('WA_APP_SECRET', get('APP_SECRET')), verify_token=get('WA_VERIFY_TOKEN'),
        graph_version=get('WA_GRAPH_VERSION', 'v27.0'),
        base_url=get('WA_BASE_URL', 'https://metro-mobile-api-915050457198.asia-south1.run.app').rstrip('/'),
        task_account=get('WA_TASK_SERVICE_ACCOUNT'),
        queue=get('WA_TASKS_QUEUE', 'metro-mobile-whatsapp'), location=get('WA_TASKS_LOCATION', 'asia-south1'))
