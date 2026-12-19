from django.apps import AppConfig


class IncidentsConfig(AppConfig):
    name = 'incidents'

    def ready(self):
        from . import checks  # noqa: F401  (registers system checks)
