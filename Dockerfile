# GeoSensor as a Hugging Face Docker Space (also runs anywhere Docker does).
#
# Stage 1 builds the React dashboard; stage 2 runs Django with gunicorn on 7860,
# the port Spaces expect. It must stay ONE worker process: the sensor twins live
# in that process's memory. Threads serve the concurrent polling.

FROM node:22-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=7860 \
    DJANGO_DEBUG=False \
    DJANGO_HTTPS=True \
    GEOSENSOR_REQUIRE_SIGN_IN=True \
    GEOSENSOR_UPLOAD_DIR=/tmp/geosensor-uploads \
    GEOSENSOR_DATA_DIR=/app/data
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY manage.py ./
COPY geosensor/ geosensor/
COPY sender/ sender/
COPY --from=frontend /build/frontend/dist frontend/dist
# Spaces run the container as user 1000.
RUN useradd -m -u 1000 user && mkdir -p /app/data /tmp/geosensor-uploads && chown -R user /app/data /tmp/geosensor-uploads
USER user
EXPOSE 7860
CMD ["sh", "-c", "exec gunicorn geosensor.wsgi:application --bind 0.0.0.0:${PORT} --workers 1 --threads 32 --timeout 120 --access-logfile -"]
