#!/bin/bash

set -e

BOLD='\033[1m'
RED='\033[0;31m'
YELLOW='\033[0;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
RESET='\033[0m'

ORDER_SERVICE_CONTAINER_NAME="sre_order_service"

print_banner() {
  echo -e "${RED}${BOLD}"
  echo "╔══════════════════════════════════════════════════════════╗"
  echo "║         SRE INCIDENT SIMULATION — ORDER SERVICE          ║"
  echo "║              Database Connection Failure                  ║"
  echo "╚══════════════════════════════════════════════════════════╝"
  echo -e "${RESET}"
}

print_step() {
  local step_number="$1"
  local step_description="$2"
  echo -e "\n${CYAN}${BOLD}[STEP $step_number]${RESET} ${step_description}"
}

verify_order_service_is_running() {
  if ! docker ps --format '{{.Names}}' | grep -q "^${ORDER_SERVICE_CONTAINER_NAME}$"; then
    echo -e "${RED}ERROR: Order service container '${ORDER_SERVICE_CONTAINER_NAME}' is not running.${RESET}"
    echo "Please start the platform first: docker compose up -d"
    exit 1
  fi
}

check_current_order_service_health() {
  local health_response
  health_response=$(curl -s -o /dev/null -w "%{http_code}" http://localhost:5003/health 2>/dev/null || echo "000")
  echo "$health_response"
}

trigger_database_connection_failure() {
  docker exec "${ORDER_SERVICE_CONTAINER_NAME}" sh -c "
    kill -SIGTERM 1 2>/dev/null || true
  " 2>/dev/null || true

  docker update \
    --env-add SIMULATE_DATABASE_FAILURE=true \
    "${ORDER_SERVICE_CONTAINER_NAME}" 2>/dev/null || \
  docker compose stop order-service && \
  SIMULATE_DATABASE_FAILURE=true docker compose up -d order-service
}

send_test_requests_to_failing_service() {
  local failed_request_count=0
  local total_test_requests=5

  echo -e "\n${YELLOW}Sending ${total_test_requests} test requests to Order Service...${RESET}"

  for request_number in $(seq 1 $total_test_requests); do
    local response_code
    response_code=$(curl -s -o /dev/null -w "%{http_code}" \
      -X GET http://localhost:5003/api/orders 2>/dev/null || echo "000")

    if [ "$response_code" != "200" ]; then
      failed_request_count=$((failed_request_count + 1))
      echo -e "  Request $request_number: ${RED}HTTP $response_code — FAILED${RESET}"
    else
      echo -e "  Request $request_number: ${GREEN}HTTP $response_code — OK${RESET}"
    fi
    sleep 0.5
  done

  echo -e "\n${YELLOW}Result: $failed_request_count/$total_test_requests requests failed${RESET}"
}

print_banner

print_step 1 "Verifying system state before incident simulation"
verify_order_service_is_running
initial_health_code=$(check_current_order_service_health)
echo -e "  Order Service health check: HTTP ${GREEN}${initial_health_code}${RESET}"
echo -e "  Timestamp: $(date -u '+%Y-%m-%dT%H:%M:%SZ')"

print_step 2 "Triggering database connection failure (SIMULATE_DATABASE_FAILURE=true)"
echo -e "  ${RED}Injecting fault into Order Service...${RESET}"

docker compose -f "$(dirname "$0")/../docker-compose.yml" stop order-service
sleep 2
SIMULATE_DATABASE_FAILURE=true docker compose -f "$(dirname "$0")/../docker-compose.yml" up -d order-service
sleep 5

echo -e "  ${RED}Fault injected. Order Service database connection will now fail.${RESET}"

print_step 3 "Detecting impact — sending requests to affected service"
send_test_requests_to_failing_service

print_step 4 "Checking Prometheus alert status"
echo -e "  Open Prometheus at ${CYAN}http://localhost:9090${RESET}"
echo -e "  Query: ${CYAN}rate(order_service_http_requests_total{http_status_code=\"503\"}[5m])${RESET}"
echo -e "  Alert 'OrderServiceDatabaseFailure' should be FIRING"

print_step 5 "Checking Grafana dashboard"
echo -e "  Open Grafana at ${CYAN}http://localhost:3000${RESET} (admin/admin)"
echo -e "  Navigate to: SRE Platform > SRE Platform Overview"
echo -e "  Observe: Error Rate metric rising, Service Health card showing 'Unhealthy'"

echo -e "\n${RED}${BOLD}INCIDENT ACTIVE${RESET}"
echo -e "${YELLOW}Order Service is now in a degraded state.${RESET}"
echo -e "Run ${CYAN}./recover-order-service.sh${RESET} to resolve the incident.\n"
echo -e "Incident start time: ${BOLD}$(date -u '+%Y-%m-%dT%H:%M:%SZ')${RESET}"
