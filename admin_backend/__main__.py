"""Run the independent owner frontend/API on http://127.0.0.1:8010/showmemore."""
import os
# The owner service manages the existing shared cloud catalog by default.
# Set METRO_DATA_STORE=local for isolated development without cloud access.
os.environ.setdefault('METRO_DATA_STORE', 'firestore')
os.environ.setdefault('CATALOG_BUCKET', 'inspired-answer-453914-e8-metro-mobile-catalog')
import uvicorn

uvicorn.run('admin_backend.app:app', host='0.0.0.0' if os.getenv('K_SERVICE') else '127.0.0.1',
            port=int(os.getenv('PORT', '8010')))
