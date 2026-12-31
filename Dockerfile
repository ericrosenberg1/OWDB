# =============================================================================
# WrestlingDB Production Dockerfile
# =============================================================================
FROM python:3.14-slim AS base

# Prevent Python from writing pyc files and buffering stdout/stderr
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc \
       postgresql-client \
       libpq-dev \
       curl \
    && rm -rf /var/lib/apt/lists/*

# =============================================================================
# Dependencies Stage
# =============================================================================
FROM base AS dependencies

# Copy requirements and install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# =============================================================================
# Production Stage
# =============================================================================
FROM dependencies AS production

# Create non-root user for security
RUN useradd --create-home --shell /bin/bash appuser

# Copy application code
COPY --chown=appuser:appuser . .

# Create static files directory with correct permissions
RUN mkdir -p /app/static_collected && chown -R appuser:appuser /app/static_collected

# Switch to non-root user
USER appuser

# Collect static files
RUN APP_ENV=development python manage.py collectstatic --noinput

# A container that loses its env file must refuse to start, not fall back to the public
# development key with debug on (see SECRET_KEY in settings.py).
ENV APP_ENV=production

# Expose port
EXPOSE 8000

# Health check — assert an explicit 200. `curl -f` alone treats a 3xx as
# success, so it passed on the SECURE_SSL_REDIRECT 301 that plain-HTTP
# localhost gets, never reaching the view. (ROS-1207)
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -fsS --max-time 5 -o /dev/null -w '%{http_code}' http://localhost:8000/health/ | grep -q '^200$' || exit 1

# Run with Gunicorn
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "4", "--worker-class", "gthread", "--access-logfile", "-", "--error-logfile", "-", "owdb_django.wsgi:application"]
