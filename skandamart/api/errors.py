"""Every error leaves the API as {"error": "a sentence to show", "fields": {...}}."""
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.views import exception_handler

from accounts.codes import CodeError
from orders.services import OrderError


def _first(detail):
    while isinstance(detail, (list, dict)):
        detail = next(iter(detail.values() if isinstance(detail, dict) else detail), '')
    return str(detail)


def handle_error(error, context):
    if isinstance(error, (CodeError, OrderError)):
        return Response({'error': error.message, **error.extra}, status=error.status)
    response = exception_handler(error, context)
    if response is None:
        return None
    if isinstance(error, exceptions.ValidationError):
        fields = {k: _first(v) for k, v in error.detail.items()} if isinstance(error.detail, dict) else {}
        response.data = {'error': _first(error.detail), 'fields': fields}
    elif isinstance(error, (exceptions.NotAuthenticated, exceptions.AuthenticationFailed)):
        response.data = {'error': 'Please log in again.'}
    elif response.status_code == 404:
        response.data = {'error': 'We couldn’t find that.'}
    else:
        response.data = {'error': _first(error.detail) if isinstance(error, exceptions.APIException) else 'Something went wrong.'}
    return response
