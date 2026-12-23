"""A small client for Fast2SMS's WhatsApp API (docs.fast2sms.com)."""
import logging

import requests
from django.conf import settings

log = logging.getLogger('skandamart.whatsapp')
API = 'https://www.fast2sms.com/dev'


class WhatsAppError(Exception):
    pass


def _reason(data, status):
    """Fast2SMS sends its messages as text or as a list, and Meta's errors inside "error"."""
    message = data.get('message') or data.get('error') or ''
    if isinstance(message, dict):
        message = message.get('message', '')
    if isinstance(message, list):
        message = ' '.join(map(str, message))
    code = data.get('status_code')
    return f'{message or "No reason given"} ({f"code {code}" if code else f"HTTP {status}"})'


def _call(method, path, **options):
    try:
        response = requests.request(method, f'{API}/{path}', headers={'Authorization': settings.FAST2SMS_API_KEY}, timeout=10, **options)
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        # Only the type: the full text of these errors can hold the address and its values.
        raise WhatsAppError(f'Could not reach Fast2SMS: {type(error).__name__}') from error
    if not isinstance(data, dict):
        raise WhatsAppError(f'Unexpected answer from Fast2SMS (HTTP {response.status_code})')
    # Some errors, such as an empty wallet, arrive with HTTP 200.
    if not response.ok or data.get('error') or False in (data.get('return'), data.get('status'), data.get('success')):
        raise WhatsAppError(_reason(data, response.status_code))
    return data


def send_template(phone, kind, values, is_code=False):
    """
    Sends an approved template and returns the id that delivery reports use.
    `kind` is a key of WHATSAPP['TEMPLATES'].
    """
    config = settings.WHATSAPP
    template = config['TEMPLATES'][kind]
    if not template:
        raise WhatsAppError(f'No template is set for {kind}.')
    text = [{'type': 'text', 'text': str(v)} for v in values]
    components = [{'type': 'body', 'parameters': text}]
    if is_code:  # authentication templates carry the code again in their Copy code button
        components.append({'type': 'button', 'sub_type': 'url', 'index': '0', 'parameters': text})
    # This address takes everything in the body, so codes never show up in web addresses or logs.
    data = _call('POST', f'whatsapp/{config["API_VERSION"]}/{config["PHONE_NUMBER_ID"]}/messages', json={
        'messaging_product': 'whatsapp', 'recipient_type': 'individual', 'to': f'+91{phone}', 'type': 'template',
        'template': {'name': template, 'language': {'code': config['LANGUAGE']}, 'components': components},
    })
    sent = (data.get('messages') or [{}])[0]
    message_id = data.get('request_id') or sent.get('id')
    if not message_id:
        raise WhatsAppError('Fast2SMS did not confirm the message.')
    return str(message_id)


def send_login_code(phone, code):
    if not settings.WHATSAPP_LIVE:
        print(f'\n  [login test mode] Code for +91 {phone}: {code}\n', flush=True)
        return
    send_template(phone, 'login_code', [code], is_code=True)


def get_numbers():
    """Every WhatsApp number on the Fast2SMS account, with its templates."""
    return _call('GET', 'dlt_manager/whatsapp', params={'type': 'template'}).get('data') or []


def create_webhook(url, secret):
    """Asks Fast2SMS to send delivery reports to `url`, with our secret in the Authorization header."""
    return _call('POST', 'webhook/v2/whatsapp', json={
        'name': 'SkandaMart delivery reports', 'url': url, 'method': 'POST', 'content_type': 'application/json', 'status': 'active', 'event': 'all',
        'template': 'custom', 'payload_type': 'SIMPLIFIED', 'payload_transform': 'standard',
        'identity_id': settings.WHATSAPP['PHONE_NUMBER_ID'], 'headers': {'Authorization': secret},
    })
