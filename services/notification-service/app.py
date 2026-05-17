from flask import Flask, request, jsonify
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
import psycopg2
import psycopg2.extras
import redis
import json
import os
import time
import threading

notification_delivery_application = Flask(__name__)

DATABASE_HOST = os.environ.get('DATABASE_HOST', 'localhost')
DATABASE_PORT = int(os.environ.get('DATABASE_PORT', '5432'))
DATABASE_NAME = os.environ.get('DATABASE_NAME', 'notification_db')
DATABASE_USER = os.environ.get('DATABASE_USER', 'sre_user')
DATABASE_PASSWORD = os.environ.get('DATABASE_PASSWORD', 'sre_password_2024')

REDIS_HOST = os.environ.get('REDIS_HOST', 'localhost')
REDIS_PORT = int(os.environ.get('REDIS_PORT', '6379'))

total_http_requests = Counter(
    'notification_service_http_requests_total',
    'Total HTTP requests received by notification service',
    ['http_method', 'endpoint_path', 'http_status_code']
)

http_request_duration_histogram = Histogram(
    'notification_service_request_duration_seconds',
    'HTTP request processing duration for notification service',
    ['http_method', 'endpoint_path'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5]
)

total_notifications_sent = Counter(
    'notification_service_notifications_sent_total',
    'Total notifications sent',
    ['notification_type']
)

