from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import os
import time

user_profile_application = Flask(__name__)

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'profile_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

total_http_requests = Counter(
    'user_profile_service_http_requests_total',
    'Total HTTP requests received by user profile service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'user_profile_service_request_duration_seconds',
    'HTTP request processing duration for user profile service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

total_profile_updates = Counter(
    'user_profile_service_profile_updates_total',
    'Total number of profile update operations'
)

total_profile_creations = Counter(
    'user_profile_service_profile_creations_total',
    'Total number of new profile creations'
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
                CREATE TABLE IF NOT EXISTS user_profiles (
                    profile_id SERIAL PRIMARY KEY,
                    user_id INTEGER UNIQUE NOT NULL,
                    full_name VARCHAR(255),
                    email_address VARCHAR(255),
                    phone_number VARCHAR(50),
                    street_address TEXT,
                    city VARCHAR(100),
                    country VARCHAR(100),
                    date_of_birth DATE,
                    profile_picture_url TEXT,
                    bio TEXT,
                    profile_created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    profile_updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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


@user_profile_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'user-profile-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception:
        health_payload = {'service': 'user-profile-service', 'status': 'unhealthy', 'database': 'disconnected'}
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@user_profile_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@user_profile_application.route('/api/profiles', methods=['POST'])
def create_user_profile():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body or not request_body.get('user_id'):
        record_request_metrics('POST', '/api/profiles', 400, time.time() - request_start_time)
        return jsonify({'error': 'user_id is required'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''INSERT INTO user_profiles (user_id, full_name, email_address, phone_number, street_address, city, country)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               RETURNING profile_id, user_id, profile_created_at''',
            (
                request_body['user_id'],
                request_body.get('full_name', ''),
                request_body.get('email_address', ''),
                request_body.get('phone_number', ''),
                request_body.get('street_address', ''),
                request_body.get('city', ''),
                request_body.get('country', '')
            )
        )
        created_profile = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_profile_creations.inc()
        record_request_metrics('POST', '/api/profiles', 201, time.time() - request_start_time)
        return jsonify({
            'profile_id': created_profile[0],
            'user_id': created_profile[1],
            'profile_created_at': created_profile[2].isoformat()
        }), 201

    except psycopg2.IntegrityError:
        record_request_metrics('POST', '/api/profiles', 409, time.time() - request_start_time)
        return jsonify({'error': 'Profile already exists for this user'}), 409
    except Exception:
        record_request_metrics('POST', '/api/profiles', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@user_profile_application.route('/api/profiles/<int:user_id>', methods=['GET'])
def fetch_profile_by_user_id(user_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        db_cursor.execute('SELECT * FROM user_profiles WHERE user_id = %s', (user_id,))
        profile_record = db_cursor.fetchone()
        db_cursor.close()
        db_conn.close()

        if not profile_record:
            record_request_metrics('GET', '/api/profiles/{user_id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Profile not found'}), 404

        profile_data = dict(profile_record)
        profile_data['profile_created_at'] = profile_data['profile_created_at'].isoformat()
        profile_data['profile_updated_at'] = profile_data['profile_updated_at'].isoformat()
        if profile_data.get('date_of_birth'):
            profile_data['date_of_birth'] = profile_data['date_of_birth'].isoformat()

        record_request_metrics('GET', '/api/profiles/{user_id}', 200, time.time() - request_start_time)
        return jsonify(profile_data), 200

    except Exception:
        record_request_metrics('GET', '/api/profiles/{user_id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@user_profile_application.route('/api/profiles/<int:user_id>', methods=['PUT'])
def update_user_profile(user_id):
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('PUT', '/api/profiles/{user_id}', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''UPDATE user_profiles SET
                full_name = COALESCE(%s, full_name),
                email_address = COALESCE(%s, email_address),
                phone_number = COALESCE(%s, phone_number),
                street_address = COALESCE(%s, street_address),
                city = COALESCE(%s, city),
                country = COALESCE(%s, country),
                bio = COALESCE(%s, bio),
                profile_updated_at = CURRENT_TIMESTAMP
               WHERE user_id = %s RETURNING profile_id''',
            (
                request_body.get('full_name'),
                request_body.get('email_address'),
                request_body.get('phone_number'),
                request_body.get('street_address'),
                request_body.get('city'),
                request_body.get('country'),
                request_body.get('bio'),
                user_id
            )
        )
        updated_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        if not updated_record:
            record_request_metrics('PUT', '/api/profiles/{user_id}', 404, time.time() - request_start_time)
            return jsonify({'error': 'Profile not found'}), 404

        total_profile_updates.inc()
        record_request_metrics('PUT', '/api/profiles/{user_id}', 200, time.time() - request_start_time)
        return jsonify({'message': 'Profile updated successfully', 'user_id': user_id}), 200

    except Exception:
        record_request_metrics('PUT', '/api/profiles/{user_id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


initialize_database_schema()

if __name__ == '__main__':
    user_profile_application.run(host='0.0.0.0', port=5006, debug=False)
