"""WebP thumbnails for product images.

On upload, each product image is converted to WebP at a few widths
(THUMB_WIDTHS) and stored under media/thumbs/<width>/<hash>.webp, where
<hash> comes from the image's bytes. A new image gets a new name, so browsers
may cache thumbnails forever (see MediaCacheMiddleware). Templates use the
{% product_img %} tag (api/templatetags/product_images.py), which writes
src/srcset/sizes plus width/height, so the page does not jump while images
load. If a thumbnail is missing, the original image is used.
"""
import hashlib
import io
import logging

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

THUMB_WIDTHS = (160, 400, 800)
WEBP_QUALITY = 80


def thumb_name(image_hash, width):
    return f"thumbs/{width}/{image_hash}.webp"


def generate_thumbnails(product, force=False):
    """Create the WebP thumbnails of product.image and record its size and
    hash on the product. Returns True when anything was (re)generated."""
    if not product.image:
        return False
    if not force and product.thumb_source == product.image.name and product.image_hash:
        return False
    try:
        product.image.open("rb")
        data = product.image.read()
    except (FileNotFoundError, OSError, ValueError):
        logger.warning("Product %s: image file %s is missing", product.pk, product.image.name)
        return False
    finally:
        try:
            product.image.close()
        except Exception:  # noqa: BLE001 - closing a missing file
            pass

    image_hash = hashlib.sha256(data).hexdigest()[:16]
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "transparency" in img.info or img.mode in ("LA", "P") else "RGB")
        width, height = img.size
        for target in THUMB_WIDTHS:
            name = thumb_name(image_hash, target)
            if default_storage.exists(name) and not force:
                continue
            thumb = img
            if width > target:
                thumb = img.resize((target, max(1, round(height * target / width))), Image.LANCZOS)
            buffer = io.BytesIO()
            thumb.save(buffer, "WEBP", quality=WEBP_QUALITY, method=4)
            if default_storage.exists(name):
                default_storage.delete(name)
            default_storage.save(name, ContentFile(buffer.getvalue()))

    type(product).all_objects.filter(pk=product.pk).update(
        image_hash=image_hash, image_width=width, image_height=height, thumb_source=product.image.name,
    )
    product.image_hash, product.image_width, product.image_height = image_hash, width, height
    product.thumb_source = product.image.name
    return True


def thumbnail(product, width):
    """(url, width, height) of the best thumbnail no wider than needed."""
    image = getattr(product, "image", None)
    if not image:
        return "", None, None
    image_hash = getattr(product, "image_hash", "")
    if not image_hash or not getattr(product, "image_width", None):
        # Not a product (e.g. a category) or thumbnails not made yet.
        return image.url, getattr(product, "image_width", None), getattr(product, "image_height", None)
    w = min(width, product.image_width)
    h = round(product.image_height * w / product.image_width)
    # Plain string join: thumbnail names are safe ASCII (hash + width), and
    # this runs for every image on every listing page.
    return f"{settings.MEDIA_URL}{thumb_name(image_hash, width)}", w, h
