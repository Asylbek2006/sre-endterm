from flask import Flask, request, jsonify, Response
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
import requests as http_client
import os
import time

api_gateway_application = Flask(__name__)

AUTH_SERVICE_BASE_URL = os.environ.get('AUTH_SERVICE_URL', 'http://auth-service:5001')
PRODUCT_SERVICE_BASE_URL = os.environ.get('PRODUCT_SERVICE_URL', 'http://product-service:5002')
ORDER_SERVICE_BASE_URL = os.environ.get('ORDER_SERVICE_URL', 'http://order-service:5003')
PAYMENT_SERVICE_BASE_URL = os.environ.get('PAYMENT_SERVICE_URL', 'http://payment-service:5004')
NOTIFICATION_SERVICE_BASE_URL = os.environ.get('NOTIFICATION_SERVICE_URL', 'http://notification-service:5005')
USER_PROFILE_SERVICE_BASE_URL = os.environ.get('USER_PROFILE_SERVICE_URL', 'http://user-profile-service:5006')

UPSTREAM_SERVICE_URL_MAP = {
    'auth': AUTH_SERVICE_BASE_URL,
    'products': PRODUCT_SERVICE_BASE_URL,
    'orders': ORDER_SERVICE_BASE_URL,
    'payments': PAYMENT_SERVICE_BASE_URL,
    'notifications': NOTIFICATION_SERVICE_BASE_URL,
    'profiles': USER_PROFILE_SERVICE_BASE_URL,
}

total_gateway_requests = Counter(
    'api_gateway_requests_total',
    'Total requests routed through API gateway',
    ['http_method', 'upstream_service', 'http_status_code']
)

gateway_request_duration_histogram = Histogram(
    'api_gateway_request_duration_seconds',
    'Total request duration through API gateway including upstream latency',
    ['http_method', 'upstream_service'],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0]
)

total_upstream_errors = Counter(
    'api_gateway_upstream_errors_total',
    'Total upstream service errors encountered by API gateway',
    ['upstream_service', 'error_type']
)


def extract_forwarding_headers_from_request():
    headers_to_forward = {}
    if 'Authorization' in request.headers:
        headers_to_forward['Authorization'] = request.headers['Authorization']
    if 'Content-Type' in request.headers:
        headers_to_forward['Content-Type'] = request.headers['Content-Type']
    return headers_to_forward


def forward_request_to_upstream_service(upstream_base_url, upstream_path, service_name):
    request_start_time = time.time()
    full_upstream_url = f'{upstream_base_url}{upstream_path}'
    forwarded_headers = extract_forwarding_headers_from_request()

    try:
        upstream_response = http_client.request(
            method=request.method,
            url=full_upstream_url,
            headers=forwarded_headers,
            json=request.get_json(silent=True),
            params=request.args,
            timeout=10
        )

        elapsed_seconds = time.time() - request_start_time
        total_gateway_requests.labels(
            http_method=request.method,
            upstream_service=service_name,
            http_status_code=str(upstream_response.status_code)
        ).inc()
        gateway_request_duration_histogram.labels(
            http_method=request.method,
            upstream_service=service_name
        ).observe(elapsed_seconds)

        return Response(
            upstream_response.content,
            status=upstream_response.status_code,
            content_type=upstream_response.headers.get('Content-Type', 'application/json')
        )

    except http_client.exceptions.ConnectionError:
        total_upstream_errors.labels(upstream_service=service_name, error_type='connection_error').inc()
        total_gateway_requests.labels(
            http_method=request.method,
            upstream_service=service_name,
            http_status_code='503'
        ).inc()
        return jsonify({'error': f'{service_name} is unavailable', 'service': service_name}), 503

    except http_client.exceptions.Timeout:
        total_upstream_errors.labels(upstream_service=service_name, error_type='timeout').inc()
        total_gateway_requests.labels(
            http_method=request.method,
            upstream_service=service_name,
            http_status_code='504'
        ).inc()
        return jsonify({'error': f'{service_name} request timed out', 'service': service_name}), 504


@api_gateway_application.route('/health', methods=['GET'])
def check_gateway_health():
    service_health_statuses = {}
    overall_gateway_status = 'healthy'

    for service_name, service_base_url in UPSTREAM_SERVICE_URL_MAP.items():
        try:
            health_check_response = http_client.get(f'{service_base_url}/health', timeout=3)
            service_health_statuses[service_name] = {
                'status': 'up' if health_check_response.status_code == 200 else 'degraded',
                'response_code': health_check_response.status_code
            }
            if health_check_response.status_code != 200:
                overall_gateway_status = 'degraded'
        except Exception:
            service_health_statuses[service_name] = {'status': 'down'}
            overall_gateway_status = 'degraded'

    return jsonify({
        'service': 'api-gateway',
        'status': overall_gateway_status,
        'upstream_services': service_health_statuses
    }), 200


@api_gateway_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@api_gateway_application.route('/api/auth/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_auth_service(remaining_path):
    return forward_request_to_upstream_service(AUTH_SERVICE_BASE_URL, f'/api/auth/{remaining_path}', 'auth')


@api_gateway_application.route('/api/products', methods=['GET', 'POST'])
@api_gateway_application.route('/api/products/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_product_service(remaining_path=''):
    upstream_path = '/api/products' if not remaining_path else f'/api/products/{remaining_path}'
    return forward_request_to_upstream_service(PRODUCT_SERVICE_BASE_URL, upstream_path, 'products')


@api_gateway_application.route('/api/orders', methods=['GET', 'POST'])
@api_gateway_application.route('/api/orders/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_order_service(remaining_path=''):
    upstream_path = '/api/orders' if not remaining_path else f'/api/orders/{remaining_path}'
    return forward_request_to_upstream_service(ORDER_SERVICE_BASE_URL, upstream_path, 'orders')


@api_gateway_application.route('/api/payments', methods=['GET', 'POST'])
@api_gateway_application.route('/api/payments/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_payment_service(remaining_path=''):
    upstream_path = '/api/payments' if not remaining_path else f'/api/payments/{remaining_path}'
    return forward_request_to_upstream_service(PAYMENT_SERVICE_BASE_URL, upstream_path, 'payments')


@api_gateway_application.route('/api/notifications', methods=['GET', 'POST'])
@api_gateway_application.route('/api/notifications/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_notification_service(remaining_path=''):
    upstream_path = '/api/notifications' if not remaining_path else f'/api/notifications/{remaining_path}'
    return forward_request_to_upstream_service(NOTIFICATION_SERVICE_BASE_URL, upstream_path, 'notifications')


@api_gateway_application.route('/api/profiles', methods=['GET', 'POST'])
@api_gateway_application.route('/api/profiles/<path:remaining_path>', methods=['GET', 'POST', 'PUT', 'DELETE'])
def proxy_to_user_profile_service(remaining_path=''):
    upstream_path = '/api/profiles' if not remaining_path else f'/api/profiles/{remaining_path}'
    return forward_request_to_upstream_service(USER_PROFILE_SERVICE_BASE_URL, upstream_path, 'profiles')


if __name__ == '__main__':
    api_gateway_application.run(host='0.0.0.0', port=5000, debug=False)
