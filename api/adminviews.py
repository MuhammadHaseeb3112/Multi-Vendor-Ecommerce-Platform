import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.mail import EmailMultiAlternatives, send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.timezone import now
from django.views.decorators.http import require_POST
from reportlab.pdfgen import canvas

from . import inventory
from .caching import CATALOG, ORDERS, cached
from .forms import CouponForm, ProductForm, VendorBankForm
from .models import (  # adjust if needed
    Coupon,
    CustomUser,
    Order,
    OrderItem,
    Product,
    Vendor,
    Withdrawal,
    settings,
)
from .pagination import paginate


def is_admin(user):
    return user.is_superuser

def _admin_dashboard_stats():
    orders = Order.objects.aggregate(
        pending=Count('id', filter=Q(status='Pending')),
        shipped=Count('id', filter=Q(status='Shipped')),
        delivered=Count('id', filter=Q(status='Delivered')),
        cancelled=Count('id', filter=Q(status='Cancelled')),
    )
    return {
        "total_products": Product.objects.count(),
        "total_vendors": Vendor.objects.count(),
        "total_customers": CustomUser.objects.filter(is_vendor=False).exclude(username__startswith="visitor_").count(),
        "pending_orders": orders['pending'],
        "shipped_orders": orders['shipped'],
        "delivered_orders": orders['delivered'],
        "cancelled_orders": orders['cancelled'],
    }


@user_passes_test(is_admin)
def admin_dashboard(request):
    # Cached for a minute and dropped on any catalogue/order/account change.
    context = cached("admin-dashboard", 60, _admin_dashboard_stats, groups=(CATALOG, ORDERS))
    return render(request, "admin/admin_dashboard.html", context)
@user_passes_test(is_admin)
def admin_product_list(request):
    vendor_id = request.GET.get('vendor')
    status = request.GET.get('status')

    products = Product.objects.select_related('vendor', 'category')

    if vendor_id:
        products = products.filter(vendor__id=vendor_id)
    if status == 'available':
        products = products.filter(is_available=True)
    elif status == 'unavailable':
        products = products.filter(is_available=False)

    counts = products.aggregate(total=Count('id'), available=Count('id', filter=Q(is_available=True)))
    total_products = counts['total']
    available_products = counts['available']
    unavailable_products = total_products - available_products

    page_obj = paginate(request, products.order_by('-id'), 10)

    querystring = ''
    if vendor_id:
        querystring += f'&vendor={vendor_id}'
    if status:
        querystring += f'&status={status}'

    return render(request, 'admin/manage-products.html', {
        'page_obj': page_obj,
        'total_products': total_products,
        'available_products': available_products,
        'unavailable_products': unavailable_products,
        'vendors': Vendor.objects.only('id', 'business_name').order_by('business_name'),
        'filter_query': querystring
    })

@user_passes_test(is_admin)
def toggle_product_availability(request, pk):
    product = get_object_or_404(Product, pk=pk)
    product.is_available = not product.is_available
    product.save()
    return redirect(request.META.get('HTTP_REFERER', 'admin_product_list'))
@user_passes_test(is_admin)
def admin_edit_product(request, pk):
    if request.user.is_superuser or request.user.is_staff:
        product = get_object_or_404(Product, pk=pk)
    else:
        product = get_object_or_404(Product, pk=pk, created_by=request.user)

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, "Product updated successfully.")
            return redirect('admin_product_list')
    else:
        form = ProductForm(instance=product)

    return render(request, 'admin/edit_product.html', {
        'form': form,
        'title': 'Edit Product',
        'product': product
    })






@user_passes_test(is_admin)
def admin_manage_orders(request):
    query = request.GET.get('q')
    status_filter = request.GET.get('status')
    export_csv = request.GET.get('export') == 'csv'

    orders = Order.objects.all().select_related('user').prefetch_related('items__product')

    # Search
    if query:
        orders = orders.filter(Q(full_name__icontains=query) | Q(email__icontains=query))

    # Filter by status
    if status_filter:
        orders = orders.filter(status=status_filter)

    # CSV Export
    if export_csv:
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="orders.csv"'
        writer = csv.writer(response)
        writer.writerow(['ID', 'Customer Name', 'Email', 'Total', 'Status', 'Created At'])

        for order in orders:
            writer.writerow([order.id, order.full_name, order.email, order.total_amount, order.status, order.created_at])
        return response

    # Pagination
    orders_page = paginate(request, orders.order_by('-created_at'), 10)

    context = {
        'orders': orders_page,
        'query': query,
        'status_filter': status_filter,
    }
    return render(request, 'admin/manage_orders.html', context)

