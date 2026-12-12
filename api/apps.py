from django.apps import AppConfig


class ApiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'api'

    def ready(self):
        # Cache invalidation on writes. (api/signals.py is intentionally not
        # imported: vendor earnings are computed in vendashviews.vendor_earnings.)
        from . import cache_signals
        cache_signals.connect()
