import io
import os
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Cart, Category, Coupon, Order, OrderItem, Payment, Product, Vendor

User = get_user_model()

# 1x1 transparent GIF, enough for ImageField in tests.
TINY_GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04"
    b"\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


def image(name="img.gif"):
    return SimpleUploadedFile(name, TINY_GIF, content_type="image/gif")


def make_vendor(username):
    user = User.objects.create_user(username=username, email=f"{username}@example.com", password="pass12345", is_vendor=True)
    vendor = Vendor.objects.create(
        user=user, business_name=f"{username} Store", business_type="Retail",
        registration_number="R1", phone_number="03000000000", address="Street 1",
        city="Lahore", state="Punjab", zip_code="54000", country="Pakistan",
        bank_name="Bank", account_holder_name=username, account_number="0001",
        swift_code="SWFT", business_license="vendor/licenses/x.pdf", id_proof="vendor/id_proof/x.pdf",
    )
    return user, vendor


@override_settings(MEDIA_ROOT="/tmp/markethub-test-media")
class BaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.category = Category.objects.create(name="Electronics", image=image())
        cls.vendor_user, cls.vendor = make_vendor("vendor1")
        cls.other_vendor_user, cls.other_vendor = make_vendor("vendor2")
        cls.product = Product.objects.create(
            name="Test Product", category=cls.category, short_details="s", description="d",
            base_price=Decimal("100.00"), stock=5, image=image(), is_available=True, vendor=cls.vendor,
        )
        cls.customer = User.objects.create_user(username="alice", email="alice@example.com", password="pass12345")
        cls.order = Order.objects.create(
            user=cls.customer, full_name="Alice", email="alice@example.com", phone="03001234567",
            address="Street", city="Lahore", zip_code="54000", total_amount=Decimal("200.00"), status="Pending",
        )
        OrderItem.objects.create(order=cls.order, product=cls.product, price=Decimal("100.00"), quantity=2)


class CouponTestCase(BaseTestCase):
    def setUp(self):
        self.cart = Cart.objects.create(user=self.customer)
        self.cart.items.create(product=self.product, quantity=2)
        self.valid_coupon = Coupon.objects.create(
            code="DISCOUNT10", discount=10, active=True,
            valid_from=timezone.now() - timezone.timedelta(days=1),
            valid_to=timezone.now() + timezone.timedelta(days=1),
        )

    def test_coupon_application(self):
        self.cart.coupon = self.valid_coupon
        self.cart.update_totals()
        self.assertAlmostEqual(float(self.cart.total_amount()), 180.0)  # 200 - 10%

    def test_coupon_not_yet_valid(self):
        self.valid_coupon.valid_from = timezone.now() + timezone.timedelta(days=1)
        self.valid_coupon.save()
        self.assertTrue(self.valid_coupon.valid_from > timezone.now())


class TrackOrderTests(BaseTestCase):
    url = "/track-order/"

    def test_order_id_alone_does_not_reveal_order(self):
        resp = self.client.post(self.url, {"query": self.order.id})
        self.assertIsNone(resp.context["order"])

    def test_email_alone_does_not_reveal_order(self):
        resp = self.client.post(self.url, {"query": "alice@example.com"})
        self.assertIsNone(resp.context["order"])

    def test_order_id_with_matching_email(self):
        resp = self.client.post(self.url, {"query": self.order.id, "email": "ALICE@example.com"})
        self.assertEqual(resp.context["order"], self.order)

    def test_owner_can_track_without_email(self):
        self.client.force_login(self.customer)
        resp = self.client.post(self.url, {"query": self.order.id})
        self.assertEqual(resp.context["order"], self.order)


class AccessControlTests(BaseTestCase):
    def test_anonymous_cannot_delete_customer(self):
        resp = self.client.post(reverse("customer_delete", args=[self.customer.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.customer.pk).exists())

    def test_customer_cannot_open_admin_withdrawals(self):
        self.client.force_login(self.customer)
        resp = self.client.get(reverse("admin_vendor_withdrawals"))
        self.assertEqual(resp.status_code, 302)

    def test_delete_product_rejects_get(self):
        self.client.force_login(self.vendor_user)
        resp = self.client.get(reverse("delete_product", args=[self.product.pk]))
        self.assertEqual(resp.status_code, 405)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_other_vendor_cannot_see_order(self):
        self.client.force_login(self.other_vendor_user)
        resp = self.client.get(reverse("vendor_order_detail", args=[self.order.id]))
        self.assertEqual(resp.status_code, 404)

    def test_receipt_only_for_owner(self):
        self.client.force_login(self.other_vendor_user)
        resp = self.client.get(reverse("generate_receipt", args=[self.order.id]))
        self.assertEqual(resp.status_code, 404)


class VendorAreaTests(BaseTestCase):
    def test_customer_opening_vendor_pages_is_redirected(self):
        self.client.force_login(self.customer)
        for name in ["vendor_earnings", "vendor_manage_orders", "vendor_dashboard"]:
            with self.subTest(page=name):
                self.assertIn(self.client.get(reverse(name)).status_code, (302, 403, 404))


class VendorStockTests(BaseTestCase):
    def test_mark_processing_decrements_stock(self):
        self.client.force_login(self.vendor_user)
        self.client.post(reverse("vendor_order_detail", args=[self.order.id]), {"action": "mark_processing"})
        self.product.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.product.stock, 3)
        self.assertEqual(self.order.status, "Processing")

    def test_insufficient_stock_keeps_order_pending(self):
        Product.objects.filter(pk=self.product.pk).update(stock=1)
        self.client.force_login(self.vendor_user)
        self.client.post(reverse("vendor_order_detail", args=[self.order.id]), {"action": "mark_processing"})
        self.product.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.product.stock, 1)
        self.assertEqual(self.order.status, "Pending")