unread_notifications_gauge = Gauge(
    'notification_service_unread_notifications_count',
    'Current number of unread notifications across all users'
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


def initialize_database_schema():
    max_retry_attempts = 10
    seconds_between_retries = 3

    for attempt_number in range(max_retry_attempts):
        try:
            db_conn = open_database_connection()
            db_cursor = db_conn.cursor()
            db_cursor.execute('''
                CREATE TABLE IF NOT EXISTS user_notifications (
                    notification_id SERIAL PRIMARY KEY,
                    recipient_user_id INTEGER NOT NULL,
                    notification_type VARCHAR(50) NOT NULL,
                    message_subject VARCHAR(255),
                    message_content TEXT NOT NULL,
                    is_read BOOLEAN DEFAULT FALSE,
                    source_event_type VARCHAR(100),
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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


def save_notification_to_database(recipient_user_id, notification_type, message_subject, message_content, source_event_type=None):
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            '''INSERT INTO user_notifications (recipient_user_id, notification_type, message_subject, message_content, source_event_type)
               VALUES (%s, %s, %s, %s, %s) RETURNING notification_id''',
            (recipient_user_id, notification_type, message_subject, message_content, source_event_type)
        )
        notification_id = db_cursor.fetchone()[0]
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        total_notifications_sent.labels(notification_type=notification_type).inc()
        unread_notifications_gauge.inc()
        return notification_id
    except Exception:
        return None


def handle_incoming_order_event(order_event_data):
    customer_user_id = order_event_data.get('customer_user_id', 1)
    order_id = order_event_data.get('order_id')
    event_type = order_event_data.get('event_type', 'order_placed')

    if event_type == 'order_placed':
        save_notification_to_database(
            recipient_user_id=customer_user_id,
            notification_type='order_confirmation',
            message_subject=f'Order #{order_id} Confirmed',
            message_content=f'Your order #{order_id} has been placed successfully. Total: ${order_event_data.get("total_amount", 0):.2f}',
            source_event_type=event_type
        )


def handle_incoming_payment_event(payment_event_data):
    customer_user_id = payment_event_data.get('customer_user_id', 1)
    transaction_id = payment_event_data.get('transaction_id')
    payment_status = payment_event_data.get('status')
    event_type = payment_event_data.get('event_type', 'payment_processed')

    if payment_status == 'completed':
        save_notification_to_database(
            recipient_user_id=customer_user_id,
            notification_type='payment_success',
            message_subject=f'Payment Successful - Transaction #{transaction_id}',
            message_content=f'Your payment of ${payment_event_data.get("amount", 0):.2f} was processed successfully.',
            source_event_type=event_type
        )
    elif payment_status == 'failed':
        save_notification_to_database(
            recipient_user_id=customer_user_id,
            notification_type='payment_failure',
            message_subject=f'Payment Failed - Transaction #{transaction_id}',
            message_content='Your payment could not be processed. Please try again or use a different payment method.',
            source_event_type=event_type
        )


def start_redis_event_subscriber():
    def redis_subscription_listener():
        while True:
            try:
                redis_client = open_redis_connection()
                subscriber = redis_client.pubsub()
                subscriber.subscribe('order_events', 'payment_events')

                for incoming_message in subscriber.listen():
                    if incoming_message['type'] != 'message':
                        continue

                    channel_name = incoming_message['channel']
                    event_data = json.loads(incoming_message['data'])

                    if channel_name == 'order_events':
                        handle_incoming_order_event(event_data)
                    elif channel_name == 'payment_events':
                        handle_incoming_payment_event(event_data)

            except Exception:
                time.sleep(5)

    subscriber_thread = threading.Thread(target=redis_subscription_listener, daemon=True)
    subscriber_thread.start()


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


@notification_delivery_application.route('/health', methods=['GET'])
def check_service_health():
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_conn.close()
        health_payload = {'service': 'notification-service', 'status': 'healthy', 'database': 'connected'}
        response_code = 200
    except Exception:
        health_payload = {'service': 'notification-service', 'status': 'unhealthy', 'database': 'disconnected'}
        response_code = 503
    record_request_metrics('GET', '/health', response_code, time.time() - request_start_time)
    return jsonify(health_payload), response_code


@notification_delivery_application.route('/metrics', methods=['GET'])
def expose_prometheus_metrics():
    return generate_latest(), 200, {'Content-Type': CONTENT_TYPE_LATEST}


@notification_delivery_application.route('/api/notifications', methods=['POST'])
def send_direct_notification():
    request_start_time = time.time()
    request_body = request.get_json()

    if not request_body:
        record_request_metrics('POST', '/api/notifications', 400, time.time() - request_start_time)
        return jsonify({'error': 'Request body is required'}), 400

    required_fields = ['recipient_user_id', 'notification_type', 'message_content']
    missing_fields = [field for field in required_fields if not request_body.get(field)]
    if missing_fields:
        record_request_metrics('POST', '/api/notifications', 400, time.time() - request_start_time)
        return jsonify({'error': f'Missing required fields: {missing_fields}'}), 400

    notification_id = save_notification_to_database(
        recipient_user_id=request_body['recipient_user_id'],
        notification_type=request_body['notification_type'],
        message_subject=request_body.get('message_subject', ''),
        message_content=request_body['message_content'],
        source_event_type='direct_api'
    )

    if not notification_id:
        record_request_metrics('POST', '/api/notifications', 500, time.time() - request_start_time)
        return jsonify({'error': 'Failed to save notification'}), 500

    record_request_metrics('POST', '/api/notifications', 201, time.time() - request_start_time)
    return jsonify({'notification_id': notification_id, 'message': 'Notification sent successfully'}), 201


@notification_delivery_application.route('/api/notifications/<int:user_id>', methods=['GET'])
def fetch_notifications_for_user(user_id):
    request_start_time = time.time()
    unread_only_filter = request.args.get('unread_only', 'false').lower() == 'true'

    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor(cursor_factory=psycopg2.extras.DictCursor)

        if unread_only_filter:
            db_cursor.execute(
                'SELECT * FROM user_notifications WHERE recipient_user_id = %s AND is_read = FALSE ORDER BY sent_at DESC',
                (user_id,)
            )
        else:
            db_cursor.execute(
                'SELECT * FROM user_notifications WHERE recipient_user_id = %s ORDER BY sent_at DESC LIMIT 50',
                (user_id,)
            )

        notification_records = db_cursor.fetchall()
        db_cursor.close()
        db_conn.close()

        notifications_list = []
        for notification_row in notification_records:
            notification_dict = dict(notification_row)
            notification_dict['sent_at'] = notification_dict['sent_at'].isoformat()
            notifications_list.append(notification_dict)

        record_request_metrics('GET', '/api/notifications/{user_id}', 200, time.time() - request_start_time)
        return jsonify({'notifications': notifications_list, 'total_count': len(notifications_list)}), 200

    except Exception:
        record_request_metrics('GET', '/api/notifications/{user_id}', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


@notification_delivery_application.route('/api/notifications/<int:notification_id>/read', methods=['PUT'])
def mark_notification_as_read(notification_id):
    request_start_time = time.time()
    try:
        db_conn = open_database_connection()
        db_cursor = db_conn.cursor()
        db_cursor.execute(
            'UPDATE user_notifications SET is_read = TRUE WHERE notification_id = %s RETURNING notification_id',
            (notification_id,)
        )
        updated_record = db_cursor.fetchone()
        db_conn.commit()
        db_cursor.close()
        db_conn.close()

        if not updated_record:
            record_request_metrics('PUT', '/api/notifications/{id}/read', 404, time.time() - request_start_time)
            return jsonify({'error': 'Notification not found'}), 404

        unread_notifications_gauge.dec()
        record_request_metrics('PUT', '/api/notifications/{id}/read', 200, time.time() - request_start_time)
        return jsonify({'message': 'Notification marked as read', 'notification_id': notification_id}), 200

    except Exception:
        record_request_metrics('PUT', '/api/notifications/{id}/read', 500, time.time() - request_start_time)
        return jsonify({'error': 'Internal server error'}), 500


initialize_database_schema()
start_redis_event_subscriber()

if __name__ == '__main__':
    notification_delivery_application.run(host='0.0.0.0', port=5005, debug=False)
