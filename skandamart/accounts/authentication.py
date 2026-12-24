from django.conf import settings
from django.utils import timezone
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication

from .models import AuthToken


def read_token(request):
    """The app sends a header. The website sends a cookie that scripts cannot read."""
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        return header[7:]
    return request.COOKIES.get(settings.CUSTOMER_COOKIE)


class CustomerTokenAuthentication(BaseAuthentication):
    def authenticate(self, request):
        token = read_token(request)
        if not token:
            return None
        found = (
            AuthToken.objects.select_related('user')
            .filter(digest=AuthToken.hash(token), expires_at__gt=timezone.now(), user__is_active=True)
            .first()
        )
        if not found:
            return None
        found.renew()
        return found.user, found

    def authenticate_header(self, request):
        return 'Bearer'


class CustomerTokenScheme(OpenApiAuthenticationExtension):
    target_class = CustomerTokenAuthentication
    name = 'customerToken'

    def get_security_definition(self, auto_schema):
        return {'type': 'http', 'scheme': 'bearer'}