class PaymentStorageTests(BaseTestCase):
    def test_update_payment_never_stores_full_card_or_cvv(self):
        Payment.objects.create(order=self.order, card_number="************1111", expiry="12/30")
        self.client.force_login(self.customer)
        self.client.post(reverse("update_payment_method"), {
            "card_number": "4242 4242 4242 4242", "expiry": "12/30", "cvv": "123",
        })
        payment = Payment.objects.get(order=self.order)
        self.assertEqual(payment.card_number, "************4242")
        self.assertEqual(payment.cvv, "")


class PublicPagesTests(TestCase):
    def test_home_page_works_on_empty_database(self):
        self.assertEqual(self.client.get("/").status_code, 200)


class DuplicateCartTests(BaseTestCase):
    def test_duplicate_carts_are_merged(self):
        Cart.objects.create(user=self.customer)
        b = Cart.objects.create(user=self.customer)
        b.items.create(product=self.product, quantity=1)
        Cart.objects.create(user=self.customer)
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(Cart.objects.filter(user=self.customer).count(), 1)
        self.assertEqual(Cart.for_user(self.customer).items.count(), 1)


class GuestCartTests(TestCase):
    def test_guest_can_remove_coupon(self):
        self.client.get("/")
        resp = self.client.get(reverse("remove_coupon"))
        self.assertEqual(resp.status_code, 302)


