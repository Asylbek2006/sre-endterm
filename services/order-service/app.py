from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import redis
import json
import os
import time

order_processing_application = Flask(__name__)

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'order_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

REDIS_HOST = os.environ.get('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

SIMULATE_DATABASE_FAILURE = os.environ.get('SIMULATE_DATABASE_FAILURE', 'false').lower() == 'true'

total_http_requests = Counter(
    'order_service_http_requests_total',
    'Total HTTP requests received by order service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'order_service_request_duration_seconds',
    'HTTP request processing duration for order service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

active_orders_gauge = Gauge(
    'order_service_active_orders_count',
    'Current number of orders with pending or processing status'
)

total_orders_placed = Counter(
    'order_service_orders_placed_total',
    'Total number of orders placed'
)

total_orders_by_status = Counter(
    'order_service_orders_by_status_total',
    'Total orders grouped by final status',
    ['order_status']
)


def open_database_connection():
    if SIMULATE_DATABASE_FAILURE:
        raise psycopg2.OperationalError('Simulated database connection failure for incident exercise')
    return psycopg2.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        dbname=DATABASE_NAME,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD
    )


def open_redis_connection():
    return redis.Redis(host=REDIS_HOST, port=REDIS_PORT, decode_responses=True)


def publish_order_event_to_redis(event_type, order_data):
    try:
        redis_client = open_redis_connection()
        event_payload = json.dumps({'event_type': event_type, 'order': order_data})
        redis_client.publish('order_events', event_payload)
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
                CREATE TABLE IF NOT EXISTS customer_orders (
                    order_id SERIAL PRIMARY KEY,
                    customer_user_id INTEGER NOT NULL,
                    order_status VARCHAR(50) DEFAULT 'pending',
                    total_amount DECIMAL(10, 2) NOT NULL,
                    shipping_address TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            db_cursor.execute('''
                CREATE TABLE IF NOT EXISTS order_line_items (
                    line_item_id SERIAL PRIMARY KEY,
                    order_id INTEGER REFERENCES customer_orders(order_id) ON DELETE CASCADE,
                    product_id INTEGER NOT NULL,
                    product_name VARCHAR(255) NOT NULL,
                    quantity INTEGER NOT NULL,
                    unit_price_at_order_time DECIMAL(10, 2) NOT NULL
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


@order_processing_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'order-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception as error:
        health_payload = {
            'service': 'order-service',
            'status': 'unhealthy',
            'database': 'disconnected',
            'error': str(error)
        }
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@order_processing_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@order_processing_application.route('/api/orders', methods=['GET'])
def fetch_all_orders():
    request_start_time = time.time()
    customer_user_id_filter = request.args.get('customer_user_id', type=int)
    status_filter = request.args.get('status')

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)

        query_conditions = []
        query_parameters = []

        if customer_user_id_filter:
            query_conditions.append('customer_user_id = %s')
            query_parameters.append(customer_user_id_filter)

        if status_filter:
            query_conditions.append('order_status = %s')
            query_parameters.append(status_filter)

        base_query = 'SELECT * FROM customer_orders'
        if query_conditions:
            base_query += ' WHERE ' + ' AND '.join(query_conditions)
        base_query += ' ORDER BY created_at DESC'

        db_cursor.execute(base_query, query_parameters)
        order_records = db_cursor.fetchall()
        db_cursor.close()
        db_conn.close()

        orders_list = []
        for order_row in order_records:
            order_dict = dict(order_row)
            order_dict['total_amount'] = float(order_dict['total_amount'])
            order_dict['created_at'] = order_dict['created_at'].isoformat()
            order_dict['updated_at'] = order_dict['updated_at'].isoformat()
            orders_list.append(order_dict)

        record_request_metrics('GET', '/api/orders', 200, time.time() - request_start_time)
        return jsonify({'orders': orders_list, 'total_count': len(orders_list)}), 200

    except psycopg2.OperationalError as db_error:
        record_request_metrics('GET', '/api/orders', 503, time.time() - request_start_time)
        return jsonify({'error': 'Database connection failed', 'details': str(db_error)}), 503
    except Exception:
        record_request_metrics('GET', '/api/orders', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@order_processing_application.route('/api/orders/<int:order_id>', methods=['GET'])
def fetch_single_order_with_items(order_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)

        db_cursor.execute('SELECT * FROM customer_orders WHERE order_id = %s', (order_id,))
        order_record = db_cursor.fetchone()

        if not order_record:
            db_cursor.close()
            db_conn.close()
            record_request_metrics('GET', '/api/orders/{id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Order not found'}), 404

        db_cursor.execute('SELECT * FROM order_line_items WHERE order_id = %s', (order_id,))
        line_item_records = db_cursor.fetchall()
        db_cursor.close()
        db_conn.close()

        order_data = dict(order_record)
        order_data['total_amount'] = float(order_data['total_amount'])
        order_data['created_at'] = order_data['created_at'].isoformat()
        order_data['updated_at'] = order_data['updated_at'].isoformat()

        line_items = []
        for item_row in line_item_records:
            item_dict = dict(item_row)
            item_dict['unit_price_at_order_time'] = float(item_dict['unit_price_at_order_time'])
            line_items.append(item_dict)
        order_data['line_items'] = line_items

        record_request_metrics('GET', '/api/orders/{id}', 200, time.time() - request_start_time)
        return jsonify(order_data), 200

    except psycopg2.OperationalError as db_error:
        record_request_metrics('GET', '/api/orders/{id}', 503, time.time() - request_start_time)
        return jsonify({'error': 'Database connection failed', 'details': str(db_error)}), 503
    except Exception:
        record_request_metrics('GET', '/api/orders/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@order_processing_application.route('/api/orders', methods=['POST'])
def place_new_customer_order():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/orders', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    required_fields = ['customer_user_id', 'line_items']
    missing_fields = [field for field in required_fields if not request_body.get(field)]
    if missing_fields:
        record_request_metrics('POST', '/api/orders', 400, time.time() - request_start_time)
        return jsonify({'error': f'Missing required fields: {missing_fields}'}), 400

    customer_user_id = request_body['customer_user_id']
    line_items_data = request_body['line_items']
    shipping_address = request_body.get('shipping_address', '')

    if not line_items_data:
        record_request_metrics('POST', '/api/orders', 400, time.time() - request_start_time)
        return jsonify({'error': 'Order must contain at least one line item'}), 400

    total_order_amount = sum(
        item.get('quantity', 1) * item.get('unit_price', 0)
        for item in line_items_data
    )

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()

        db_cursor.execute(
            '''INSERT INTO customer_orders (customer_user_id, total_amount, shipping_address)
               VALUES (%s, %s, %s) RETURNING order_id, created_at''',
            (customer_user_id, total_order_amount, shipping_address)
        )
        new_order_record = db_cursor.fetchone()
        new_order_id = new_order_record[0]
        new_order_created_at = new_order_record[1]

        for line_item in line_items_data:
            db_cursor.execute(
                '''INSERT INTO order_line_items (order_id, product_id, product_name, quantity, unit_price_at_order_time)
                   VALUES (%s, %s, %s, %s, %s)''',
                (
                    new_order_id,
                    line_item.get('product_id', 0),
                    line_item.get('product_name', 'Unknown Product'),
                    line_item.get('quantity', 1),
                    line_item.get('unit_price', 0)
                )
            )

        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_orders_placed.inc()
        active_orders_gauge.inc()

        order_event_data = {
            'order_id': new_order_id,
            'customer_user_id': customer_user_id,
            'total_amount': float(total_order_amount)
        }
        publish_order_event_to_redis('order_placed', order_event_data)

        record_request_metrics('POST', '/api/orders', 201, time.time() - request_start_time)
        return jsonify({
            'order_id': new_order_id,
            'customer_user_id': customer_user_id,
            'total_amount': float(total_order_amount),
            'order_status': 'pending',
            'created_at': new_order_created_at.isoformat()
        }), 201

    except psycopg2.OperationalError as db_error:
        record_request_metrics('POST', '/api/orders', 503, time.time() - request_start_time)
        return jsonify({'error': 'Database connection failed', 'details': str(db_error)}), 503
    except Exception:
        record_request_metrics('POST', '/api/orders', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@order_processing_application.route('/api/orders/<int:order_id>/status', methods=['PUT'])
def update_order_fulfillment_status(order_id):
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body or not request_body.get('order_status'):
        record_request_metrics('PUT', '/api/orders/{id}/status', 400, time.time() - request_start_time)
        return jsonify({'error': 'order_status field is required'}), 400

    allowed_order_statuses = ['pending', 'processing', 'shipped', 'delivered', 'cancelled']
    new_order_status = request_body['order_status']

    if new_order_status not in allowed_order_statuses:
        record_request_metrics('PUT', '/api/orders/{id}/status', 400, time.time() - request_start_time)
        return jsonify({'error': f'Invalid status. Allowed values: {allowed_order_statuses}'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''UPDATE customer_orders
               SET order_status = %s, updated_at = CURRENT_TIMESTAMP
               WHERE order_id = %s RETURNING order_id''',
            (new_order_status, order_id)
        )
        updated_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        if not updated_record:
            record_request_metrics('PUT', '/api/orders/{id}/status', 404, time.time() - request_start_time)
            return jsonify({'error': 'Order not found'}), 404

        total_orders_by_status.labels(order_status=new_order_status).inc()
        if new_order_status in ['delivered', 'cancelled']:
            active_orders_gauge.dec()

        record_request_metrics('PUT', '/api/orders/{id}/status', 200, time.time() - request_start_time)
        return jsonify({'message': 'Order status updated', 'order_id': order_id, 'order_status': new_order_status}), 200

    except psycopg2.OperationalError as db_error:
        record_request_metrics('PUT', '/api/orders/{id}/status', 503, time.time() - request_start_time)
        return jsonify({'error': 'Database connection failed', 'details': str(db_error)}), 503
    except Exception:
        record_request_metrics('PUT', '/api/orders/{id}/status', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


initialize_database_schema()

if __name__ == '__main__':
    order_processing_application.run(host='0.0.0.0', port=5003, debug=False)
