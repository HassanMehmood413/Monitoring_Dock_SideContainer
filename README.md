## The Architecture

```
┌────────────────────────────────────────────────────────────────────┐
│                         Your Cluster                                │
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │                      Your Pod                                │   │
│  │  ┌─────────────────────┐    ┌─────────────────────┐         │   │
│  │  │  ai400-401-container │    │    log-streamer     │         │   │
│  │  │                      │    │      (sidecar)      │         │   │
│  │  │  :8080 (app)         │    │                     │         │   │
│  │  │  :8081 (metrics) ────┼────┼──────────────────────────┐    │   │
│  │  └──────────────────────┘    └─────────────────────┘    │    │   │
│  └─────────────────────────────────────────────────────────│────┘   │
│                                                             │        │
│                                                             ▼        │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │                     Prometheus                               │   │
│  │            Scrapes /metrics every 15s                       │   │
│  └──────────────────────────┬──────────────────────────────────┘   │
│                              │                                      │
│                              ▼                                      │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │                       Grafana                                │   │
│  │              Visualizes metrics in dashboards                │   │
│  └─────────────────────────────────────────────────────────────┘   │
└────────────────────────────────────────────────────────────────────┘
```

---

## Step 1: Update Your Code with Metrics

```python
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

# ===== PROMETHEUS METRICS =====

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


# ===== ENDPOINTS =====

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
```

---

## Step 2: Update Dockerfile

```dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install dependencies
RUN pip install fastapi uvicorn prometheus-client

# Copy your code
COPY main.py .

# Create log directory
RUN mkdir -p /var/log/agent

# Expose both app and metrics ports
EXPOSE 8080

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
```

---

## Step 3: Build and Push

```bash
docker build -t <your-registry>/ai400-401:v2 .
docker push <your-registry>/ai400-401:v2
```

---

## Step 4: Update Deployment with Metrics Annotations

```yaml
# deployment.yaml
kind: Deployment
apiVersion: apps/v1
metadata:
  name: ai400-401-deployment
  namespace: ai400-401
spec:
  replicas: 1
  selector:
    matchLabels:
      app: ai400-401-app
  template:
    metadata:
      labels:
        app: ai400-401-app
      # Prometheus will discover this pod using these annotations
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "8080"
        prometheus.io/path: "/metrics"
    spec:
      containers:
        - name: ai400-401-container
          image: <your-registry>/ai400-401:v2
          ports:
            - containerPort: 8080
              name: http
          volumeMounts:
            - name: log-volume
              mountPath: /var/log/agent
          resources:
            requests:
              cpu: "100m"
              memory: "128Mi"
            limits:
              cpu: "200m"
              memory: "256Mi"

      initContainers:
        - name: log-streamer
          image: busybox:latest
          restartPolicy: Always
          command:
            - sh
            - -c
            - |
              echo "Sidecar started, waiting for log file..."
              while [ ! -f /var/log/agent/requests.log ]; do
                sleep 1
              done
              echo "Log file found! Streaming..."
              tail -f /var/log/agent/requests.log
          volumeMounts:
            - name: log-volume
              mountPath: /var/log/agent
          resources:
            requests:
              cpu: "10m"
              memory: "16Mi"
            limits:
              cpu: "50m"
              memory: "32Mi"

      volumes:
        - name: log-volume
          emptyDir: {}
```

---

## Step 5: Deploy Prometheus

Create `prometheus.yaml`:

