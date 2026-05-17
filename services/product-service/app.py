from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import os
import time

product_catalog_application = Flask(__name__)

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'product_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

total_http_requests = Counter(
    'product_service_http_requests_total',
    'Total HTTP requests received by product service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'product_service_request_duration_seconds',
    'HTTP request processing duration for product service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

total_products_in_catalog = Gauge(
    'product_service_total_products_in_catalog',
    'Current total number of products in the catalog'
)

total_product_creations = Counter(
    'product_service_products_created_total',
    'Total number of products created'
)

total_product_deletions = Counter(
    'product_service_products_deleted_total',
    'Total number of products deleted'
)


def open_database_connection():
    return psycopg2.connect(
        host=DATABASE_HOST,
        port=DATABASE_PORT,
        dbname=DATABASE_NAME,
        user=DATABASE_USER,
        password=DATABASE_PASSWORD
    )


def initialize_database_schema():
    max_retry_attempts = 10
    seconds_between_retries = 3

    for attempt_number in range(max_retry_attempts):
        try:
            db_conn = open_database_connection()
            db_cursor = db_conn.cursor()
            db_cursor.execute('''
                CREATE TABLE IF NOT EXISTS product_catalog (
                    product_id SERIAL PRIMARY KEY,
                    product_name VARCHAR(255) NOT NULL,
                    product_description TEXT,
                    unit_price DECIMAL(10, 2) NOT NULL,
                    available_stock_quantity INTEGER NOT NULL DEFAULT 0,
                    product_category VARCHAR(100),
                    is_available BOOLEAN DEFAULT TRUE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            db_conn.commit()

            db_cursor.execute('SELECT COUNT(*) FROM product_catalog')
            product_count = db_cursor.fetchone()[0]
            total_products_in_catalog.set(product_count)

            db_cursor.close()
            db_conn.close()
            return
        except psycopg2.OperationalError:
            if attempt_number < max_retry_attempts - 1:
                time.sleep(seconds_between_retries)
            else:
                raise


def seed_initial_product_data():
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute('SELECT COUNT(*) FROM product_catalog')
        existing_product_count = db_cursor.fetchone()[0]

        if existing_product_count == 0:
            sample_products = [
                ('Laptop Pro 15', 'High-performance laptop for professionals', 1299.99, 50, 'Electronics'),
                ('Wireless Mouse', 'Ergonomic wireless mouse with long battery life', 29.99, 200, 'Electronics'),
                ('Standing Desk', 'Adjustable height standing desk for home office', 549.99, 25, 'Furniture'),
                ('Mechanical Keyboard', 'RGB mechanical keyboard with tactile switches', 89.99, 100, 'Electronics'),
                ('Monitor 27"', '4K IPS display with HDR support', 399.99, 75, 'Electronics'),
                ('Office Chair', 'Ergonomic office chair with lumbar support', 249.99, 30, 'Furniture'),
            ]
            for product_name, description, price, stock, category in sample_products:
                db_cursor.execute(
                    '''INSERT INTO product_catalog (product_name, product_description, unit_price, available_stock_quantity, product_category)
                       VALUES (%s, %s, %s, %s, %s)''',
                    (product_name, description, price, stock, category)
                )
            db_conn.commit()

        db_cursor.close()
        db_conn.close()
    except Exception:
        pass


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


@product_catalog_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'product-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception:
        health_payload = {'service': 'product-service', 'status': 'unhealthy', 'database': 'disconnected'}
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@product_catalog_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@product_catalog_application.route('/api/products', methods=['GET'])
def fetch_all_products():
    request_start_time = time.time()
    category_filter = request.args.get('category')
    available_only_filter = request.args.get('available_only', 'false').lower() == 'true'

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)

        query_conditions = []
        query_parameters = []

        if category_filter:
            query_conditions.append('product_category = %s')
            query_parameters.append(category_filter)

        if available_only_filter:
            query_conditions.append('is_available = TRUE AND available_stock_quantity > 0')

        base_query = 'SELECT * FROM product_catalog'
        if query_conditions:
            base_query += ' WHERE ' + ' AND '.join(query_conditions)
        base_query += ' ORDER BY created_at DESC'

        db_cursor.execute(base_query, query_parameters)
        product_records = db_cursor.fetchall()
        db_cursor.close()
        db_conn.close()

        products_list = [dict(row) for row in product_records]
        for product in products_list:
            product['unit_price'] = float(product['unit_price'])
            product['created_at'] = product['created_at'].isoformat()
            product['updated_at'] = product['updated_at'].isoformat()

        record_request_metrics('GET', '/api/products', 200, time.time() - request_start_time)
        return jsonify({'products': products_list, 'total_count': len(products_list)}), 200

    except Exception:
        record_request_metrics('GET', '/api/products', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@product_catalog_application.route('/api/products/<int:product_id>', methods=['GET'])
def fetch_single_product(product_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        db_cursor.execute('SELECT * FROM product_catalog WHERE product_id = %s', (product_id,))
        product_record = db_cursor.fetchone()
        db_cursor.close()
        db_conn.close()

        if not product_record:
            record_request_metrics('GET', '/api/products/{id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Product not found'}), 404

        product_data = dict(product_record)
        product_data['unit_price'] = float(product_data['unit_price'])
        product_data['created_at'] = product_data['created_at'].isoformat()
        product_data['updated_at'] = product_data['updated_at'].isoformat()

        record_request_metrics('GET', '/api/products/{id}', 200, time.time() - request_start_time)
        return jsonify(product_data), 200

    except Exception:
        record_request_metrics('GET', '/api/products/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@product_catalog_application.route('/api/products', methods=['POST'])
def create_new_product():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/products', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    required_fields = ['product_name', 'unit_price']
    missing_fields = [field for field in required_fields if not request_body.get(field)]
    if missing_fields:
        record_request_metrics('POST', '/api/products', 400, time.time() - request_start_time)
        return jsonify({'error': f'Missing required fields: {missing_fields}'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''INSERT INTO product_catalog (product_name, product_description, unit_price, available_stock_quantity, product_category)
               VALUES (%s, %s, %s, %s, %s) RETURNING product_id, product_name, unit_price, created_at''',
            (
                request_body['product_name'],
                request_body.get('product_description', ''),
                request_body['unit_price'],
                request_body.get('available_stock_quantity', 0),
                request_body.get('product_category', 'General')
            )
        )
        created_product = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_product_creations.inc()
        total_products_in_catalog.inc()

        record_request_metrics('POST', '/api/products', 201, time.time() - request_start_time)
        return jsonify({
            'product_id': created_product[0],
            'product_name': created_product[1],
            'unit_price': float(created_product[2]),
            'created_at': created_product[3].isoformat()
        }), 201

    except Exception:
        record_request_metrics('POST', '/api/products', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@product_catalog_application.route('/api/products/<int:product_id>', methods=['PUT'])
def update_existing_product(product_id):
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('PUT', '/api/products/{id}', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''UPDATE product_catalog
               SET product_name = COALESCE(%s, product_name),
                   product_description = COALESCE(%s, product_description),
                   unit_price = COALESCE(%s, unit_price),
                   available_stock_quantity = COALESCE(%s, available_stock_quantity),
                   product_category = COALESCE(%s, product_category),
                   is_available = COALESCE(%s, is_available),
                   updated_at = CURRENT_TIMESTAMP
               WHERE product_id = %s
               RETURNING product_id''',
            (
                request_body.get('product_name'),
                request_body.get('product_description'),
                request_body.get('unit_price'),
                request_body.get('available_stock_quantity'),
                request_body.get('product_category'),
                request_body.get('is_available'),
                product_id
            )
        )
        updated_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        if not updated_record:
            record_request_metrics('PUT', '/api/products/{id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Product not found'}), 404

        record_request_metrics('PUT', '/api/products/{id}', 200, time.time() - request_start_time)
        return jsonify({'message': 'Product updated successfully', 'product_id': product_id}), 200

    except Exception:
        record_request_metrics('PUT', '/api/products/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@product_catalog_application.route('/api/products/<int:product_id>', methods=['DELETE'])
def delete_product_from_catalog(product_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute('DELETE FROM product_catalog WHERE product_id = %s RETURNING product_id', (product_id,))
        deleted_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        if not deleted_record:
            record_request_metrics('DELETE', '/api/products/{id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Product not found'}), 404

        total_product_deletions.inc()
        total_products_in_catalog.dec()

        record_request_metrics('DELETE', '/api/products/{id}', 200, time.time() - request_start_time)
        return jsonify({'message': 'Product deleted successfully', 'product_id': product_id}), 200

    except Exception:
        record_request_metrics('DELETE', '/api/products/{id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


initialize_database_schema()
seed_initial_product_data()

if __name__ == '__main__':
    product_catalog_application.run(host='0.0.0.0', port=5002, debug=False)
