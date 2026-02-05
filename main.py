# main.py
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import (
    Counter,
    Histogram,
    Gauge,
    generate_latest,
    CONTENT_TYPE_LATEST,
    REGISTRY
)
import json
import time
import os

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Counter: Total number of requests
REQUEST_COUNT = Counter(
    'app_requests_total',
    'Total number of requests',
    ['endpoint', 'method', 'status']
)

# Histogram: Request latency
REQUEST_LATENCY = Histogram(
    'app_request_latency_seconds',
    'Request latency in seconds',
    ['endpoint'],
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0]
)

# Gauge: Current active requests
ACTIVE_REQUESTS = Gauge(
    'app_active_requests',
    'Number of requests currently being processed'
)

# Counter: Inference specific
INFERENCE_COUNT = Counter(
    'inference_requests_total',
    'Total inference requests',
    ['status']
)

# ===== LOG FILE SETUP =====
LOG_FILE = "/var/log/agent/requests.log"
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

def write_log(data: dict):
    """Write log entry to file for sidecar to pick up"""
    with open(LOG_FILE, "a") as f:
        f.write(json.dumps(data) + "\n")


@app.get("/")
def read_root():
    REQUEST_COUNT.labels(endpoint='/', method='GET', status='success').inc()
    write_log({
        "timestamp": time.time(),
        "endpoint": "/",
        "message": "Root endpoint hit"
    })
    return {"message": "Hello, World!"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.post("/inference")
async def inference(request: Request):
    ACTIVE_REQUESTS.inc()
    start = time.time()

    try:
        # Get request body
        try:
            body = await request.json()
        except:
            body = {}

        # Simulate some processing (remove in production)
        time.sleep(0.1)

        result = {"prediction": f"processed: {body.get('text', 'no text')}"}

        # Record success metrics
        latency = time.time() - start
        REQUEST_COUNT.labels(endpoint='/inference', method='POST', status='success').inc()
        REQUEST_LATENCY.labels(endpoint='/inference').observe(latency)
        INFERENCE_COUNT.labels(status='success').inc()

        # Write to log file
        write_log({
            "timestamp": time.time(),
            "endpoint": "/inference",
            "request": body,
            "result": result,
            "latency_ms": latency * 1000
        })

        return result

    except Exception as e:
        REQUEST_COUNT.labels(endpoint='/inference', method='POST', status='error').inc()
        INFERENCE_COUNT.labels(status='error').inc()
        raise e

    finally:
        ACTIVE_REQUESTS.dec()


# ===== METRICS ENDPOINT (Prometheus scrapes this) =====
@app.get("/metrics")
def metrics():
    return Response(
        content=generate_latest(REGISTRY),
        media_type=CONTENT_TYPE_LATEST
    )