```yaml
# Namespace
apiVersion: v1
kind: Namespace
metadata:
  name: monitoring
---
# ConfigMap for Prometheus config
apiVersion: v1
kind: ConfigMap
metadata:
  name: prometheus-config
  namespace: monitoring
data:
  prometheus.yml: |
    global:
      scrape_interval: 15s
      evaluation_interval: 15s

    scrape_configs:
      # Scrape Prometheus itself
      - job_name: 'prometheus'
        static_configs:
          - targets: ['localhost:9090']

      # Scrape pods with prometheus.io annotations
      - job_name: 'kubernetes-pods'
        kubernetes_sd_configs:
          - role: pod
        relabel_configs:
          # Only scrape pods with prometheus.io/scrape: "true"
          - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_scrape]
            action: keep
            regex: true
          # Use custom port if specified
          - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_port]
            action: replace
            target_label: __address__
            regex: (.+)
            replacement: ${1}
          - source_labels: [__address__, __meta_kubernetes_pod_annotation_prometheus_io_port]
            action: replace
            target_label: __address__
            regex: ([^:]+)(?::\d+)?;(\d+)
            replacement: $1:$2
          # Use custom path if specified
          - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_path]
            action: replace
            target_label: __metrics_path__
            regex: (.+)
          # Add pod labels
          - action: labelmap
            regex: __meta_kubernetes_pod_label_(.+)
          - source_labels: [__meta_kubernetes_namespace]
            action: replace
            target_label: namespace
          - source_labels: [__meta_kubernetes_pod_name]
            action: replace
            target_label: pod
---
# ServiceAccount
apiVersion: v1
kind: ServiceAccount
metadata:
  name: prometheus
  namespace: monitoring
---
# ClusterRole
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: prometheus
rules:
  - apiGroups: [""]
    resources:
      - nodes
      - nodes/proxy
      - services
      - endpoints
      - pods
    verbs: ["get", "list", "watch"]
  - apiGroups: [""]
    resources:
      - configmaps
    verbs: ["get"]
  - nonResourceURLs: ["/metrics"]
    verbs: ["get"]
---
# ClusterRoleBinding
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: prometheus
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: prometheus
subjects:
  - kind: ServiceAccount
    name: prometheus
    namespace: monitoring
---
# Deployment
apiVersion: apps/v1
kind: Deployment
metadata:
  name: prometheus
  namespace: monitoring
spec:
  replicas: 1
  selector:
    matchLabels:
      app: prometheus
  template:
    metadata:
      labels:
        app: prometheus
    spec:
      serviceAccountName: prometheus
      containers:
        - name: prometheus
          image: prom/prometheus:v2.45.0
          args:
            - "--config.file=/etc/prometheus/prometheus.yml"
            - "--storage.tsdb.path=/prometheus"
            - "--web.enable-lifecycle"
          ports:
            - containerPort: 9090
          volumeMounts:
            - name: config
              mountPath: /etc/prometheus
            - name: storage
              mountPath: /prometheus
          resources:
            requests:
              cpu: "100m"
              memory: "256Mi"
            limits:
              cpu: "500m"
              memory: "512Mi"
      volumes:
        - name: config
          configMap:
            name: prometheus-config
        - name: storage
          emptyDir: {}
---
# Service
apiVersion: v1
kind: Service
metadata:
  name: prometheus
  namespace: monitoring
spec:
  selector:
    app: prometheus
  ports:
    - port: 9090
      targetPort: 9090
  type: ClusterIP
```

---

## Step 6: Deploy Grafana

Create `grafana.yaml`:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: grafana
  namespace: monitoring
spec:
  replicas: 1
  selector:
    matchLabels:
      app: grafana
  template:
    metadata:
      labels:
        app: grafana
    spec:
      containers:
        - name: grafana
          image: grafana/grafana:10.0.0
          ports:
            - containerPort: 3000
          env:
            - name: GF_SECURITY_ADMIN_USER
              value: "admin"
            - name: GF_SECURITY_ADMIN_PASSWORD
              value: "admin123"  # Change in production!
            - name: GF_USERS_ALLOW_SIGN_UP
              value: "false"
          volumeMounts:
            - name: grafana-storage
              mountPath: /var/lib/grafana
          resources:
            requests:
              cpu: "100m"
              memory: "128Mi"
            limits:
              cpu: "500m"
              memory: "512Mi"
      volumes:
        - name: grafana-storage
          emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: grafana
  namespace: monitoring
spec:
  selector:
    app: grafana
  ports:
    - port: 3000
      targetPort: 3000
  type: ClusterIP
```

---

## Step 7: Deploy Everything

```bash
# Create namespaces
kubectl create namespace ai400-401 --dry-run=client -o yaml | kubectl apply -f -
kubectl create namespace monitoring --dry-run=client -o yaml | kubectl apply -f -

