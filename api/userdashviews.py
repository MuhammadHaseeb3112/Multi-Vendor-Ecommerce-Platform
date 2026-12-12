from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render

from .models import Cart, CartItem, Order, ProductColorVariant, ProductSizeVariant
from .pagination import paginate
from .tracking import find_trackable_order


@login_required
def customer_dashboard(request):
    # Get all orders belonging to the logged-in user
    orders = Order.objects.filter(user=request.user).order_by('-created_at')

    # All status counts in one query instead of five.
    counts = orders.aggregate(
        total=Count('id'),
        pending=Count('id', filter=Q(status='Pending')),
        delivered=Count('id', filter=Q(status='Delivered')),
        cancelled=Count('id', filter=Q(status='Cancelled')),
        shipped=Count('id', filter=Q(status='Shipped')),
    )
    context = {
        'orders': paginate(request, orders.prefetch_related('items__product'), 10),
        'total_orders': counts['total'],
        'pending_orders': counts['pending'],
        'delivered_orders': counts['delivered'],
        'cancelled_orders': counts['cancelled'],
        'shipped_orders': counts['shipped'],
    }

    return render(request, 'customers/customer_dashboard.html', context)

@login_required
def order_detail(request, order_id):
    order = get_object_or_404(Order, id=order_id, user=request.user)
    return render(request, 'customers/order_detail.html', {'order': order})
login_required
@login_required
def my_orders(request):
    orders = Order.objects.filter(user=request.user).order_by('-created_at').select_related('payment').prefetch_related('items__product')
    return render(request, 'customers/my_orders.html', {'orders': paginate(request, orders, 10)})
@login_required
def reorder_view(request, order_id):
    # Fetch the original order for the logged-in user
    order = get_object_or_404(Order, id=order_id, user=request.user)

    # Create or get the user's cart
    cart, created = Cart.objects.get_or_create(user=request.user, session_key=None)

    for order_item in order.items.all():
        # Get color variant if color exists and is a string
        color = None
        if order_item.color:
            color = ProductColorVariant.objects.filter(
                product=order_item.product, color_name=order_item.color
            ).first()

        # Get size variant if size exists and is a string
        size = None
        if order_item.size:
            size = ProductSizeVariant.objects.filter(
                product=order_item.product, size_label=order_item.size
            ).first()

        # Add the product to the cart
        CartItem.objects.create(
            cart=cart,
            product=order_item.product,
            color=color,
            size=size,
            quantity=order_item.quantity
        )

    messages.success(request, f"Order #{order.id} has been added to your cart.")
    return redirect('cart_view')
def track_order_view(request):
    order = None
    searched = False

    if request.method == 'POST':
        searched = True
        order = find_trackable_order(request)

    return render(request, 'customers/track_order.html', {'order': order, 'searched': searched})


@login_required
def order_history(request):
    query = request.GET.get('q', '').strip()
    orders = Order.objects.filter(user=request.user)

    if query:
        orders = orders.filter(
            Q(id__icontains=query) | Q(status__icontains=query)
        )

    page_obj = paginate(request, orders.order_by('-created_at'), 10)

    return render(request, 'customers/order_history.html', {
        'orders': page_obj,
        'query': query
    })
