import datetime
import logging
import re
import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string

from . import inventory
from .models import Cart, Order, OrderItem, Payment

logger = logging.getLogger(__name__)


@login_required(login_url="login")
def checkout_view(request):

    cart = Cart.get_or_create_cart(request)

    if request.method == "POST":
        # Same form sent twice (double click, refresh, retry after a timeout):
        # show the order it already created instead of making a second one.
        key = request.POST.get("idempotency_key", "")[:64]
        if key:
            existing = Order.objects.filter(idempotency_key=key, user=request.user).first()
            if existing:
                return redirect("order_confirmation", order_id=existing.id)

    if not cart.items.exists():
        messages.warning(request, "Your cart is empty.")
        return redirect("cart_view")

    if request.method == "POST":

        full_name = request.POST.get("full_name", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        address = request.POST.get("address", "").strip()
        city = request.POST.get("city", "").strip()
        zip_code = request.POST.get("zip_code", "").strip()

        card_number = request.POST.get("card_number", "").strip()
        expiry = request.POST.get("expiry", "").strip()
        cvv = request.POST.get("cvv", "").strip()

        form_data = {
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "address": address,
            "city": city,
            "zip_code": zip_code,
            # Card number and CVV are never echoed back to the page.
            "expiry": expiry,
        }

        errors = {}

        # ---------------------------
        # Customer Validation
        # ---------------------------

        if not full_name:
            errors["full_name"] = "Full name is required."

        if not email or not re.match(r"[^@]+@[^@]+\.[^@]+", email):
            errors["email"] = "Valid email is required."

        if not phone or not re.match(r"^[0-9+\-\s]{10,15}$", phone):
            errors["phone"] = "Valid phone number is required."

        if not address:
            errors["address"] = "Address is required."

        if not city:
            errors["city"] = "City is required."

        if not zip_code.isdigit():
            errors["zip_code"] = "Valid zip code is required."

        # ---------------------------
        # Card Validation
        # ---------------------------

        if not card_number.isdigit() or len(card_number) != 16:
            errors["card_number"] = "Card number must be 16 digits."

        elif not card_number.startswith(("4", "5")):
            errors["card_number"] = (
                "Only Visa and MasterCard are accepted."
            )

        if not cvv.isdigit() or len(cvv) not in [3, 4]:
            errors["cvv"] = "CVV must be 3 or 4 digits."

        # ---------------------------
        # Expiry Validation
        # ---------------------------

        if not expiry or not re.match(
            r"^(0[1-9]|1[0-2])\/\d{2}$",
            expiry,
        ):
            errors["expiry"] = "Expiry must be MM/YY."

        else:
            try:

                exp_month, exp_year = map(
                    int,
                    expiry.split("/")
                )

                exp_year += 2000

                exp_date = datetime.datetime(
                    exp_year,
                    exp_month,
                    1
                )

                now = datetime.datetime.now()

                if exp_date < now.replace(day=1):
                    errors["expiry"] = "Card has expired."

            except ValueError:
                errors["expiry"] = "Invalid expiry date."

        # ---------------------------
        # Return Errors
        # ---------------------------

        if errors:

            for field, error in errors.items():
                messages.error(request, error)

            return render(
                request,
                "purchase/checkout.html",
                {
                    "cart": cart,
                    "errors": errors,
                    "form_data": form_data,
                    "idempotency_key": key or uuid.uuid4().hex,
                },
            )

        # ---------------------------
        # Create Order
        # ---------------------------

        # One transaction: lock the cart (a parallel submit waits here), lock
        # and take the stock, create the order, its items and its payment.
        # If anything fails, nothing is saved.
        try:
            with transaction.atomic():
                order = _place_order(request, cart, key, {
                    "full_name": full_name, "email": email, "phone": phone,
                    "address": address, "city": city, "zip_code": zip_code,
                }, card_number, expiry)
        except inventory.OutOfStock as exc:
            messages.error(request, f"Sorry, '{exc}' no longer has enough stock. Please update your cart.")
            return redirect("cart_view")
        except _AlreadyPlaced as placed:
            return redirect("order_confirmation", order_id=placed.order_id)


        # ---------------------------
        # Confirmation Email
        # ---------------------------

        html_content = render_to_string(
            "purchase/order_confirmation.html",
            {
                "order": order,
                "items": order.items.all(),
            },
        )

        email_message = EmailMultiAlternatives(
            subject=f"MarketHub - Order #{order.id}",
            body="Thank you for shopping with MarketHub.",
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[order.email],
        )

        email_message.attach_alternative(html_content, "text/html")

        try:
            email_message.send(fail_silently=False)
        except Exception:
            # Order is already saved; a mail outage must not break checkout.
            logger.exception("Order confirmation email failed for order %s", order.id)


        # ---------------------------
        # Clear Cart
        # ---------------------------

        cart.items.all().delete()

        messages.success(
            request,
            f"Order #{order.id} placed successfully!"
        )

        return redirect(
            "order_confirmation",
            order_id=order.id,
        )

    return render(
        request,
        "purchase/checkout.html",
        {
            "cart": cart,
            "user": request.user,
            # A new key per form: a resubmitted form reuses it (see above).
            "idempotency_key": uuid.uuid4().hex,
        },
    )


class _AlreadyPlaced(Exception):
    def __init__(self, order_id):
        self.order_id = order_id


def _place_order(request, cart, key, customer, card_number, expiry):
    """Create the order from the cart. Call inside transaction.atomic()."""
    # Lock this cart's row: a second submit of the same cart waits here and
    # then finds the cart empty (or the order already made with its key).
    Cart.objects.select_for_update().filter(pk=cart.pk).first()
    if key and Order.objects.filter(idempotency_key=key, user=request.user).exists():
        raise _AlreadyPlaced(Order.objects.get(idempotency_key=key, user=request.user).id)
    items = list(cart.items.select_related("product", "color", "size"))
    if not items:
        latest = Order.objects.filter(user=request.user).order_by("-id").first()
        raise _AlreadyPlaced(latest.id) if latest else inventory.OutOfStock("cart")

    inventory.take(inventory.quantities_for(items))

    cart.update_totals()
    order = Order.objects.create(
        user=request.user,
        total_amount=cart.total_amount(),
        status="Pending",
        stock_reserved=True,
        idempotency_key=key or None,
        **customer,
    )
    OrderItem.objects.bulk_create([
        OrderItem(
            order=order,
            product=item.product,
            color=item.color.color_name if item.color else "",
            size=item.size.size_label if item.size else "",
            price=item.total_price / item.quantity,
            quantity=item.quantity,
        )
        for item in items
    ])
    # One payment per order (OneToOne): get_or_create makes a repeated
    # callback a no-op instead of an error or a second charge record.
    Payment.objects.get_or_create(order=order, defaults={
        "card_number": card_number[-4:].rjust(16, "*"),
        "expiry": expiry,
        "cvv": "",
        "payment_status": "Success",
    })
    cart.items.all().delete()
    return order


@login_required(login_url="login")
def order_confirmation(request, order_id):


    order = get_object_or_404(
        Order,
        id=order_id,
        user=request.user,
    )

    return render(
        request,
        "purchase/order_success.html",
        {
            "order": order,
        },
    )
