from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import bcrypt
import jwt
import os
import time
import datetime

authentication_application = Flask(__name__)

JWT_SECRET_KEY = os.environ.get('JWT_SECRET_KEY', 'sre-endterm-secret-key-change-in-production')
JWT_EXPIRATION_HOURS = int(os.environ.get('JWT_EXPIRATION_HOURS', '24'))

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'auth_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

total_http_requests = Counter(
    'auth_service_http_requests_total',
    'Total HTTP requests received by auth service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'auth_service_request_duration_seconds',
    'HTTP request processing duration for auth service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

total_registered_users = Counter(
    'auth_service_registered_users_total',
    'Total number of successfully registered users'
)

total_successful_logins = Counter(
    'auth_service_successful_logins_total',
    'Total number of successful authentication attempts'
)

total_failed_logins = Counter(
    'auth_service_failed_logins_total',
    'Total number of failed authentication attempts'
)

total_token_validations = Counter(
    'auth_service_token_validations_total',
    'Total number of JWT token validation requests',
    ['validation_result']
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
            database_connection = open_database_connection()
            database_cursor = database_connection.cursor()
            database_cursor.execute('''
                CREATE TABLE IF NOT EXISTS application_users (
                    user_id SERIAL PRIMARY KEY,
                    username VARCHAR(100) UNIQUE NOT NULL,
                    email_address VARCHAR(255) UNIQUE NOT NULL,
                    hashed_password VARCHAR(255) NOT NULL,
                    is_account_active BOOLEAN DEFAULT TRUE,
                    registered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            database_connection.commit()
            database_cursor.close()
            database_connection.close()
            return
        except psycopg2.OperationalError:
            if attempt_number < max_retry_attempts - 1:
                time.sleep(seconds_between_retries)
            else:
                raise


def generate_jwt_access_token(user_id, username):
    expiration_time = datetime.datetime.utcnow() + datetime.timedelta(hours=JWT_EXPIRATION_HOURS)
    token_payload = {
        'user_id': user_id,
        'username': username,
        'exp': expiration_time
    }
    return jwt.encode(token_payload, JWT_SECRET_KEY, algorithm='HS256')


def decode_and_verify_jwt_token(raw_token):
    return jwt.decode(raw_token, JWT_SECRET_KEY, algorithms=['HS256'])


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


@authentication_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'auth-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception:
        health_payload = {'service': 'auth-service', 'status': 'unhealthy', 'database': 'disconnected'}
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@authentication_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@authentication_application.route('/api/auth/register', methods=['POST'])
def register_new_user():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/auth/register', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    required_fields = ['username', 'email', 'password']
    missing_fields = [field for field in required_fields if not request_body.get(field)]
    if missing_fields:
        record_request_metrics('POST', '/api/auth/register', 400, time.time() - request_start_time)
        return jsonify({'error': f'Missing required fields: {missing_fields}'}), 400

    username = request_body['username'].strip()
    email_address = request_body['email'].strip().lower()
    plain_text_password = request_body['password']

    if len(username) < 3:
        record_request_metrics('POST', '/api/auth/register', 400, time.time() - request_start_time)
        return jsonify({'error': 'Username must be at least 3 characters'}), 400

    if len(plain_text_password) < 6:
        record_request_metrics('POST', '/api/auth/register', 400, time.time() - request_start_time)
        return jsonify({'error': 'Password must be at least 6 characters'}), 400

    hashed_password = bcrypt.hashpw(plain_text_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''INSERT INTO application_users (username, email_address, hashed_password)
               VALUES (%s, %s, %s) RETURNING user_id, username, email_address, registered_at''',
            (username, email_address, hashed_password)
        )
        created_user_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_registered_users.inc()
        response_payload = {
            'user_id': created_user_record[0],
            'username': created_user_record[1],
            'email': created_user_record[2],
            'registered_at': created_user_record[3].isoformat()
        }
        record_request_metrics('POST', '/api/auth/register', 201, time.time() - request_start_time)
        return jsonify(response_payload), 201

    except psycopg2.IntegrityError:
        record_request_metrics('POST', '/api/auth/register', 409, time.time() - request_start_time)
        return jsonify({'error': 'Username or email already exists'}), 409
    except Exception:
        record_request_metrics('POST', '/api/auth/register', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@authentication_application.route('/api/auth/login', methods=['POST'])
def authenticate_user_credentials():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/auth/login', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    username = request_body.get('username', '').strip()
    plain_text_password = request_body.get('password', '')

    if not username or not plain_text_password:
        record_request_metrics('POST', '/api/auth/login', 400, time.time() - request_start_time)
        return jsonify({'error': 'Username and password are required'}), 400

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
        db_cursor.execute(
            'SELECT user_id, username, email_address, hashed_password, is_account_active FROM application_users WHERE username = %s',
            (username,)
        )
        matched_user_record = db_cursor.fetchone()
        db_cursor.close()
        db_conn.close()

        if not matched_user_record:
            total_failed_logins.inc()
            record_request_metrics('POST', '/api/auth/login', 401, time.time() - request_start_time)
            return jsonify({'error': 'Invalid username or password'}), 401

        if not matched_user_record['is_account_active']:
            record_request_metrics('POST', '/api/auth/login', 403, time.time() - request_start_time)
            return jsonify({'error': 'Account is disabled'}), 403

        stored_hashed_password = matched_user_record['hashed_password'].encode('utf-8')
        password_is_correct = bcrypt.checkpw(plain_text_password.encode('utf-8'), stored_hashed_password)

        if not password_is_correct:
            total_failed_logins.inc()
            record_request_metrics('POST', '/api/auth/login', 401, time.time() - request_start_time)
            return jsonify({'error': 'Invalid username or password'}), 401

        access_token = generate_jwt_access_token(matched_user_record['user_id'], matched_user_record['username'])
        total_successful_logins.inc()

        response_payload = {
            'access_token': access_token,
            'user_id': matched_user_record['user_id'],
            'username': matched_user_record['username']
        }
        record_request_metrics('POST', '/api/auth/login', 200, time.time() - request_start_time)
        return jsonify(response_payload), 200

    except Exception:
        record_request_metrics('POST', '/api/auth/login', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@authentication_application.route('/api/auth/validate', methods=['GET'])
def validate_bearer_token():
    request_start_time = time.time()
    authorization_header = request.headers.get('Authorization', '')

    if not authorization_header.startswith('Bearer '):
        total_token_validations.labels(validation_result='missing').inc()
        record_request_metrics('GET', '/api/auth/validate', 401, time.time() - request_start_time)
        return jsonify({'error': 'Authorization token required'}), 401

    raw_token = authorization_header[7:]

    try:
        decoded_payload = decode_and_verify_jwt_token(raw_token)
        total_token_validations.labels(validation_result='valid').inc()
        record_request_metrics('GET', '/api/auth/validate', 200, time.time() - request_start_time)
        return jsonify({'valid': True, 'user_id': decoded_payload['user_id'], 'username': decoded_payload['username']}), 200
    except jwt.ExpiredSignatureError:
        total_token_validations.labels(validation_result='expired').inc()
        record_request_metrics('GET', '/api/auth/validate', 401, time.time() - request_start_time)
        return jsonify({'valid': False, 'error': 'Token has expired'}), 401
    except jwt.InvalidTokenError:
        total_token_validations.labels(validation_result='invalid').inc()
        record_request_metrics('GET', '/api/auth/validate', 401, time.time() - request_start_time)
        return jsonify({'valid': False, 'error': 'Invalid token'}), 401


initialize_database_schema()

if __name__ == '__main__':
    authentication_application.run(host='0.0.0.0', port=5001, debug=False)