class LoginRateLimitTests(BaseTestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_locks_after_repeated_failures(self):
        for _ in range(5):
            self.client.post(reverse("login"), {"username": "alice", "password": "wrong"})
        resp = self.client.post(reverse("login"), {"username": "alice", "password": "pass12345"})
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_successful_login_works(self):
        resp = self.client.post(reverse("login"), {"username": "alice", "password": "pass12345"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_by_email(self):
        self.client.post(reverse("login"), {"username": "ALICE@example.com", "password": "pass12345"})
        self.assertIn("_auth_user_id", self.client.session)


class CartFlowTests(BaseTestCase):
    def test_guest_add_to_cart_then_login_keeps_items(self):
        self.client.get("/")
        self.client.post(reverse("add_to_cart"), {"product_id": self.product.id, "quantity": 2})
        self.client.post(reverse("login"), {"username": "alice", "password": "pass12345"})
        cart = Cart.for_user(self.customer)
        self.assertEqual(cart.items.get().quantity, 2)

    def test_add_to_cart_requires_post(self):
        self.assertEqual(self.client.get(reverse("add_to_cart")).status_code, 405)

    def test_add_to_cart_with_product_in_url(self):
        self.client.get("/")
        resp = self.client.post(reverse("add_to_cart", args=[self.product.id]), {"quantity": 1})
        self.assertEqual(resp.status_code, 302)


class RoutingTests(BaseTestCase):
    def test_vendor_routes_not_shadowed_by_store_slug(self):
        self.assertEqual(reverse("register_vendor"), "/vendor/register/")
        self.client.force_login(self.vendor_user)
        resp = self.client.get(reverse("vendor_track_order_view"))
        self.assertEqual(resp.status_code, 200)

    def test_public_pages(self):
        for name in ["home", "shop", "about_us", "contact", "track_order", "login", "register_customer", "register_vendor"]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)


@override_settings(DEMO_MODE=True, MEDIA_ROOT="/tmp/markethub-test-media")
class DemoModeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from django.core.management import call_command
        call_command("seed_demo", verbosity=0)

    def test_seed_creates_demo_accounts_and_data(self):
        self.assertEqual(Product.objects.count(), 26)
        self.assertEqual(Order.objects.count(), 30)
        self.assertTrue(User.objects.get(username="demo_admin").is_superuser)
        self.assertTrue(hasattr(User.objects.get(username="demo_vendor"), "vendor"))
        # no real addresses: every account uses example.com
        self.assertFalse(User.objects.exclude(email__endswith="@example.com").exists())

    def test_seed_is_idempotent(self):
        from django.core.management import call_command
        call_command("seed_demo", verbosity=0)
        self.assertEqual(Order.objects.count(), 30)

    def test_demo_logins_work_and_dashboards_render(self):
        for username, page in [("demo_customer", "customer_dashboard"),
                               ("demo_vendor", "vendor_dashboard"),
                               ("demo_admin", "admin_dashboard")]:
            with self.subTest(user=username):
                self.assertTrue(self.client.login(username=username, password="DemoPass123!"))
                self.assertEqual(self.client.get(reverse(page)).status_code, 200)
                self.client.logout()

    def test_login_page_shows_demo_accounts(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, reverse("demo_customer_login"))
        self.assertContains(resp, reverse("demo_vendor_login"))
        self.assertContains(resp, "demo_admin")

    def test_password_change_is_blocked(self):
        self.client.login(username="demo_customer", password="DemoPass123!")
        self.client.post(reverse("change_password"), {
            "old_password": "DemoPass123!", "new_password1": "Hacked12345!", "new_password2": "Hacked12345!",
        })
        self.assertTrue(User.objects.get(username="demo_customer").check_password("DemoPass123!"))

    def test_customer_button_creates_private_account(self):
        from django.core.cache import cache
        cache.clear()
        template_orders = Order.objects.filter(user__username="demo_customer").count()
        resp = self.client.post(reverse("demo_customer_login"))
        self.assertRedirects(resp, reverse("customer_dashboard"))
        visitor = User.objects.get(pk=self.client.session["_auth_user_id"])
        self.assertTrue(visitor.username.startswith("visitor_"))
        self.assertEqual(Order.all_objects.filter(user=visitor).count(), template_orders)
        # a second visitor gets a different account
        other = self.client_class()
        other.post(reverse("demo_customer_login"))
        self.assertNotEqual(other.session["_auth_user_id"], self.client.session["_auth_user_id"])

    def test_visitor_can_shop(self):
        from django.core.cache import cache
        cache.clear()
        self.client.post(reverse("demo_customer_login"))
        product = Product.objects.filter(base_price__lt=60000).first()
        self.client.post(reverse("add_to_cart"), {"product_id": product.id, "quantity": 1})
        visitor = User.objects.get(pk=self.client.session["_auth_user_id"])
        self.assertEqual(Cart.for_user(visitor).items.count(), 1)

    def test_vendor_button_creates_private_store(self):
        from django.core.cache import cache
        cache.clear()
        public_before = Product.objects.count()
        resp = self.client.post(reverse("demo_vendor_login"))
        self.assertRedirects(resp, reverse("vendor_dashboard"))
        visitor = User.objects.get(pk=self.client.session["_auth_user_id"])
        store = Vendor.all_objects.get(user=visitor)
        own = Product.all_objects.filter(vendor=store)
        template_count = Product.all_objects.filter(vendor__user__username="demo_vendor").count()
        self.assertEqual(own.count(), template_count)
        self.assertTrue(OrderItem.all_objects.filter(product__vendor=store).exists())
        # The visitor can manage their own store...
        self.assertEqual(self.client.get(reverse("vendor_dashboard")).status_code, 200)
        product = own.first()
        self.client.post(reverse("delete_product", args=[product.pk]))
        self.assertFalse(Product.all_objects.filter(pk=product.pk).exists())
        # ...and nobody else sees it.
        other = self.client_class()
        self.assertEqual(other.get(reverse("shop")).status_code, 200)
        from api import sandbox
        token = sandbox.current_user_id.set(None)
        try:
            self.assertEqual(Product.objects.count(), public_before)
            self.assertFalse(Order.objects.filter(owner_visitor=visitor).exists())
        finally:
            sandbox.current_user_id.reset(token)
        resp = other.get(reverse("vendor_detail", args=[store.vendor_slug]))
        self.assertNotContains(resp, own.first().name, status_code=resp.status_code)

    def test_visitor_orders_hidden_from_shared_vendor(self):
        from django.core.cache import cache
        cache.clear()
        self.client.post(reverse("demo_customer_login"))
        visitor = User.objects.get(pk=self.client.session["_auth_user_id"])
        from api import sandbox
        token = sandbox.current_user_id.set(User.objects.get(username="demo_vendor").pk)
        try:
            self.assertFalse(Order.objects.filter(user=visitor).exists())
        finally:
            sandbox.current_user_id.reset(token)

    def test_shared_vendor_is_read_only(self):
        self.client.login(username="demo_vendor", password="DemoPass123!")
        product = Product.objects.filter(vendor__user__username="demo_vendor").first()
        self.client.post(reverse("delete_product", args=[product.pk]))
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_shared_admin_is_read_only(self):
        self.client.login(username="demo_admin", password="DemoPass123!")
        coupon = Coupon.objects.first()
        self.client.post(reverse("admin-coupon-delete", args=[coupon.pk]))
        self.assertTrue(Coupon.objects.filter(pk=coupon.pk).exists())

    def test_reviews_and_signups_are_off(self):
        from django.core.cache import cache
        cache.clear()
        self.client.post(reverse("register_customer"), {"username": "newbie", "email": "n@example.com",
                                                         "password1": "Xyz12345!a", "password2": "Xyz12345!a"})
        self.assertFalse(User.objects.filter(username="newbie").exists())
        self.client.post(reverse("demo_customer_login"))
        product = Product.objects.first()
        before = product.reviews.count()
        self.client.post(reverse("add_review", args=[product.slug]), {"rating": 1, "comment": "spam"})
        self.assertEqual(product.reviews.count(), before)

    def test_admin_cannot_delete_users_in_demo(self):
        self.client.login(username="demo_admin", password="DemoPass123!")
        target = User.objects.get(username="demo_customer")
        self.client.post(reverse("customer_delete", args=[target.pk]))
        self.assertTrue(User.objects.filter(pk=target.pk).exists())


class DemoModeOffTests(TestCase):
    def test_seed_refuses_outside_demo_mode(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("seed_demo", verbosity=0)

    def test_demo_customer_url_is_off(self):
        self.assertEqual(self.client.post(reverse("demo_customer_login")).status_code, 404)

    def test_login_page_has_no_demo_box(self):
        resp = self.client.get(reverse("login"))
        self.assertNotContains(resp, "demo_admin")
        self.assertNotContains(resp, "/demo/vendor/")


class ShopSearchTests(BaseTestCase):
    """Shop page filters and the header search / Categories menu that lead to it."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.fashion = Category.objects.create(name="Fashion", image=image())
        cls.empty_category = Category.objects.create(name="Furniture", image=image())
        cls.shirt = Product.objects.create(
            name="Cotton Shirt", brand="Gul Ahmed", category=cls.fashion, short_details="Summer wear",
            description="d", base_price=Decimal("2500.00"), stock=3, image=image(), is_available=True,
            vendor=cls.vendor,
        )
        cls.hidden = Product.objects.create(
            name="Unlisted Phone", category=cls.category, short_details="s", description="d",
            base_price=Decimal("50.00"), stock=1, image=image(), is_available=False, vendor=cls.vendor,
        )

    def shop(self, **params):
        resp = self.client.get(reverse("shop"), params)
        self.assertEqual(resp.status_code, 200)
        return resp, {p.pk for p in resp.context["products"]}

    def test_filter_by_category_only(self):
        _, ids = self.shop(category=self.fashion.pk)
        self.assertEqual(ids, {self.shirt.pk})

    def test_search_matches_name_brand_and_category(self):
        for term in ("cotton", "gul ahmed", "fashion", "summer"):
            _, ids = self.shop(q=term)
            self.assertEqual(ids, {self.shirt.pk}, term)

    def test_text_and_category_together(self):
        _, ids = self.shop(q="shirt", category=self.category.pk)
        self.assertEqual(ids, set())

    def test_unavailable_products_are_not_listed(self):
        _, ids = self.shop(q="unlisted")
        self.assertEqual(ids, set())

    def test_bad_category_is_404(self):
        self.assertEqual(self.client.get(reverse("shop"), {"category": "abc"}).status_code, 404)
        self.assertEqual(self.client.get(reverse("shop"), {"category": "999999"}).status_code, 404)
        # "All Categories" in the header search sends an empty value: still the full list.
        _, ids = self.shop(category="")
        self.assertEqual(ids, {self.product.pk, self.shirt.pk})
        self.assertEqual(self.client.get(reverse("search_products"), {"category": "abc"}).status_code, 200)

    def test_sort_by_price(self):
        resp, _ = self.shop(sort="price_high")
        self.assertEqual([p.pk for p in resp.context["products"]], [self.shirt.pk, self.product.pk])

    def test_empty_categories_are_hidden(self):
        resp, _ = self.shop()
        names = {c.name for c in resp.context["categories"]}
        self.assertEqual(names, {"Electronics", "Fashion"})
        html = self.client.get(reverse("home")).content.decode()
        self.assertNotIn(">Furniture<", html.replace("\n", "").replace("  ", ""))

    def test_header_search_and_menu_go_to_shop(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn(f'action="{reverse("shop")}" role="search"', html)
        self.assertIn(f'href="{reverse("shop")}?category={self.fashion.pk}"', html)
        # The search box can be submitted with only a category chosen.
        search_box = html[html.index('name="q"') - 120: html.index('name="q"') + 200]
        self.assertNotIn("required", search_box)

    def test_header_keeps_the_current_search(self):
        html = self.client.get(reverse("shop"), {"category": self.fashion.pk, "q": "shirt"}).content.decode()
        self.assertIn(f'<option value="{self.fashion.pk}" selected>', html)
        self.assertIn('value="shirt"', html)


class HomePageQueryTests(BaseTestCase):
    """The home page lists many products; it must not run queries per product."""

    def count_home_queries(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.client.get(reverse("home"))  # warm up the session and cart
        with CaptureQueriesContext(connection) as ctx:
            self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        return len(ctx.captured_queries)

    def add_products(self, count, vendor):
        for i in range(count):
            Product.objects.create(
                name=f"Extra {vendor.pk}-{i}", category=self.category, short_details="s", description="d",
                base_price=Decimal("10.00"), stock=1, image=image(), is_available=True, vendor=vendor,
            )

    def test_query_count_does_not_grow_with_products(self):
        before = self.count_home_queries()
        self.add_products(8, self.other_vendor)
        after = self.count_home_queries()
        self.assertEqual(before, after)
        self.assertLess(after, 40)


class ReceiptAccessTests(BaseTestCase):
    """A receipt is shown only to the order's customer, a vendor with items in
    the order, or staff. Everyone else gets 404 (no hint that the order exists)."""

    def get(self, order_id=None):
        return self.client.get(reverse("generate_receipt", args=[order_id or self.order.id]))

    def test_guest_gets_404(self):
        self.assertEqual(self.get().status_code, 404)

    def lookup(self, order_id, email=""):
        return self.client.post(reverse("receipt_input"), {"order_id": order_id, "email": email})

    def test_guest_lookup_needs_the_order_email(self):
        ok = self.lookup(self.order.id, self.order.email.upper())
        self.assertEqual(ok.status_code, 200)
        self.assertContains(ok, "Test Product")
        for order_id, email in ((self.order.id, "someone@else.com"), (self.order.id, ""),
                                (999999, self.order.email), ("abc", self.order.email)):
            with self.subTest(order_id=order_id, email=email):
                resp = self.lookup(order_id, email)
                self.assertEqual(resp.status_code, 404)
                self.assertNotContains(resp, "Test Product", status_code=404)

    def test_signed_in_owner_lookup_without_email(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.lookup(self.order.id).status_code, 200)

    @override_settings(RECEIPT_LOOKUPS_PER_IP_PER_HOUR=3)
    def test_lookups_are_rate_limited(self):
        from django.core.cache import cache
        cache.clear()
        for _ in range(3):
            self.lookup(self.order.id, "wrong@example.com")
        self.assertEqual(self.lookup(self.order.id, self.order.email).status_code, 429)

    def test_customer_sees_own_receipt(self):
        self.client.force_login(self.customer)
        resp = self.get()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Test Product")

    def test_vendor_of_the_order_sees_it(self):
        self.client.force_login(self.vendor_user)
        self.assertEqual(self.get().status_code, 200)

    def test_staff_sees_it(self):
        staff = User.objects.create_user(username="staff1", email="staff1@example.com", password="pass12345", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.get().status_code, 200)

    def test_everyone_else_gets_404(self):
        bob = User.objects.create_user(username="bob", email="bob@example.com", password="pass12345")
        for user in (bob, self.other_vendor_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.get().status_code, 404)

    def test_unknown_order_is_404(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.get(999999).status_code, 404)


class ThrottleTests(BaseTestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_login_locks_within_ten_tries(self):
        statuses = [self.client.post(reverse("login"), {"username": f"guess{i}", "password": "wrong"}).status_code
                    for i in range(10)]
        self.assertEqual(statuses[:5], [200] * 5)
        self.assertEqual(statuses[5:], [429] * 5)
        resp = self.client.post(reverse("login"), {"username": "guess0", "password": "wrong"})
        self.assertEqual(resp["Retry-After"], "900")

    def test_login_locks_per_ip_across_usernames(self):
        for i in range(10):
            self.client.post(reverse("login"), {"username": f"nobody{i}", "password": "wrong"})
        resp = self.client.post(reverse("login"), {"username": "alice", "password": "pass12345"})
        self.assertEqual(resp.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(REGISTER_MAX_PER_IP_PER_HOUR=3)
    def test_sign_ups_are_limited(self):
        for name in ("register_customer", "register_vendor"):
            from django.core.cache import cache
            cache.clear()
            with self.subTest(page=name):
                for _ in range(3):
                    self.assertNotEqual(self.client.post(reverse(name), {}).status_code, 429)
                resp = self.client.post(reverse(name), {})
                self.assertEqual(resp.status_code, 429)
                self.assertContains(resp, "Too many sign-up attempts", status_code=429)

    def test_password_reset_is_limited_per_address(self):
        from django.core import mail
        url = reverse("password_reset")
        for _ in range(3):
            self.assertEqual(self.client.post(url, {"email": "alice@example.com"}).status_code, 302)
        resp = self.client.post(url, {"email": "alice@example.com"})
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "Too many password reset requests", status_code=429)
        self.assertEqual(len(mail.outbox), 3)

    def test_password_reset_is_limited_per_visitor(self):
        url = reverse("password_reset")
        for i in range(5):
            self.client.post(url, {"email": f"x{i}@example.com"})
        self.assertEqual(self.client.post(url, {"email": "y@example.com"}).status_code, 429)


class SecurityHeaderTests(BaseTestCase):
    def test_content_security_policy(self):
        csp = self.client.get(reverse("home"))["Content-Security-Policy"]
        for part in ("default-src 'self'", "object-src 'none'", "frame-ancestors 'none'",
                     "form-action 'self'", "https://cdn.openwidget.com"):
            self.assertIn(part, csp)

    def test_scripts_need_a_nonce(self):
        import re
        resp = self.client.get(reverse("home"))
        csp = resp["Content-Security-Policy"]
        script_src = re.search(r"script-src ([^;]*)", csp).group(1)
        self.assertNotIn("unsafe-inline", script_src)
        nonce = re.search(r"'nonce-([^']+)'", script_src).group(1)
        html = resp.content.decode()
        inline = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", html)
        self.assertTrue(inline)
        for attrs in inline:
            self.assertIn(f'nonce="{nonce}"', attrs)
        # No inline event handlers anywhere in the templates.
        import pathlib

        from django.conf import settings as dj
        handler = re.compile(r'\son[a-z]+="')
        for path in pathlib.Path(dj.BASE_DIR, "templates").rglob("*.html"):
            with self.subTest(template=str(path)):
                self.assertIsNone(handler.search(path.read_text(encoding="utf-8")))

    @override_settings(SECURE_HSTS_SECONDS=31536000, SECURE_HSTS_INCLUDE_SUBDOMAINS=True)
    def test_hsts_on_https(self):
        resp = self.client.get(reverse("home"), secure=True)
        self.assertEqual(resp["Strict-Transport-Security"], "max-age=31536000; includeSubDomains")


class SeoTests(BaseTestCase):
    def test_robots_txt(self):
        resp = self.client.get("/robots.txt")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/plain; charset=utf-8")
        body = resp.content.decode()
        self.assertIn("Disallow: /admin-panel/", body)
        self.assertIn("Disallow: /checkout/", body)
        self.assertIn("Sitemap: http://testserver/sitemap.xml", body)

    def test_sitemap_lists_products_categories_and_stores(self):
        hidden = Product.objects.create(
            name="Hidden Item", category=self.category, short_details="s", description="d",
            base_price=Decimal("1.00"), stock=1, image=image(), is_available=False, vendor=self.vendor,
        )
        resp = self.client.get("/sitemap.xml")
        self.assertEqual(resp.status_code, 200)
        xml = resp.content.decode()
        self.assertIn(reverse("product_detail", args=[self.product.slug]), xml)
        self.assertNotIn(reverse("product_detail", args=[hidden.slug]), xml)
        self.assertIn(reverse("category_products", args=[self.category.slug]), xml)
        self.assertIn(reverse("vendor_detail", args=[self.vendor.vendor_slug]), xml)
        # vendor2 sells nothing, so its store page is left out.
        self.assertNotIn(reverse("vendor_detail", args=[self.other_vendor.vendor_slug]), xml)
        self.assertIn("<loc>http://testserver/shop/</loc>", xml)

    def test_home_title_and_open_graph(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("<title>MarketHub | Shop Electronics, Fashion &amp; Home Products Online in Pakistan</title>", html)
        self.assertIn('<meta property="og:type" content="website">', html)
        self.assertIn('<link rel="canonical" href="http://testserver/">', html)

    def test_product_open_graph(self):
        html = self.client.get(reverse("product_detail", args=[self.product.slug])).content.decode()
        self.assertIn('<meta property="og:type" content="product">', html)
        self.assertIn('<meta property="og:title" content="Test Product | MarketHub">', html)
        self.assertIn(f'<meta property="og:image" content="http://testserver{self.product.image.url}">', html)


class HealthTests(TestCase):
    def test_health(self):
        resp = self.client.get("/health/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok", "database": "ok", "cache": "ok", "cache_backend": "database"})
        self.assertIn("no-cache", resp["Cache-Control"])


class DjangoAdminAccessTests(TestCase):
    """Django's own admin at ADMIN_URL: only the owner's superuser, never the
    shared demo logins, and the path comes from the environment."""

    def reload_urls(self):
        import importlib

        from django.urls import clear_url_caches

        import MarketHub.urls
        importlib.reload(MarketHub.urls)
        clear_url_caches()

    def tearDown(self):
        self.reload_urls()

    def test_path_from_environment(self):
        from unittest import mock

        from api.admin_access import admin_path
        with self.settings(DEMO_MODE=True):
            with mock.patch.dict(os.environ, {"ADMIN_URL": ""}):
                self.assertIsNone(admin_path())
            with mock.patch.dict(os.environ, {"ADMIN_URL": "/secret-door/"}):
                self.assertEqual(admin_path(), "secret-door/")
        with self.settings(DEMO_MODE=False), mock.patch.dict(os.environ, {"ADMIN_URL": ""}):
            self.assertEqual(admin_path(), "admin/")

    def test_only_owner_superuser_gets_in_during_demo(self):
        from unittest import mock
        owner = User.objects.create_superuser("owner", "owner@example.com", "pass12345")
        demo_admin = User.objects.create_superuser("demo_admin", "da@example.com", "pass12345")
        visitor = User.objects.create_superuser("visitor_ab12", "v@example.com", "pass12345")
        staff = User.objects.create_user("staffer", "s@example.com", "pass12345", is_staff=True)
        with self.settings(DEMO_MODE=True), mock.patch.dict(os.environ, {"ADMIN_URL": "secret-door"}):
            self.reload_urls()
            self.assertEqual(self.client.get("/admin/").status_code, 404)
            for user, expected in ((owner, 200), (demo_admin, 302), (visitor, 302), (staff, 302)):
                with self.subTest(user=user.username):
                    self.client.force_login(user)
                    self.assertEqual(self.client.get("/secret-door/").status_code, expected)

    def test_admin_login_is_throttled(self):
        from unittest import mock

        from django.core.cache import cache
        cache.clear()
        User.objects.create_superuser("owner", "owner@example.com", "pass12345")
        with self.settings(DEMO_MODE=True), mock.patch.dict(os.environ, {"ADMIN_URL": "secret-door"}):
            self.reload_urls()
            for _ in range(5):
                self.client.post("/secret-door/login/", {"username": "owner", "password": "wrong"})
            resp = self.client.post("/secret-door/login/", {"username": "owner", "password": "pass12345"})
            self.assertEqual(resp.status_code, 429)
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_demo_reset_keeps_owner_superuser(self):
        from django.core.management import call_command
        User.objects.create_superuser("owner", "owner@example.com", "pass12345")
        with self.settings(DEMO_MODE=True):
            call_command("seed_demo", "--reset", verbosity=0, stdout=io.StringIO())
        owner = User.objects.get(username="owner")
        self.assertTrue(owner.is_superuser)
        self.assertTrue(owner.check_password("pass12345"))
        self.assertTrue(User.objects.filter(username="demo_admin").exists())


# ---------------------------------------------------------------------------
# Hardening pass: isolation, roles, checkout integrity, caching, pagination,
# search, images, structured data, observability.
# ---------------------------------------------------------------------------
from django.core.cache import cache  # noqa: E402
from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from .models import ProductColorVariant, ProductSizeVariant, Withdrawal  # noqa: E402


class VendorIsolationTests(BaseTestCase):
    """A vendor never sees or changes another vendor's products, orders,
    variants or earnings."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.color = ProductColorVariant.objects.create(product=cls.product, color_name="Red", price=0, image=image())
        cls.size = ProductSizeVariant.objects.create(product=cls.product, size_label="L", price=0, image=image())
        cls.order.status = "Delivered"
        cls.order.save()
        Withdrawal.objects.create(vendor=cls.vendor, amount=Decimal("50.00"))

    def setUp(self):
        self.client.force_login(self.other_vendor_user)  # vendor2 tries vendor1's things

    def test_cannot_open_or_edit_products_and_variants(self):
        p, c, s = self.product.pk, self.color.pk, self.size.pk
        for name, args in (
            ("edit_product", [p]), ("update_product_stock", [p]), ("manage_variants", [p]),
            ("add_color_variant", [p]), ("add_size_variant", [p]),
            ("edit_color_variant", [p, c]), ("edit_size_variant", [p, s]),
        ):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 404)
                self.assertEqual(self.client.post(reverse(name, args=args), {"name": "Hacked", "stock": 0}).status_code, 404)
        for name, args in (("delete_product", [p]), ("delete_color_variant", [p, c]), ("delete_size_variant", [p, s])):
            with self.subTest(page=name):
                self.assertEqual(self.client.post(reverse(name, args=args)).status_code, 404)
        self.product.refresh_from_db()
        self.assertEqual((self.product.name, self.product.stock), ("Test Product", 5))
        self.assertTrue(ProductColorVariant.objects.filter(pk=c).exists())
        self.assertTrue(ProductSizeVariant.objects.filter(pk=s).exists())

    def test_product_list_shows_only_own_products(self):
        Product.objects.create(name="Vendor2 Item", category=self.category, short_details="s", description="d",
                               base_price=Decimal("5.00"), stock=1, image=image(), vendor=self.other_vendor)
        html = self.client.get(reverse("product_dashboard")).content.decode()
        self.assertIn("Vendor2 Item", html)
        self.assertNotIn("Test Product", html)

    def test_orders_are_not_visible(self):
        self.assertEqual(self.client.get(reverse("vendor_order_detail", args=[self.order.id])).status_code, 404)
        resp = self.client.post(reverse("vendor_order_detail", args=[self.order.id]), {"action": "mark_shipped"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual([o.id for o in self.client.get(reverse("vendor_manage_orders")).context["vendor_orders"]], [])

    def test_earnings_count_only_own_sales(self):
        resp = self.client.get(reverse("vendor_earnings"))
        self.assertEqual(resp.context["vendor"].total_earnings, 0)
        self.assertEqual(list(resp.context["withdrawals"]), [])
        # vendor1 sees its own delivered sale (2 x 100) and its withdrawal
        self.client.force_login(self.vendor_user)
        resp = self.client.get(reverse("vendor_earnings"))
        self.assertEqual(resp.context["vendor"].total_earnings, Decimal("200.00"))
        self.assertEqual(len(list(resp.context["withdrawals"])), 1)

    def test_dashboard_counts_only_own_data(self):
        resp = self.client.get(reverse("vendor_dashboard"))
        self.assertEqual((resp.context["total_products"], resp.context["total_orders"]), (0, 0))


class RolePermissionTests(BaseTestCase):
    """Each area is closed to the roles that don't own it."""

    ADMIN_PAGES = ["admin_dashboard", "admin_product_list", "admin_manage_orders", "admin_coupon_list",
                   "admin_vendor_withdrawals", "vendor_list", "customer_list", "admin_payment_history",
                   "vendor_withdrawal_preferences"]
    VENDOR_PAGES = ["vendor_dashboard", "product_dashboard", "vendor_manage_orders", "vendor_earnings",
                    "vendor_payment_details", "add_product"]
    CUSTOMER_PAGES = ["customer_dashboard", "my_orders", "order_history", "payment_history", "checkout"]

    def assert_closed(self, names):
        for name in names:
            with self.subTest(page=name):
                resp = self.client.get(reverse(name))
                self.assertIn(resp.status_code, (302, 403, 404), f"{name} answered {resp.status_code}")
                if resp.status_code == 302:
                    self.assertNotEqual(resp["Location"], reverse(name))

    def test_guest_is_sent_to_login_everywhere(self):
        for name in self.ADMIN_PAGES + self.VENDOR_PAGES + self.CUSTOMER_PAGES:
            with self.subTest(page=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 302)
                self.assertIn("login", resp["Location"])

    def test_customer_cannot_open_admin_or_vendor_pages(self):
        self.client.force_login(self.customer)
        self.assert_closed(self.ADMIN_PAGES + self.VENDOR_PAGES)

    def test_vendor_cannot_open_admin_pages(self):
        self.client.force_login(self.vendor_user)
        self.assert_closed(self.ADMIN_PAGES)

    def test_staff_without_superuser_cannot_open_admin_panel(self):
        staff = User.objects.create_user("staffonly", "s@example.com", "pass12345", is_staff=True)
        self.client.force_login(staff)
        self.assert_closed(["admin_dashboard", "admin_product_list", "admin_manage_orders", "customer_list"])

    def test_superuser_opens_admin_pages(self):
        admin = User.objects.create_superuser("boss", "b@example.com", "pass12345")
        self.client.force_login(admin)
        for name in self.ADMIN_PAGES:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_customer_cannot_change_admin_data(self):
        self.client.force_login(self.customer)
        resp = self.client.post(reverse("toggle_product_availability", args=[self.product.pk]))
        self.assertIn(resp.status_code, (302, 403, 404))
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_available)
        resp = self.client.post(reverse("admin_order_detail", args=[self.order.pk]), {"action": "cancel_order"})
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "Pending")


class CheckoutIntegrityTests(BaseTestCase):
    FORM = {"full_name": "Alice", "email": "alice@example.com", "phone": "03001234567",
            "address": "Street 1", "city": "Lahore", "zip_code": "54000",
            "card_number": "4111111111111111", "expiry": "12/39", "cvv": "123"}

    def fill_cart(self, user, quantity):
        cart = Cart.for_user(user)
        cart.items.all().delete()
        cart.items.create(product=self.product, quantity=quantity)
        return cart

    def checkout(self, user, key="k-" + "1" * 30):
        self.client.force_login(user)
        return self.client.post(reverse("checkout"), dict(self.FORM, idempotency_key=key))

    def test_checkout_page_renders_with_items(self):
        self.fill_cart(self.customer, 2)
        self.client.force_login(self.customer)
        resp = self.client.get(reverse("checkout"))
        self.assertContains(resp, 'name="idempotency_key"')
        self.assertContains(resp, "2 × PKR 100")  # uses the |div filter

    def test_stock_is_taken_at_checkout(self):
        self.fill_cart(self.customer, 2)
        resp = self.checkout(self.customer)
        order = Order.objects.filter(user=self.customer).latest("id")
        self.assertRedirects(resp, reverse("order_confirmation", args=[order.id]), fetch_redirect_response=False)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)
        self.assertTrue(order.stock_reserved)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        self.assertFalse(Cart.for_user(self.customer).items.exists())

    def test_cannot_oversell(self):
        bob = User.objects.create_user("bob", "bob@example.com", "pass12345")
        self.fill_cart(self.customer, 4)
        self.fill_cart(bob, 4)
        self.checkout(self.customer, "a" * 32)
        resp = self.checkout(bob, "b" * 32)  # only 1 left
        self.assertRedirects(resp, reverse("cart_view"), fetch_redirect_response=False)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 1)
        self.assertFalse(Order.objects.filter(user=bob).exists())
        self.assertTrue(Cart.for_user(bob).items.exists())  # bob's cart is kept

    def test_same_form_twice_makes_one_order(self):
        self.fill_cart(self.customer, 1)
        before = Order.objects.count()
        first = self.checkout(self.customer, "same-key-" + "x" * 20)
        self.fill_cart(self.customer, 1)  # even if the cart has items again
        second = self.checkout(self.customer, "same-key-" + "x" * 20)
        self.assertEqual(Order.objects.count(), before + 1)
        self.assertEqual(first["Location"], second["Location"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 4)

    def test_processing_does_not_take_stock_twice_and_cancel_returns_it(self):
        self.fill_cart(self.customer, 2)
        self.checkout(self.customer)
        order = Order.objects.filter(user=self.customer).latest("id")
        self.client.force_login(self.vendor_user)
        self.client.post(reverse("vendor_order_detail", args=[order.id]), {"action": "mark_processing"})
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)  # taken once, at checkout
        admin = User.objects.create_superuser("boss", "b@example.com", "pass12345")
        self.client.force_login(admin)
        self.client.post(reverse("admin_order_detail", args=[order.id]), {"action": "cancel_order"})
        self.product.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((order.status, self.product.stock), ("Cancelled", 5))

    def test_old_order_takes_stock_when_processed(self):
        self.client.force_login(self.vendor_user)
        self.client.post(reverse("vendor_order_detail", args=[self.order.id]), {"action": "mark_processing"})
        self.product.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual((self.order.status, self.product.stock, self.order.stock_reserved), ("Processing", 3, True))


