from django.apps import AppConfig


class CatalogConfig(AppConfig):
    name = 'catalog'

    def ready(self):
        from . import menu  # noqa: F401  (connects the signals that refresh the category menu)
