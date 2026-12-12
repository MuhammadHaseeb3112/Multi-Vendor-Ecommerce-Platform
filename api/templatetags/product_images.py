"""{% product_img product 400 class="card-img-top" alt=product.name %}

Writes an <img> that loads a WebP thumbnail of the right size: src (the
`size` asked for), srcset (all sizes, so sharp screens get the bigger one),
sizes, width/height (no layout jump) and lazy loading. Pass loading="eager"
for the first, above-the-fold image of a page."""
from django import template
from django.utils.html import format_html, format_html_join

from api.images import THUMB_WIDTHS, thumbnail

register = template.Library()


@register.simple_tag
def product_img(product, size=400, sizes=None, loading="lazy", **attrs):
    src, w, h = thumbnail(product, int(size))
    if not src:
        return ""
    srcset = ""
    if getattr(product, "image_hash", ""):
        srcset = ", ".join(
            f"{thumbnail(product, tw)[0]} {min(tw, product.image_width)}w" for tw in THUMB_WIDTHS
            if tw <= product.image_width or tw == THUMB_WIDTHS[0]
        )
    attrs.setdefault("alt", product.name)
    extra = format_html_join("", ' {}="{}"', ((k.replace("_", "-"), v) for k, v in attrs.items() if v is not None))
    # The template's own width/height (small icons) win over the image's.
    size_attrs = format_html(' width="{}" height="{}"', w, h) if w and h and "width" not in attrs and "height" not in attrs else ""
    set_attrs = format_html(' srcset="{}" sizes="{}"', srcset, sizes or f"(max-width: 576px) 50vw, {size}px") if srcset else ""
    return format_html('<img src="{}"{}{} loading="{}" decoding="async"{}>', src, set_attrs, size_attrs, loading, extra)


@register.simple_tag
def product_thumb_url(product, width=400):
    return thumbnail(product, int(width))[0]