class CachingTests(BaseTestCase):
    def setUp(self):
        cache.clear()

    def test_home_is_cached_and_refreshed_on_product_change(self):
        self.client.get("/")
        with CaptureQueriesContext(connection) as warm:
            self.client.get("/")
        self.assertLess(len(warm), 8)
        Product.objects.create(name="Brand New Gadget", category=self.category, short_details="s", description="d",
                               base_price=Decimal("9.00"), stock=1, image=image(), is_available=True, vendor=self.vendor)
        self.assertContains(self.client.get("/"), "Brand New Gadget")

    def test_admin_dashboard_refreshes_after_new_order(self):
        admin = User.objects.create_superuser("boss", "b@example.com", "pass12345")
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).context["pending_orders"], 1)
        Order.objects.create(user=self.customer, full_name="A", email="a@example.com", phone="1", address="x",
                             city="y", zip_code="1", total_amount=1, status="Pending")
        self.assertEqual(self.client.get(reverse("admin_dashboard")).context["pending_orders"], 2)

    def test_guest_browsing_creates_no_session_or_cart(self):
        from django.contrib.sessions.models import Session
        sessions, carts = Session.objects.count(), Cart.objects.count()
        for url in ("/", "/shop/", reverse("product_detail", args=[self.product.slug])):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual((Session.objects.count(), Cart.objects.count()), (sessions, carts))