# Only allow admin/staff users
@user_passes_test(lambda u: u.is_staff)
@login_required
def admin_order_detail(request, order_id):
    order = get_object_or_404(Order, id=order_id)
    order_items = OrderItem.objects.filter(order=order)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'mark_processing' and order.status == 'Pending':
            try:
                with transaction.atomic():
                    order = Order.objects.select_for_update().get(pk=order.pk)
                    if order.status == 'Pending':
                        inventory.take_for_order(order)
                        order.status = 'Processing'
                        order.save()
                messages.success(request, "Order marked as Processing.")
            except inventory.OutOfStock as exc:
                messages.error(request, f"Insufficient stock for product '{exc}'.")

        elif action == 'mark_shipped' and order.status == 'Processing':
            order.status = 'Shipped'
            order.shipped_at = timezone.now()
            order.save()
            messages.success(request, "Order marked as Shipped.")

        elif action == 'mark_delivered' and order.status == 'Shipped':
            order.status = 'Delivered'
            order.delivered_at = timezone.now()
            order.save()
            messages.success(request, "Order marked as Delivered.")

        elif action == 'cancel_order' and order.status in ['Pending', 'Processing']:
            with transaction.atomic():
                order = Order.objects.select_for_update().get(pk=order.pk)
                if order.status in ['Pending', 'Processing']:
                    inventory.release_for_order(order)  # stock goes back on sale
                    order.status = 'Cancelled'
                    order.save()
            messages.success(request, "Order has been cancelled.")

        elif action == 'update_shipping':
            order.courier = request.POST.get('courier')
            order.tracking_number = request.POST.get('tracking_number')
            order.estimated_delivery = request.POST.get('estimated_delivery')
            order.save()
            messages.success(request, "Shipping information updated.")

        return redirect('admin_order_detail', order_id=order_id)

    return render(request, 'admin/order_detail.html', {
        'order': order,
        'order_items': order_items,
    })
@user_passes_test(is_admin)
def admin_vendor_withdrawals(request):
    withdrawals = Withdrawal.objects.select_related('vendor__user').order_by('-requested_at')
    return render(request, 'admin/admin_vendor_withdrawals.html', {'withdrawals': paginate(request, withdrawals, 20)})

@user_passes_test(is_admin)
def edit_withdrawal_view(request, pk):
    withdrawal = get_object_or_404(Withdrawal, pk=pk)

    if request.method == 'POST':
        withdrawal.bank_name = request.POST['bank_name']
        withdrawal.account_number = request.POST['account_number']
        withdrawal.amount = request.POST['amount']
        withdrawal.status = request.POST['status']
        withdrawal.save()

        messages.success(request, 'Withdrawal request updated successfully.')
        return redirect('admin_vendor_withdrawals')

    return render(request, 'admin/admin_edit_withdrawal.html', {'withdrawal': withdrawal})

@user_passes_test(is_admin)
@require_POST
def delete_withdrawal_view(request, pk):
    withdrawal = get_object_or_404(Withdrawal, pk=pk)

    # Deleting withdrawal request
    withdrawal.delete()

    messages.success(request, 'Withdrawal request deleted successfully.')
    return redirect('admin_vendor_withdrawals')


@user_passes_test(is_admin)
@require_POST
def approve_withdrawal_view(request, pk):
    withdrawal = get_object_or_404(Withdrawal, pk=pk)
    if withdrawal.status == 'Pending':
        withdrawal.status = 'Approved'
        withdrawal.save()

        # Email to vendor
        context = {
            'vendor': withdrawal.vendor,
            'amount': withdrawal.amount,
            'status': 'Approved',
            'timestamp': now(),
        }
        subject = f"[MarketHub] Your withdrawal of PKR {withdrawal.amount:.2f} has been approved"
        from_email = settings.DEFAULT_FROM_EMAIL
        recipient_list = [withdrawal.vendor.user.email]
        text_content = (
            f"Dear {withdrawal.vendor.business_name},\n\n"
            f"Your withdrawal request of PKR {withdrawal.amount:.2f} has been approved.\n"
            f"Thank you for using MarketHub."
        )
        html_content = render_to_string('emails/withdrawal_status_update.html', context)

        email = EmailMultiAlternatives(subject, text_content, from_email, recipient_list)
        email.attach_alternative(html_content, "text/html")
        email.send()

        messages.success(request, 'Withdrawal request approved successfully.')
    else:
        messages.warning(request, 'Withdrawal request is already processed.')
    return redirect('admin_vendor_withdrawals')

@user_passes_test(is_admin)
@require_POST
def reject_withdrawal_view(request, pk):
    withdrawal = get_object_or_404(Withdrawal, pk=pk)
    if withdrawal.status == 'Pending':
        withdrawal.status = 'Rejected'
        withdrawal.save()

        # Email to vendor
        context = {
            'vendor': withdrawal.vendor,
            'amount': withdrawal.amount,
            'status': 'Rejected',
            'timestamp': now(),
        }
        subject = f"[MarketHub] Your withdrawal of PKR {withdrawal.amount:.2f} has been rejected"
        from_email = settings.DEFAULT_FROM_EMAIL
        recipient_list = [withdrawal.vendor.user.email]
        text_content = (
            f"Dear {withdrawal.vendor.business_name},\n\n"
            f"Your withdrawal request of PKR {withdrawal.amount:.2f} has been rejected.\n"
            f"Please contact support for more details."
        )
        html_content = render_to_string('emails/withdrawal_status_update.html', context)

        email = EmailMultiAlternatives(subject, text_content, from_email, recipient_list)
        email.attach_alternative(html_content, "text/html")
        email.send()

        messages.success(request, 'Withdrawal request rejected successfully.')
    else:
        messages.warning(request, 'Withdrawal request is already processed.')
    return redirect('admin_vendor_withdrawals')

