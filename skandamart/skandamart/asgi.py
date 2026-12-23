"""ASGI entry point: normal pages, and the WebSockets of the live chat."""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'skandamart.settings')
django_app = get_asgi_application()  # must come before anything that uses models

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.db import connections  # noqa: E402
from django.urls import path  # noqa: E402

from support.consumers import ShopperSocket, StaffSocket  # noqa: E402

# This kind of server uses many short-lived threads, so database connections are not kept open.
for database in connections.settings.values():
    database['CONN_MAX_AGE'] = 0

application = ProtocolTypeRouter({
    'http': django_app,
    'websocket': URLRouter([
        path('api/v1/chat/ws/', ShopperSocket.as_asgi()),
        path('admin/chats/ws/', StaffSocket.as_asgi()),
    ]),
})
