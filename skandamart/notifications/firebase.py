"""A small client for Firebase Cloud Messaging (firebase.google.com/docs/cloud-messaging)."""
import json
import logging
import threading
from pathlib import Path

import requests
from django.conf import settings
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import service_account

log = logging.getLogger('skandamart.push')
SCOPE = 'https://www.googleapis.com/auth/firebase.messaging'
_lock = threading.Lock()
_loaded = {}  # the credentials, kept so that one access token serves an hour of messages


class PushError(Exception):
    """`gone` means the phone no longer has the app. `retry` means it may work later."""

    def __init__(self, message, gone=False, retry=False):
        super().__init__(message)
        self.gone, self.retry = gone, retry


def credentials():
    value = settings.FIREBASE_CREDENTIALS
    with _lock:
        if value not in _loaded:
            try:
                if value.startswith('{'):
                    details = json.loads(value)
                else:
                    details = json.loads((settings.BASE_DIR / Path(value).expanduser()).read_text())
                _loaded[value] = service_account.Credentials.from_service_account_info(details, scopes=[SCOPE])
            except OSError as error:
                raise PushError(f'The Firebase key file can’t be read: {error.strerror or error}') from error
            except (ValueError, GoogleAuthError) as error:  # never show the contents, which are secret
                raise PushError('FIREBASE_CREDENTIALS isn’t a service account key. Download one from Firebase: Project settings > Service accounts.') from error
        return _loaded[value]


def _token():
    found = credentials()
    with _lock:
        if not found.valid:
            try:
                found.refresh(Request())
            except (GoogleAuthError, requests.RequestException) as error:
                raise PushError(f'Google didn’t accept the Firebase key: {str(error)[:200]}', retry=True) from error
        return found.token


def send(message, only_check=False):
    """Sends one message, to a phone or a topic. Returns Firebase's name for it."""
    url = f'https://fcm.googleapis.com/v1/projects/{credentials().project_id}/messages:send'
    try:
        response = requests.post(url, json={'message': message, 'validate_only': only_check}, headers={'Authorization': f'Bearer {_token()}'}, timeout=10)
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        raise PushError(f'Firebase can’t be reached: {type(error).__name__}', retry=True) from error
    if response.ok:
        return data.get('name', '')
    problem = data.get('error') or {}
    code = next((d['errorCode'] for d in problem.get('details', []) if 'errorCode' in d), problem.get('status', ''))
    raise PushError(
        f'{problem.get("message") or "No reason given"} ({code or response.status_code})',
        gone=code == 'UNREGISTERED',
        retry=response.status_code == 429 or response.status_code >= 500,
    )
