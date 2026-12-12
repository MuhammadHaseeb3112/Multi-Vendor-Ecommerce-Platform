import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST
from django.views.generic import DetailView, ListView

from .forms import ReviewForm
from .models import Category, Product, ProductColorVariant, Review, categories_with_products
from .pagination import paginate
from .search import search


class ProductListView(ListView):
    model = Product
    template_name = 'products/products_list.html'
    context_object_name = 'products'
    paginate_by = 12

    def get_queryset(self):
        """
        Return filtered queryset if a category slug is present in the URL.
        Otherwise, return all available products.
        """
        category_slug = self.kwargs.get('slug')
        queryset = Product.objects.filter(is_available=True).select_related('category', 'vendor').order_by('-id')

        if category_slug:
            category = get_object_or_404(Category, slug=category_slug)
            queryset = queryset.filter(category=category)

        return queryset

    def get_context_data(self, **kwargs):
        """
        Adds categories, brands, and colors to the context for the sidebar filters.
        """
        context = super().get_context_data(**kwargs)
        context['categories'] = categories_with_products()

        # Unique brand list from available products
        context['brands'] = Product.objects.filter(is_available=True) \
                                           .values_list('brand', flat=True) \
                                           .distinct()

        # Get all available colors (avoid querying through product relation)
        context['colors'] = ProductColorVariant.objects.all()

        return context
def product_structured_data(request, product, reviews):
    """schema.org Product markup (JSON-LD) so Google can show price,
    availability and rating in search results."""
    in_stock = product.is_available and product.stock > 0
    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product.name,
        "description": product.short_details,
        "sku": str(product.pk),
        "url": request.build_absolute_uri(product_url(product)),
        "category": product.category.name,
        "offers": {
            "@type": "Offer",
            "price": f"{product.base_price:.2f}",
            "priceCurrency": "PKR",
            "availability": "https://schema.org/InStock" if in_stock else "https://schema.org/OutOfStock",
            "itemCondition": "https://schema.org/NewCondition",
            "url": request.build_absolute_uri(product_url(product)),
        },
    }
    if product.image:
        data["image"] = [request.build_absolute_uri(product.image.url)]
    if product.brand:
        data["brand"] = {"@type": "Brand", "name": product.brand}
    if product.vendor:
        data["offers"]["seller"] = {"@type": "Organization", "name": product.vendor.business_name}
    if reviews:
        data["aggregateRating"] = {
            "@type": "AggregateRating",
            "ratingValue": round(sum(r.rating for r in reviews) / len(reviews), 1),
            "reviewCount": len(reviews),
        }
    # "<" escaped so the JSON can never close the <script> element.
    return mark_safe(json.dumps(data, ensure_ascii=False).replace("<", "\\u003c"))


def product_url(product):
    return reverse("product_detail", args=[product.slug])


class ProductDetailView(DetailView):
    model = Product
    template_name = 'products/product_detail.html'
    context_object_name = 'product'

    def get_queryset(self):
        return Product.objects.select_related('category', 'vendor').prefetch_related('size_variants', 'color_variants')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        product = self.object  # already loaded by DetailView; don't fetch it twice

        # Variant price map
        variant_map = {}
        for size in product.size_variants.all():
            for color in product.color_variants.all():
                price = product.base_price + size.price + color.price
                key = f"{size.id}_{color.id}"
                variant_map[key] = float(price)

        # Reviews
        # One query for all reviews; the average and the visitor's own review
        # come from the same list.
        reviews = list(product.reviews.select_related('user').order_by('-created_at'))
        avg_rating = (sum(r.rating for r in reviews) / len(reviews)) if reviews else 0
        user_review = None
        if self.request.user.is_authenticated:
            user_review = next((r for r in reviews if r.user_id == self.request.user.id), None)

        context.update({
            'structured_data': product_structured_data(self.request, product, reviews),
            'variant_price_map': json.dumps(variant_map),
            'review_form': ReviewForm(instance=user_review),
            'reviews': reviews,
            'avg_rating': round(avg_rating, 1),
            'user_review': user_review,
            'related_products': Product.objects.filter(category=product.category, is_available=True)
                                .exclude(id=product.id).select_related('category', 'vendor')
                                .prefetch_related('reviews')[:3],
        })
        return context
@require_POST
@login_required
def add_review(request, slug):
    product = get_object_or_404(Product, slug=slug)
    existing_review = Review.objects.filter(product=product, user=request.user).first()

    if request.method == 'POST':
        form = ReviewForm(request.POST, instance=existing_review)
        if form.is_valid():
            review = form.save(commit=False)
            review.product = product
            review.user = request.user
            review.save()
            if existing_review:
                messages.success(request, "Your review was updated.")
            else:
                messages.success(request, "Thank you for your review!")
        else:
            messages.error(request, "There was an error with your review.")

    return redirect('product_detail', slug=slug)

def search_products(request):
    query = request.GET.get('q', '')
    category_id = request.GET.get('category', '')

    products = Product.objects.filter(is_available=True).select_related('category', 'vendor')

    if query:
        products = search(products, query)
    else:
        products = products.order_by('-id')

    if category_id.isdigit():
        products = products.filter(category_id=category_id)

    categories = categories_with_products()
    return render(request, 'products/products_list.html', {
        'products': paginate(request, products, 24),
        'categories': categories,
        'query': query
    })

def ajax_filter_products(request):
    category_ids = request.GET.getlist('categories[]')
    products = Product.objects.filter(is_available=True).select_related('category', 'vendor').order_by('-id')

    if category_ids:
        products = products.filter(category__id__in=[c for c in category_ids if c.isdigit()])

    html = render_to_string('products/product_list_ajax.html', {'products': paginate(request, products, 24)}, request=request)
    return JsonResponse({'html': html})

def quick_view(request, product_id):
    product = get_object_or_404(Product, id=product_id)
    return render(request, 'partials/quick_view_modal.html', {'product': product})
