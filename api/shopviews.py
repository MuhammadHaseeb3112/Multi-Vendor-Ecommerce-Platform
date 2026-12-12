from django.http import Http404
from django.shortcuts import render

from .models import Category, Product, categories_with_products
from .pagination import paginate
from .search import search


def _category_id(value):
    """The ?category= value as an int, or None when missing or not a number."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def shop_view(request):
    products = Product.objects.filter(is_available=True).select_related('category')
    categories = categories_with_products()
    raw_category = (request.GET.get('category') or '').strip()
    selected_category = _category_id(raw_category)
    # A ?category= that is not a number, or names no category, is a bad link:
    # answer 404 instead of an empty 200 page (search engines would index it).
    if raw_category and (selected_category is None or not Category.objects.filter(id=selected_category).exists()):
        raise Http404("No such category")
    search_query = (request.GET.get('q') or '').strip()
    sort_by = request.GET.get('sort')

    # Filter by category
    if selected_category:
        products = products.filter(category_id=selected_category)

    # Search: product name, brand, tags, short description or category name
    # (full-text on PostgreSQL, best matches first; see api/search.py)
    if search_query:
        products = search(products, search_query)

    # Sorting (a price sort overrides relevance)
    if sort_by == 'price_low':
        products = products.order_by('base_price', 'id')
    elif sort_by == 'price_high':
        products = products.order_by('-base_price', 'id')
    elif not search_query:
        products = products.order_by('-id')

    context = {
        'products': paginate(request, products, 24),
        'categories': categories,
        'selected_category': selected_category,
        'search_query': search_query,
    }
    return render(request, 'shop.html', context)
