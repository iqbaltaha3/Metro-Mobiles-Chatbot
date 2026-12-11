"""Business defaults in config.py, with versioned owner overrides in shared storage."""
import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator
import config


class BusinessSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    discount_bands: list[tuple[int, float]] = Field(min_length=1, max_length=50)
    default_discount_percent: float = Field(ge=0, le=100)
    category_bands: list[tuple[int, str]] = Field(min_length=1, max_length=30)
    default_category: str = Field(min_length=1, max_length=60)
    visit_delay_minutes: int = Field(ge=1, le=10080)

    @model_validator(mode='after')
    def validate_bands(self):
        for bands in (self.discount_bands, self.category_bands):
            previous = 0
            for limit, value in bands:
                if limit <= previous or limit > 10000000:
                    raise ValueError('Band limits must be positive, increasing amounts.')
                previous = limit
        if any(not 0 <= rate <= 100 for _, rate in self.discount_bands):
            raise ValueError('Discounts must be between 0 and 100 percent.')
        if any(not label.strip() or len(label) > 60 for _, label in self.category_bands):
            raise ValueError('Category labels must contain 1–60 characters.')
        if not self.default_category.strip():
            raise ValueError('Default category is required.')
        return self


def defaults():
    return BusinessSettings(discount_bands=config.DISCOUNT_BANDS,
        default_discount_percent=config.DEFAULT_DISCOUNT_PERCENT,
        category_bands=config.PRICE_CATEGORY_BANDS,
        default_category=config.DEFAULT_PRICE_CATEGORY,
        visit_delay_minutes=config.STORE_VISIT_DELAY_MINUTES).model_dump(mode='json')


def get_settings():
    from catalog_store import catalog_paths, current_manifest
    catalog_paths()
    version = current_manifest().get('settings_version')
    if not version:
        return defaults()
    if config.DATA_STORE == 'firestore':
        from cloud_store import database
        document = database().collection('business_settings_versions').document(version).get()
        if not document.exists:
            raise ValueError('Published business settings are missing.')
        data = document.to_dict()['settings']
    else:
        data = json.loads((Path(config.OUTPUT_FILE).parent / 'admin' / 'settings' / (version + '.json')).read_text())
    return BusinessSettings.model_validate(data).model_dump(mode='json')


def calculated_columns(price, settings):
    if not price:
        return '', ''
    amount = Decimal(price)
    percent = Decimal(str(settings['default_discount_percent']))
    for limit, rate in settings['discount_bands']:
        if 0 < amount <= limit:
            percent = Decimal(str(rate))
            break
    discounted = format((amount * (1 - percent / 100)).quantize(Decimal('.01'), rounding=ROUND_HALF_UP), '.2f')
    category = ''
    if amount > 0:
        category = settings['default_category']
        for limit, label in settings['category_bands']:
            if amount <= limit:
                category = label
                break
    return discounted, category
