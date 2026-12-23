from django.apps import AppConfig


class PanelConfig(AppConfig):
    """The admin panel at /admin/. Every page is drawn by the server, so the shop website carries none of it."""

    name = 'panel'