# Deploy your app
kubectl apply -f deployment.yaml
kubectl apply -f service.yaml

# Deploy Prometheus and Grafana
kubectl apply -f prometheus.yaml
kubectl apply -f grafana.yaml

# Check everything is running
kubectl get pods -n ai400-401
kubectl get pods -n monitoring
```

---

## Step 8: Access the UIs

```bash
# Terminal 1: Access your app
kubectl port-forward svc/ai400-401-service 8080:80 -n ai400-401

# Terminal 2: Access Prometheus
kubectl port-forward svc/prometheus 9090:9090 -n monitoring

# Terminal 3: Access Grafana
kubectl port-forward svc/grafana 3000:3000 -n monitoring
```

Now open in browser:
- **Your App:** http://localhost:8080
- **Prometheus:** http://localhost:9090
- **Grafana:** http://localhost:3000 (login: admin / admin123)

---

## Step 9: Generate Some Traffic

```bash
# Make some requests to generate metrics
for i in {1..20}; do
  curl -X POST http://localhost:8080/inference \
    -H "Content-Type: application/json" \
    -d '{"text": "test message '$i'"}'
  sleep 0.5
done
```

---

## Step 10: Check Prometheus is Scraping

1. Go to http://localhost:9090
2. Click **Status → Targets**
3. You should see your pod listed as a target with state "UP"

Try these queries in Prometheus:
```
# Total requests
app_requests_total

# Request rate per second
rate(app_requests_total[1m])

# Average latency
rate(app_request_latency_seconds_sum[1m]) / rate(app_request_latency_seconds_count[1m])

# 95th percentile latency
histogram_quantile(0.95, rate(app_request_latency_seconds_bucket[5m]))
```

---

## Step 11: Setup Grafana Dashboard

1. Go to http://localhost:3000
2. Login with `admin` / `admin123`
3. Go to **Connections → Data Sources → Add data source**
4. Select **Prometheus**
5. Set URL to: `http://prometheus.monitoring.svc.cluster.local:9090`
6. Click **Save & Test**

Now create a dashboard:

1. Go to **Dashboards → New → New Dashboard**
2. Click **Add visualization**
3. Select your Prometheus data source
4. Add these panels:

**Panel 1: Request Rate**
```
rate(app_requests_total[1m])
```

**Panel 2: Latency (95th percentile)**
```
histogram_quantile(0.95, rate(app_request_latency_seconds_bucket[5m]))
```

**Panel 3: Total Requests**
```
app_requests_total
```

**Panel 4: Active Requests**
```
app_active_requests
```

---

## Complete File Structure

```
your-project/
├── main.py                 # FastAPI app with metrics
├── Dockerfile              # Build image
├── deployment.yaml         # Your app deployment
├── service.yaml            # Your app service
├── prometheus.yaml         # Prometheus deployment
└── grafana.yaml            # Grafana deployment
```

---

## Quick Commands Reference

```bash
# Check all pods
kubectl get pods -A

# Check Prometheus targets
kubectl port-forward svc/prometheus 9090:9090 -n monitoring
# Then visit http://localhost:9090/targets

# Check your app metrics directly
kubectl port-forward svc/ai400-401-service 8080:80 -n ai400-401
curl http://localhost:8080/metrics

# View sidecar logs
kubectl logs -f deployment/ai400-401-deployment -c log-streamer -n ai400-401

# Restart deployment after code changes
kubectl rollout restart deployment/ai400-401-deployment -n ai400-401
```

---

## What You've Built

```
┌──────────────────────────────────────────────────────────────────┐
│                                                                   │
│   Your App                  Prometheus              Grafana       │
│   ────────                  ──────────              ───────       │
│                                                                   │
│   /inference ──┐                                                  │
│                │                                                  │
│   /metrics ────┼──────────▶ Scrapes ──────────────▶ Visualizes   │
│                │            every 15s               dashboards    │
│   Log file ────┼──▶ Sidecar streams                              │
│                │                                                  │
└──────────────────────────────────────────────────────────────────┘
```

---

Want me to help you troubleshoot any part of this, or add more advanced features like alerting?
