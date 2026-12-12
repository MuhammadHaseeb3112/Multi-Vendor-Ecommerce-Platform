"""Make the WebP thumbnails for products that don't have them yet.

    python manage.py generate_thumbnails          # missing ones only
    python manage.py generate_thumbnails --force  # all of them again

Runs at container start (docker/entrypoint.sh); new uploads are handled on
save (api/cache_signals.py)."""
from django.core.management.base import BaseCommand

from api.images import generate_thumbnails
from api.models import Product


class Command(BaseCommand):
    help = "Generate WebP thumbnails for product images."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Regenerate existing thumbnails too.")

    def handle(self, *args, force=False, **options):
        made = 0
        for product in Product.all_objects.exclude(image="").iterator():
            if generate_thumbnails(product, force=force):
                made += 1
        self.stdout.write(f"Thumbnails generated for {made} product(s).")
