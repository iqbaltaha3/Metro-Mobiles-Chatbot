FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVE_FRONTEND=false
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY whatsapp ./whatsapp
COPY agent_io.py agent_state.py agent_tools.py catalog_store.py cloud_store.py gcp_credentials.py business_settings.py config.py llm.py image_store.py product_images.py ./
RUN useradd --create-home --uid 10001 metro
USER metro
CMD ["python", "-m", "backend"]
