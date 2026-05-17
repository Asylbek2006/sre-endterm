# SRE End-Term Project
## End-to-End Implementation of Site Reliability Engineering Practices

---

## Architecture

```
User → Frontend (Nginx :80) → API Gateway (:5000)
                                      ↓
              ┌───────────────────────────────────────┐
              │            Microservices               │
              │  Auth(:5001)  Product(:5002)           │
              │  Order(:5003) Payment(:5004)           │
              │  Notification(:5005) Profile(:5006)    │
              └───────────────────────────────────────┘
                          ↓              ↓
                     PostgreSQL        Redis
              ┌───────────────────────────────────────┐
              │  Monitoring: Prometheus(:9090)         │
              │             Grafana(:3000)             │
              └───────────────────────────────────────┘
```

---

## Quick Start (Docker Compose)

```bash
# 1. Start all services
docker compose up -d --build

# 2. Wait ~30 seconds for all services to initialize

# 3. Open the dashboard
#    Frontend:   http://localhost
#    Grafana:    http://localhost:3000  (admin / admin)
#    Prometheus: http://localhost:9090
```

---

## Project Structure

```
sre-endterm/
├── services/
│   ├── auth-service/          # JWT authentication (port 5001)
│   ├── product-service/       # Product catalog CRUD (port 5002)
│   ├── order-service/         # Order processing + Redis events (port 5003)
│   ├── payment-service/       # Payment simulation (port 5004)
│   ├── notification-service/  # Redis subscriber + notifications (port 5005)
│   ├── user-profile-service/  # User profile management (port 5006)
│   └── api-gateway/           # Reverse proxy + health aggregator (port 5000)
├── frontend/                  # Nginx + single-page dashboard
├── monitoring/
│   ├── prometheus/            # prometheus.yml + alert.rules.yml
│   └── grafana/               # Dashboards + datasource provisioning
├── kubernetes/                # 6 manifest files (namespace, configmap, services, monitoring)
├── terraform/                 # AWS EC2 infrastructure (main.tf, variables.tf, outputs.tf)
├── ansible/
│   ├── inventory/             # hosts.yml
│   ├── roles/                 # docker_setup, app_deployment, monitoring_setup
│   └── playbook-*.yml         # setup, deploy, monitoring
├── incident/
│   ├── simulate-order-failure.sh
│   ├── recover-order-service.sh
│   └── postmortem.md
├── database/init.sql
└── docker-compose.yml
```

---

## SLI / SLO Definitions

| SLI | Measurement | SLO Target |
|-----|-------------|-----------|
| Availability | `avg(up{job=~".*-service"})` | ≥ 99% |
| Latency p95 | `histogram_quantile(0.95, rate(…_duration_seconds_bucket[5m]))` | ≤ 200ms |
| Error Rate | `rate(…_requests_total{status=~"5.."}[5m]) / rate(…_requests_total[5m])` | ≤ 1% |
| Request Success Rate | `1 - error_rate` | ≥ 99% |

---

## Docker Swarm Deployment

```bash
# Build images first
docker compose build

# Tag images for swarm
docker tag sre-endterm-auth-service sre-auth-service:latest
docker tag sre-endterm-product-service sre-product-service:latest
docker tag sre-endterm-order-service sre-order-service:latest
docker tag sre-endterm-payment-service sre-payment-service:latest
docker tag sre-endterm-notification-service sre-notification-service:latest
docker tag sre-endterm-user-profile-service sre-user-profile-service:latest
docker tag sre-endterm-api-gateway sre-api-gateway:latest
docker tag sre-endterm-frontend sre-frontend:latest

# Initialize swarm and deploy
docker swarm init
docker stack deploy -c docker-compose.swarm.yml sre_stack

# Check status
docker stack services sre_stack
```

---

## Kubernetes Deployment

```bash
# Apply manifests in order
kubectl apply -f kubernetes/namespace.yaml
kubectl apply -f kubernetes/configmap.yaml
kubectl apply -f kubernetes/postgres.yaml
kubectl apply -f kubernetes/redis.yaml
kubectl apply -f kubernetes/auth-service.yaml
kubectl apply -f kubernetes/order-service.yaml
kubectl apply -f kubernetes/services-bundle.yaml
kubectl apply -f kubernetes/monitoring.yaml

# Verify pods
kubectl get pods -n sre-platform

# Access services (NodePort)
# Frontend:   http://<node-ip>:30080
# Prometheus: http://<node-ip>:30090
# Grafana:    http://<node-ip>:30030
```

---

## Terraform (AWS)

```bash
cd terraform

# Configure AWS credentials
export AWS_ACCESS_KEY_ID=your_key
export AWS_SECRET_ACCESS_KEY=your_secret
export AWS_DEFAULT_REGION=us-east-1

# Initialize and apply
terraform init
terraform plan
terraform apply

# Get outputs
terraform output swarm_manager_public_ip
terraform output grafana_url
```

---

## Ansible

```bash
# Set target IPs
export SWARM_MANAGER_IP=<ip>
export SWARM_WORKER_1_IP=<ip>
export MONITORING_NODE_IP=<ip>

cd ansible

# 1. Install Docker on all nodes
ansible-playbook -i inventory/hosts.yml playbook-setup.yml

# 2. Deploy the application
ansible-playbook -i inventory/hosts.yml playbook-deploy.yml

# 3. Deploy monitoring stack
ansible-playbook -i inventory/hosts.yml playbook-monitoring.yml
```

---

## Incident Simulation

```bash
# Trigger Order Service database failure
bash incident/simulate-order-failure.sh

# Observe:
# - Prometheus alert "OrderServiceDatabaseFailure" fires
# - Grafana dashboard shows Order Service as Unhealthy
# - Frontend dashboard shows red status card for Order Service

# Recover the service
bash incident/recover-order-service.sh

# Read the full postmortem
cat incident/postmortem.md
```

---

## Service Endpoints

| Service | Health Check | Metrics | Key Endpoints |
|---------|-------------|---------|---------------|
| API Gateway | `GET :5000/health` | `GET :5000/metrics` | Proxies all `/api/*` |
| Auth | `GET :5001/health` | `GET :5001/metrics` | `POST /api/auth/register`, `POST /api/auth/login` |
| Products | `GET :5002/health` | `GET :5002/metrics` | `GET/POST /api/products` |
| Orders | `GET :5003/health` | `GET :5003/metrics` | `GET/POST /api/orders` |
| Payments | `GET :5004/health` | `GET :5004/metrics` | `POST /api/payments` |
| Notifications | `GET :5005/health` | `GET :5005/metrics` | `GET /api/notifications/{user_id}` |
| Profiles | `GET :5006/health` | `GET :5006/metrics` | `GET/PUT /api/profiles/{user_id}` |

---

## Grafana Dashboard

After starting the stack, navigate to **http://localhost:3000** and open:
**SRE Platform → SRE Platform Overview**

The dashboard shows:
- Availability SLO compliance (target: ≥ 99%)
- Request rate per service
- p95 latency per service (target: ≤ 200ms)
- 5xx error rate (target: ≤ 1%)
- Business metrics (registrations, orders, revenue)
- Service health status table
