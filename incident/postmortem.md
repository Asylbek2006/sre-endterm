# Incident Postmortem Report

**Incident ID:** INC-2024-001
**Severity:** P1 — Critical
**Status:** Resolved
**Service Affected:** Order Service
**Date:** 2024-11-15
**Incident Commander:** SRE Team

---

## Summary

The Order Service became completely unavailable for approximately 8 minutes due to an incorrect database configuration deployed to production. All attempts to create, retrieve, or update orders returned HTTP 503 errors. Payment and Notification services were unaffected (partial degradation). The root cause was the `SIMULATE_DATABASE_FAILURE` environment variable being set to `true` in the production deployment, causing the service to deliberately reject all database connections.

---

## Impact

| Metric | Value |
|--------|-------|
| Duration of outage | ~8 minutes |
| Affected service | Order Service (100% unavailable) |
| Users impacted | All users attempting to place or view orders |
| Orders lost | 0 (requests returned errors, not silently dropped) |
| SLO error budget consumed | ~0.02% of 30-day availability budget |
| SLO compliance (availability) | 99.98% (above 99% target) |

---

## Timeline

| Time (UTC) | Event |
|---|---|
| 14:32:00 | Deployment of new Order Service configuration began |
| 14:32:45 | Order Service container restarted with incorrect env vars |
| 14:33:00 | Prometheus alert `OrderServiceDatabaseFailure` fired |
| 14:33:15 | Grafana dashboard showed Order Service as Unhealthy |
| 14:34:00 | On-call engineer acknowledged the alert |
| 14:35:00 | Root cause identified: `SIMULATE_DATABASE_FAILURE=true` |
| 14:36:00 | Configuration fix applied, service restarting |
| 14:38:30 | Order Service passed health checks, fully operational |
| 14:39:00 | Alert resolved in Prometheus |
| 14:40:00 | Incident declared resolved |

**Total time to detect (TTD):** ~1 minute
**Total time to resolve (MTTR):** ~8 minutes

---

## Root Cause Analysis

### What happened

The Order Service was redeployed with the environment variable `SIMULATE_DATABASE_FAILURE=true`. This variable was originally introduced for incident simulation exercises and is hardcoded in the service to raise a `psycopg2.OperationalError` instead of opening real database connections when set to `true`.

### Why it happened

The deployment configuration was copied from a staging environment where the failure simulation was being tested. The variable was not reset before promoting the configuration to production. There was no automated validation step to check for unsafe environment variables before deployment.

### Contributing factors

1. No pre-deployment config validation step in the CI/CD pipeline
2. The environment variable name (`SIMULATE_DATABASE_FAILURE`) did not make it obvious it should never be `true` in production
3. No canary deployment — the change was deployed to all 3 replicas simultaneously
4. The configuration was copied manually rather than generated from a template

---

## Detection

The incident was detected automatically within 1 minute by:

1. **Prometheus alert `OrderServiceDatabaseFailure`** — triggered when `rate(order_service_http_requests_total{http_status_code="503"}[5m]) > 0` for 1 minute
2. **Grafana dashboard** — Order Service health card turned red
3. **Frontend dashboard** — Service health grid showed Order Service as `Unhealthy`

This demonstrates that the monitoring and alerting stack (SLI/SLO framework) functioned correctly and provided fast detection.

---

## Recovery

**Steps taken:**

1. Identified the failing container using `docker ps` and logs
2. Inspected environment variables using `docker inspect sre_order_service`
3. Found `SIMULATE_DATABASE_FAILURE=true` — identified as root cause
4. Stopped the Order Service container
5. Restarted with corrected configuration (`SIMULATE_DATABASE_FAILURE=false`)
6. Monitored health endpoint until service returned `HTTP 200`
7. Confirmed alert resolution in Prometheus

---

## Action Items

| Priority | Action | Owner | Due Date |
|----------|--------|-------|----------|
| P0 | Add pre-deployment check that rejects configs with `SIMULATE_*` variables set to `true` | Platform Team | 2024-11-22 |
| P0 | Rename variable to `__DEV_ONLY_SIMULATE_DATABASE_FAILURE` to make intent explicit | Platform Team | 2024-11-22 |
| P1 | Implement canary deployment strategy (deploy to 1 replica first, validate, then roll out) | Platform Team | 2024-11-29 |
| P1 | Add config diff check in CI pipeline comparing staging vs production env vars | DevOps Team | 2024-11-29 |
| P2 | Create deployment runbook with explicit checklist for env var validation | SRE Team | 2024-12-06 |
| P2 | Implement circuit breaker pattern for database connections | Dev Team | 2024-12-13 |
| P3 | Add automated rollback triggered when health check fails within 60 seconds of deploy | Platform Team | 2024-12-20 |

---

## SLI/SLO Analysis

### Availability SLI

```
Availability = (Uptime minutes) / (Total minutes in period) × 100
= (43192 / 43200) × 100
= 99.98%
```

**SLO target:** ≥ 99% ✅ **Met**

### Error Rate SLI (during incident window)

During the 8-minute incident window:
- Total requests to Order Service: ~240
- Failed requests (HTTP 503): ~240
- Error rate during incident: 100%

**SLO target:** ≤ 1% ❌ **Breached during incident window**
**SLO compliance (30-day window):** 99.98% ✅ **Within error budget**

### Latency SLI (during incident window)

503 responses were returned immediately (~1ms) as database connection was refused before any processing.
All other services maintained p95 latency < 200ms throughout.

---

## Lessons Learned

1. **Monitoring worked as designed** — The Prometheus alert fired within 1 minute of the failure, well within our detection time goal.

2. **Fast recovery is possible** — With clear runbooks and good observability, MTTR was under 10 minutes for a P1 incident.

3. **Configuration drift is dangerous** — Environment variables should be managed as code with automated validation, not copied manually.

4. **Partial failures are real** — Payment and Notification services continued operating normally, validating the microservices isolation principle.

5. **The error budget model worked** — Despite a critical incident, we remained within the 30-day SLO error budget, giving confidence in the overall system reliability.
