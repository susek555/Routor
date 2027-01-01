import firebase_admin
from firebase_admin import credentials, messaging

cred = credentials.Certificate("google_firebase_credentials.json")
firebase_admin.initialize_app(cred)


def send_push_notification(device_token: str, title: str, body: str, task_id: str):
    message = messaging.Message(
        data={
            "taskId": task_id,
            "title": title,
            "body": body,
        },
        android=messaging.AndroidConfig(priority="high"),
        token=device_token,
    )
    response = messaging.send(message)
    print(f"Successfully sent FCM data message: {response}")
