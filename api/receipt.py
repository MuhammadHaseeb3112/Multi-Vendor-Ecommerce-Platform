import base64
from io import BytesIO

import barcode
import qrcode
from barcode.writer import ImageWriter
from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from . import ratelimit
from .models import Order


def can_view_receipt(user, order):
    """The order's customer, a vendor with items in it, or staff."""
    if not user.is_authenticated:
        return False
    is_vendor_of_order = hasattr(user, "vendor") and order.items.filter(product__vendor=user.vendor).exists()
    return user.is_staff or order.user_id == user.id or is_vendor_of_order


def receipt_input_view(request):
    """Find a receipt by order number. Signed-in customers, vendors and staff
    get their own orders; anyone else must also give the email on the order
    (as on Track Order). Lookups are rate limited so order numbers and email
    addresses cannot be guessed in bulk."""
    if request.method != "POST":
        return render(request, "receipt_input.html")

    if ratelimit.hit(request, "receipt-lookup", settings.RECEIPT_LOOKUPS_PER_IP_PER_HOUR, 60 * 60):
        return render(request, "receipt_input.html",
                      {"error": "Too many lookups. Please try again in an hour."}, status=429)

    order_id = (request.POST.get("order_id") or "").strip()
    email = (request.POST.get("email") or "").strip()
    order = Order.objects.filter(id=int(order_id)).first() if order_id.isdigit() else None
    if order and (can_view_receipt(request.user, order)
                  or (email and order.email.lower() == email.lower())):
        return render_receipt(request, order)
    return render(request, "receipt_input.html", {
        "error": "No order matches that order number and email.",
        "order_id": order_id, "email": email,
    }, status=404)


def generate_receipt(request, order_id):
    """/receipt/<id>/: only for people who may see the order; everyone else,
    signed in or not, gets 404 (no hint that the order exists)."""
    order = get_object_or_404(Order, id=order_id)
    if not can_view_receipt(request.user, order):
        raise Http404("Order not found")
    return render_receipt(request, order)


def render_receipt(request, order):
    # QR Code generation
    qr = qrcode.make(request.build_absolute_uri(reverse('track_order')))
    qr_io = BytesIO()
    qr.save(qr_io, format='PNG')
    qr_base64 = base64.b64encode(qr_io.getvalue()).decode()
    qr_url = f'data:image/png;base64,{qr_base64}'

    # Barcode generation
    code128 = barcode.get('code128', str(order.id), writer=ImageWriter())
    bar_io = BytesIO()
    code128.write(bar_io)
    bar_base64 = base64.b64encode(bar_io.getvalue()).decode()
    bar_url = f'data:image/png;base64,{bar_base64}'

    return render(request, 'order_receipt.html', {
        'order': order,
        'qr_code_url': qr_url,
        'barcode_url': bar_url,
        'width': 58,  # or 58 for thermal printer
    })
