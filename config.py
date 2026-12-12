"""Edit these settings, then run: python 01-catalog_update.py"""

from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent

# Vertex AI uses this signed-in gcloud account, not an API key.
GCP_ACCOUNT = "sparrowthatisgolden@gmail.com"
GCP_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "inspired-answer-453914-e8")
GCP_LOCATION = "global"
GCLOUD_COMMAND = "gcloud"
MODEL = "gemini-3.5-flash-lite"
INPUT_FILE = BASE_DIR / "catalog.txt"
OUTPUT_FILE = BASE_DIR / "output" / "catalog"  # Without .csv.
COMPANY_OUTPUT_DIR = OUTPUT_FILE.parent / "companies"
TIMEOUT = int(os.getenv("MODEL_TIMEOUT", "120"))  # Seconds.
MAX_OUTPUT_TOKENS = 16384

# Web chatbot settings (python -m backend).
CHAT_MODEL = MODEL
CHAT_CATALOG_FILE = Path(str(OUTPUT_FILE) + ".csv")
CHAT_MAX_OUTPUT_TOKENS = 16384  # Enough space to include all filtered options.
CHAT_MAX_CATALOG_CALLS = 2  # Company/full catalog context fetches per question.
AGENT_STATE_FILE = OUTPUT_FILE.parent / "agent_state.json"
CHAT_HISTORY_TURNS = 6  # Recent turns sent to the model; full history is saved in JSON.
CHAT_RECURSION_LIMIT = 28
CHAT_COMPANY_ALIASES = {
    "redmi": "XIAOMI(REDMI)",
    "xiaomi": "XIAOMI(REDMI)",
    "motorola": "Moto",
    "nothing": "Notting",  # Current company spelling in the supplied catalog.
}

# Store visit lead form. This records interest, not a stock reservation.
STORE_VISIT_DELAY_MINUTES = 90
STORE_TIMEZONE = "Asia/Kolkata"
NEW_CUSTOMERS_DIR = OUTPUT_FILE.parent / "new_customers"

# Web app: python -m backend. Run one server worker with the JSON memory store.
WEB_HOST = "0.0.0.0" if os.getenv("PORT") else "127.0.0.1"
WEB_PORT = int(os.getenv("PORT", "8000"))
WEB_FORM_TIMEOUT = 600  # Seconds allowed to complete the browser visit form.
WEB_MAX_MESSAGE_CHARS = 8000
WEB_SERVE_FRONTEND = os.getenv("SERVE_FRONTEND", "true").lower() == "true"
WEB_ALLOWED_ORIGINS = [value.strip() for value in os.getenv(
    "ALLOWED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",") if value.strip()]
DATA_STORE = os.getenv("METRO_DATA_STORE", "local")
FIRESTORE_DATABASE = os.getenv("FIRESTORE_DATABASE", "metro-mobile")
CATALOG_BUCKET = os.getenv("CATALOG_BUCKET", "")
CATALOG_CACHE_SECONDS = 30
SESSION_LEASE_SECONDS = int(os.getenv("SESSION_LEASE_SECONDS", "600"))

# Online comparisons: add TAVILY_API_KEY to .env.
CHAT_MAX_TOOL_CALLS = 2  # Maximum phone variants searched for one question.
CHAT_MAX_CONFIGURATION_CALLS = 2  # Combined explanation/comparison tool calls per question.
CONFIGURATION_MAX_RESULTS = 3  # Specification sources per phone, separate from retailer searches.
CONFIGURATION_MAX_PAGES = 2  # Missing/truncated specification pages extracted per phone.
CHAT_MAX_IMAGE_CALLS = 2  # One photo per selected/comparison phone.
IMAGE_CACHE_DIR = OUTPUT_FILE.parent / "product_images"
IMAGE_MAX_LISTINGS_PER_RETAILER = 2
IMAGE_MAX_CANDIDATES_PER_LISTING = 3
IMAGE_MAX_PHOTO_CHECKS = 4
IMAGE_LOOKUP_TIMEOUT = 75  # Per phone, including search, download and verification.
IMAGE_VERIFY_TIMEOUT = 20
IMAGE_MAX_PAGE_CHARS = 20000
IMAGE_MAX_BYTES = 5_000_000
IMAGE_DOWNLOAD_TIMEOUT = 20
IMAGE_FAILURE_CACHE_SECONDS = 900  # Recheck failed lookups after 15 minutes; accepted photos never refetch.
INTERNET_TIMEOUT = 30
INTERNET_MAX_RESULTS = 3  # Per retailer.
INTERNET_MAX_PAGES = 2  # Pages fetched per retailer after searching.
INTERNET_MAX_CONTENT_CHARS = 7000  # Per page passed back to the model.

# Inclusive upper price limit, discount percentage. Each band starts above
# the previous limit: 1–10,000 = 2%, 10,001–20,000 = 3%, ... 190,001–200,000 = 21%.
DISCOUNT_BANDS = [
    (10_000, 2),
    (20_000, 3),
    (30_000, 4),
    (40_000, 5),
    (50_000, 6),
    (60_000, 7),
    (70_000, 8),
    (80_000, 9),
    (90_000, 10),
    (100_000, 11),
    (110_000, 12),
    (120_000, 13),
    (130_000, 14),
    (140_000, 15),
    (150_000, 16),
    (160_000, 17),
    (170_000, 18),
    (180_000, 19),
    (190_000, 20),
    (200_000, 21),
]
# Prices outside the configured bands receive this percentage (0 = unchanged).
DEFAULT_DISCOUNT_PERCENT = 0

# Categories use the original price, with inclusive upper limits.
# Each band starts above the previous limit; edit limits and names as needed.
PRICE_CATEGORY_BANDS = [
    (20_000, "Budget Friendly"),
    (40_000, "Mid Range"),
    (80_000, "Premium"),
]
DEFAULT_PRICE_CATEGORY = "Luxury"  # Above the final limit. Unknown prices stay blank.
