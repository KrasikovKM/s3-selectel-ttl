FROM python:3.11-slim AS builder

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip==26.2.2 setuptools==84.2.1 wheel==0.48.0 && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

FROM python:3.11-slim

# Security updates the base image may not have picked up yet.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /app /app

# Build tooling is not needed at runtime; it only adds its vendored libraries to the scan.
RUN cd /usr/local/lib/python3.11/site-packages && \
    rm -rf pip pip-* setuptools setuptools-* pkg_resources _distutils_hack distutils-precedence.pth wheel wheel-* && \
    rm -f /usr/local/bin/pip /usr/local/bin/pip3* /usr/local/bin/wheel

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
