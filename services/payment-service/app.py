from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import redis
import json
import os
import time
import random

payment_processing_application = Flask(__name__)

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'payment_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

REDIS_HOST = os.environ.get('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

PAYMENT_FAILURE_SIMULATION_RATE = float(os.environ.get('PAYMENT_FAILURE_SIMULATION_RATE', '0.05'))

total_http_requests = Counter(
    'payment_service_http_requests_total',
    'Total HTTP requests received by payment service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'payment_service_request_duration_seconds',
    'HTTP request processing duration for payment service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

total_payment_transactions = Counter(
    'payment_service_transactions_total',
    'Total payment transactions processed',
    ['transaction_status', 'payment_method']
)

total_payment_revenue = Counter(
    'payment_service_revenue_total',
    'Total payment revenue processed in dollars'
)

pending_payment_transactions = Gauge(
    'payment_service_pending_transactions_count',
    'Current number of pending payment transactions'
)


def open_database_connection():
    return psycopg2.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        dbname=DATABASE_NAME,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD
    )


def open_redis_connection():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)


def publish_payment_event_to_redis(event_type, payment_data):
    try:
        redis_client = open_redis_connection()
        event_payload = json.dumps({'event_type': event_type, 'payment': payment_data})
        redis_client.publish('payment_events', event_payload)
    except Exception:
        pass


def initialize_database_schema():
    max_retry_attempts = 10
    seconds_between_retries = 3

    for attempt_number in range(max_retry_attempts):
        try:
            db_conn = open_database_connection()
            db_cursor = db_conn.cursor()
            db_cursor.execute('''
                CREATE TABLE IF NOT EXISTS payment_transactions (
                    transaction_id SERIAL PRIMARY KEY,
                    order_id INTEGER NOT NULL,
                    customer_user_id INTEGER NOT NULL,
                    amount_paid DECIMAL(10, 2) NOT NULL,
                    payment_method VARCHAR(50) NOT NULL,
                    transaction_status VARCHAR(50) DEFAULT 'pending',
                    failure_reason TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            db_conn.commit()
            db_cursor.close()
            db_conn.close()
            return
        except psycopg2.OperationalError:
            if attempt_number < max_retry_attempts - 1:
                time.sleep(seconds_between_retries)
            else:
                raise


def simulate_payment_gateway_processing(amount, payment_method):
    time.sleep(random.uniform(0.05, 0.2))
    if random.random() < PAYMENT_FAILURE_SIMULATION_RATE:
        return False, 'Payment declined by gateway'
    return True, None


def record_request_metrics(http_method, endpoint_path, status_code, duration_seconds):
    total_http_requests.labels(
        http_method=http_method,
        endpoint_path=endpoint_path,
        http_status_code=str(status_code)
    ).inc()
    http_request_duration_histogram.labels(
        http_method=http_method,
        endpoint_path=endpoint_path
    ).observe(duration_seconds)


@payment_processing_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'payment-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception:
        health_payload = {'service': 'payment-service', 'status': 'unhealthy', 'database': 'disconnected'}
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@payment_processing_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@payment_processing_application.route('/api/payments', methods=['POST'])
def process_payment_transaction():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/payments', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    required_fields = ['order_id', 'customer_user_id', 'amount', 'payment_method']
    missing_fields = [field for field in required_fields if not request_body.get(field)]
    if missing_fields:
        record_request_metrics('POST', '/api/payments', 400, time.time() - request_start_time)
        return jsonify({'error': f'Missing required fields: {missing_fields}'}), 400

    allowed_payment_methods = ['credit_card', 'debit_card', 'bank_transfer', 'digital_wallet']
    payment_method = request_body['payment_method']
    if payment_method not in allowed_payment_methods:
        record_request_metrics('POST', '/api/payments', 400, time.time() - request_start_time)
        return jsonify({'error': f'Invalid payment method. Allowed: {allowed_payment_methods}'}), 400

    order_id = request_body['order_id']
    customer_user_id = request_body['customer_user_id']
    payment_amount = request_body['amount']

    payment_succeeded, failure_reason = simulate_payment_gateway_processing(payment_amount, payment_method)
    transaction_status = 'completed' if payment_succeeded else 'failed'

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''INSERT INTO payment_transactions (order_id, customer_user_id, amount_paid, payment_method, transaction_status, failure_reason)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING transaction_id, processed_at''',
            (order_id, customer_user_id, payment_amount, payment_method, transaction_status, failure_reason)
        )
        created_transaction = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_payment_transactions.labels(
            transaction_status=transaction_status,
            payment_method=payment_method
        ).inc()

        if payment_succeeded:
            total_payment_revenue.inc(payment_amount)

        payment_event_data = {
            'transaction_id': created_transaction[0],
            'order_id': order_id,
            'customer_user_id': customer_user_id,
            'amount': float(payment_amount),
            'status': transaction_status
        }
        publish_payment_event_to_redis('payment_processed', payment_event_data)

        response_status_code = 200 if payment_succeeded else 402
        record_request_metrics('POST', '/api/payments', response_status_code, time.time() - request_start_time)
        return jsonify({
            'transaction_id': created_transaction[0],
            'order_id': order_id,
            'amount': float(payment_amount),
            'transaction_status': transaction_status,
            'payment_method': payment_method,
            'failure_reason': failure_reason,
            'processed_at': created_transaction[1].isoformat()
        }), response_status_code

    except Exception:
        record_request_metrics('POST', '/api/payments', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@payment_processing_application.route('/api/payments/<int:transaction_id>', methods=['GET'])
def fetch_transaction_by_id(transaction_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        db_cursor.execute('SELECT * FROM payment_transactions WHERE transaction_id = %s', (transaction_id,))
        transaction_record = db_cursor.fetchone()
        db_cursor.close()
        db_conn.close()

        if not transaction_record:
            record_request_metrics('GET', '/api/payments/{id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Transaction not found'}), 404

        transaction_data = dict(transaction_record)
        transaction_data['amount_paid'] = float(transaction_data['amount_paid'])
        transaction_data['processed_at'] = transaction_data['processed_at'].isoformat()

        record_request_metrics('GET', '/api/payments/{id}', 200, time.time() - request_start_time)
        return jsonify(transaction_data), 200

    except Exception:
        record_request_metrics('GET', '/api/payments/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@payment_processing_application.route('/api/payments/order/<int:order_id>', methods=['GET'])
def fetch_payments_for_order(order_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        db_cursor.execute(
            'SELECT * FROM payment_transactions WHERE order_id = %s ORDER BY processed_at DESC',
            (order_id,)
        )
        transaction_records = db_cursor.fetchall()
        db_cursor.close()
        db_conn.close()

        transactions_list = []
        for transaction_row in transaction_records:
            transaction_dict = dict(transaction_row)
            transaction_dict['amount_paid'] = float(transaction_dict['amount_paid'])
            transaction_dict['processed_at'] = transaction_dict['processed_at'].isoformat()
            transactions_list.append(transaction_dict)

        record_request_metrics('GET', '/api/payments/order/{id}', 200, time.time() - request_start_time)
        return jsonify({'transactions': transactions_list, 'total_count': len(transactions_list)}), 200

    except Exception:
        record_request_metrics('GET', '/api/payments/order/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


initialize_database_schema()

if __name__ == '__main__':
    payment_processing_application.run(host='0.0.0.0', port=5004, debug=False)