@user_passes_test(is_admin)
def export_withdrawals_csv(request):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="withdrawals.csv"'
    writer = csv.writer(response)
    writer.writerow(['Vendor', 'Amount', 'Status', 'Requested At'])

    for w in Withdrawal.objects.all():
        writer.writerow([w.vendor.business_name, w.amount, w.status, w.requested_at])

    return response

@user_passes_test(is_admin)
def export_withdrawals_pdf(request):
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="withdrawals.pdf"'
    p = canvas.Canvas(response)
    p.drawString(100, 800, 'Withdrawal Requests')

    y = 780
    for w in Withdrawal.objects.all():
        line = f"{w.vendor.business_name} - PKR {w.amount} - {w.status}"
        p.drawString(100, y, line)
        y -= 20
        if y < 100:
            p.showPage()
            y = 800

    p.showPage()
    p.save()
    return response
@user_passes_test(is_admin)
def admin_vendor_payment_list(request):
    vendors = Vendor.objects.all()
    return render(request, 'admin/vendor_payment_list.html', {'vendors': vendors})


@user_passes_test(is_admin)
def admin_edit_vendor_payment(request, vendor_id):
    vendor = get_object_or_404(Vendor, id=vendor_id)
    if request.method == 'POST':
        form = VendorBankForm(request.POST, instance=vendor)
        if form.is_valid():
            form.save()
            messages.success(request, 'Vendor payment details updated successfully.')
            return redirect('admin_vendor_payment_list')
    else:
        form = VendorBankForm(instance=vendor)
    return render(request, 'admin/vendor_payment_edit.html', {'form': form, 'vendor': vendor})


@user_passes_test(is_admin)
@require_POST
def admin_delete_vendor_payment(request, vendor_id):
    vendor = get_object_or_404(Vendor, id=vendor_id)
    vendor.delete()
    messages.success(request, 'Vendor payment method deleted.')
    return redirect('admin_vendor_payment_list')


@user_passes_test(is_admin)
def admin_approve_payment_info(request, vendor_id):
    vendor = get_object_or_404(Vendor, id=vendor_id)
    vendor.is_payment_info_verified = True
    vendor.save()

    # Send email to vendor
    send_mail(
        subject='Your Payment Details Have Been Approved',
        message='Dear {},\n\nYour bank/payment details have been successfully approved.'.format(vendor.user.username),
        from_email='mhasseb3112@gmail.com',
        recipient_list=[vendor.user.email],
        fail_silently=False,
    )

    messages.success(request, 'Payment info approved and email sent to vendor.')
    return redirect('admin_vendor_payment_list')
@user_passes_test(is_admin)
def create_coupon(request):
    if request.method == 'POST':
        form = CouponForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Coupon created successfully.')
            return redirect('admin-coupon-create')  # or to list page
    else:
        form = CouponForm()

    return render(request, 'admin/admin_coupon_create.html', {
        'form': form,
    })
@user_passes_test(is_admin)
def admin_coupon_list(request):
    coupons = Coupon.objects.all().order_by('-created_at')

    # Filters
    query = request.GET.get('q')
    status = request.GET.get('status')
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')

    if query:
        coupons = coupons.filter(code__icontains=query)

    if status == 'active':
        coupons = coupons.filter(active=True)
    elif status == 'inactive':
        coupons = coupons.filter(active=False)

    if start_date:
        coupons = coupons.filter(created_at__date__gte=parse_date(start_date))
    if end_date:
        coupons = coupons.filter(created_at__date__lte=parse_date(end_date))

    page_obj = paginate(request, coupons, 10)

    return render(request, 'admin/admin_coupon_list.html', {
        'coupons': page_obj,
        'query': query,
        'status': status,
        'start_date': start_date,
        'end_date': end_date
    })
@user_passes_test(is_admin)
def admin_coupon_edit(request, coupon_id):
    coupon = get_object_or_404(Coupon, id=coupon_id)
    if request.method == 'POST':
        form = CouponForm(request.POST, instance=coupon)
        if form.is_valid():
            form.save()
            messages.success(request, 'Coupon updated successfully.')
            return redirect('admin_coupon_list')
    else:
        form = CouponForm(instance=coupon)
    return render(request, 'admin/admin_coupon_create.html', {'form': form})


@user_passes_test(is_admin)
@require_POST
def admin_coupon_delete(request, coupon_id):
    coupon = get_object_or_404(Coupon, id=coupon_id)
    coupon.delete()
    messages.success(request, 'Coupon deleted successfully.')
    return redirect('admin_coupon_list')
@user_passes_test(is_admin)
@require_POST
def toggle_coupon_status(request):
    coupon_id = request.POST.get('id')
    coupon = get_object_or_404(Coupon, id=coupon_id)
    coupon.active = not coupon.active
    coupon.save()
    return JsonResponse({'success': True, 'new_status': coupon.active})