class PaginationAndQueryTests(BaseTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for i in range(30):
            Product.objects.create(name=f"Bulk {i}", category=cls.category, short_details="s", description="d",
                                   base_price=Decimal("1.00") + i, stock=1, image=image(), is_available=True,
                                   vendor=cls.vendor)

    def test_page_size_is_capped_at_100(self):
        from django.test import RequestFactory

        from .pagination import MAX_PAGE_SIZE, page_size
        self.assertEqual(MAX_PAGE_SIZE, 100)
        self.assertEqual(page_size(RequestFactory().get("/?page_size=5000"), 20), 100)
        self.assertEqual(page_size(RequestFactory().get("/?page_size=abc"), 20), 20)
        resp = self.client.get(reverse("shop"), {"page_size": 5})
        self.assertEqual(len(resp.context["products"].object_list), 5)
        self.assertEqual(resp.context["products"].paginator.num_pages, 7)

    def test_list_pages_run_a_fixed_number_of_queries(self):
        """N+1 guard: adding rows must not add queries."""
        pages = [reverse("shop"), reverse("category_products", args=[self.category.slug]),
                 reverse("vendor_detail", args=[self.vendor.vendor_slug]), reverse("product_list")]
        for url in pages:
            with self.subTest(url=url):
                self.client.get(url)
                with CaptureQueriesContext(connection) as few:
                    self.client.get(url, {"page_size": 5})
                with CaptureQueriesContext(connection) as many:
                    self.client.get(url, {"page_size": 30})
                self.assertEqual(len(few), len(many))

    def test_search(self):
        resp = self.client.get(reverse("shop"), {"q": "Bulk 1"})
        names = {p.name for p in resp.context["products"]}
        self.assertIn("Bulk 1", names)
        self.assertNotIn("Test Product", names)


class ImageAndStructuredDataTests(BaseTestCase):
    def test_thumbnails_are_made_on_upload(self):
        from django.core.files.storage import default_storage

        from .images import THUMB_WIDTHS, thumb_name
        self.product.refresh_from_db()
        self.assertTrue(self.product.image_hash)
        for width in THUMB_WIDTHS:
            self.assertTrue(default_storage.exists(thumb_name(self.product.image_hash, width)))

    def test_cards_use_webp_with_size_and_lazy_loading(self):
        html = self.client.get(reverse("shop")).content.decode()
        self.assertIn(".webp", html)
        self.assertIn('loading="lazy"', html)
        self.assertIn('width="1" height="1"', html)  # the 1x1 test image

    def test_product_json_ld(self):
        import json
        import re
        html = self.client.get(reverse("product_detail", args=[self.product.slug])).content.decode()
        block = re.search(r'<script type="application/ld\+json" nonce="[^"]+">(.*?)</script>', html, re.S)
        data = json.loads(block.group(1))
        self.assertEqual(data["@type"], "Product")
        self.assertEqual(data["offers"]["price"], "100.00")
        self.assertEqual(data["offers"]["priceCurrency"], "PKR")
        self.assertEqual(data["offers"]["availability"], "https://schema.org/InStock")


class ObservabilityTests(BaseTestCase):
    def test_request_id_header(self):
        resp = self.client.get("/health/")
        self.assertRegex(resp["X-Request-ID"], r"^[0-9a-f]{32}$")
        resp = self.client.get("/health/", HTTP_X_REQUEST_ID="trace-12345678")
        self.assertEqual(resp["X-Request-ID"], "trace-12345678")
        resp = self.client.get("/health/", HTTP_X_REQUEST_ID="bad id <script>")
        self.assertNotEqual(resp["X-Request-ID"], "bad id <script>")

    def test_json_log_line(self):
        import json
        import logging

        from .observability import JSONFormatter, RequestIDFilter, request_id_var
        token = request_id_var.set("abc123")
        try:
            record = logging.makeLogRecord({"name": "x", "levelname": "INFO", "msg": "hello %s", "args": ("you",),
                                            "path": "/shop/"})
            RequestIDFilter().filter(record)
            line = json.loads(JSONFormatter().format(record))
        finally:
            request_id_var.reset(token)
        self.assertEqual((line["message"], line["request_id"], line["path"]), ("hello you", "abc123", "/shop/"))

    def test_health_reports_cache_failure(self):
        from unittest import mock
        with mock.patch("api.seo.cache.get", return_value=None):
            resp = self.client.get("/health/")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["cache"], "unavailable")


class PostgresSearchTests(BaseTestCase):
    """Full-text search (PostgreSQL only; CI runs on PostgreSQL)."""

    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL full-text search")

    def test_stemmed_and_ranked(self):
        Product.objects.create(name="Wireless Phone Charger", category=self.category, short_details="fast charging",
                               description="d", base_price=Decimal("10.00"), stock=1, image=image(),
                               is_available=True, vendor=self.vendor)
        names = [p.name for p in self.client.get(reverse("shop"), {"q": "phones chargers"}).context["products"]]
        self.assertEqual(names, ["Wireless Phone Charger"])

    def test_query_uses_the_gin_index(self):
        from django.contrib.postgres.search import SearchQuery

        from .search import PRODUCT_VECTOR, SEARCH_CONFIG
        with connection.cursor() as cursor:
            cursor.execute("SET enable_seqscan = off")
        qs = Product.objects.annotate(document=PRODUCT_VECTOR).filter(
            document=SearchQuery("phone", search_type="websearch", config=SEARCH_CONFIG))
        self.assertIn("product_search_gin", qs.explain())
