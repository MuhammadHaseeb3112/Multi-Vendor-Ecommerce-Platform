"""{% cachedfragment key ttl %} ... {% endcachedfragment %}

Caches the rendered HTML of a page part that is the same for every visitor
(e.g. the home page's product sections). Unlike Django's {% cache %}, it is
safe around forms and inline scripts: the part is rendered with placeholder
values for the CSRF token and the CSP nonce, and every request swaps in its
own real token and nonce. Build `key` with api.caching.fragment_key() so it
changes whenever the data behind the part changes.
"""
from django import template
from django.core.cache import cache
from django.utils.safestring import mark_safe

register = template.Library()

NONCE_PLACEHOLDER = "@@csp-nonce@@"
CSRF_PLACEHOLDER = "@@csrf-token@@"


class CachedFragmentNode(template.Node):
    def __init__(self, nodelist, key, ttl):
        self.nodelist, self.key, self.ttl = nodelist, key, ttl

    def render(self, context):
        key = f"fragment:{self.key.resolve(context)}"
        html = cache.get(key)
        if html is None:
            with context.push(csp_nonce=NONCE_PLACEHOLDER, csrf_token=CSRF_PLACEHOLDER):
                html = self.nodelist.render(context)
            cache.set(key, html, int(self.ttl.resolve(context)))
        return mark_safe(
            html.replace(NONCE_PLACEHOLDER, str(context.get("csp_nonce", "")))
                .replace(CSRF_PLACEHOLDER, str(context.get("csrf_token", "")))
        )


@register.tag
def cachedfragment(parser, token):
    bits = token.split_contents()
    if len(bits) != 3:
        raise template.TemplateSyntaxError("usage: {% cachedfragment key ttl %}")
    nodelist = parser.parse(("endcachedfragment",))
    parser.delete_first_token()
    return CachedFragmentNode(nodelist, parser.compile_filter(bits[1]), parser.compile_filter(bits[2]))
