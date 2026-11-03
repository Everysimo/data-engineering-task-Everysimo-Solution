# Use a slim, official Python 3.12 base image
FROM python:3.12-slim

# Set environment variables:
# - PYTHONDONTWRITEBYTECODE: Prevents Python from writing .pyc files
# - PYTHONUNBUFFERED: Keeps Python from buffering stdout/stderr for clean logging
# - PORT: Port to listen on (default 8080)
# - HOST: Bind host
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    HOST=0.0.0.0

WORKDIR /app

# Copy project specification and source code
COPY pyproject.toml .
COPY src/ src/

# Install the application and its dependencies
RUN pip install --no-cache-dir .

# Expose default API port
EXPOSE 8080

# Start server
CMD ["python", "-m", "converter.api"]
