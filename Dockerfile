FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
ENV DB_PATH=/data/rankscope.db PORT=8000
RUN mkdir -p /data
EXPOSE 8000
# one worker on purpose: the background jobs (Autopilot, outreach, rank checks) must run once.
# Proxy headers are trusted only from the addresses in FORWARDED_ALLOW_IPS (uvicorn reads it):
# render.yaml sets it for Render's proxy; elsewhere only 127.0.0.1 is trusted, so visitors can't fake their IP.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers"]
