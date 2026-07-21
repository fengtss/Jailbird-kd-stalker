# Jailbird scrim bot — container image.
# Works on any host with Docker (VPS, home server, cloud). CPU-only.
# Python 3.14+ recommended (3.10–3.14 all supported).
FROM python:3.14-slim

# System libraries needed by OpenCV (headless) and PyTorch's OpenMP runtime.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Non-root user for a slightly safer runtime. OCR models + DB live in mounted
# volumes, so ownership is handled by the volume mount / first-run.
RUN useradd --create-home --shell /bin/bash bot \
    && mkdir -p /app/data /home/bot/.EasyOCR \
    && chown -R bot:bot /app /home/bot

WORKDIR /app

# Install Python deps first so image layers cache well.
COPY --chown=bot:bot requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code.
COPY --chown=bot:bot . .

# Store the SQLite DB under /app/data (mount a volume here to persist it).
# Point EasyOCR's model cache at the non-root home so the volume works.
ENV DATABASE_PATH=data/scrims.db \
    HOME=/home/bot \
    EASYOCR_MODULE_PATH=/home/bot/.EasyOCR

USER bot

CMD ["python", "bot.py"]
