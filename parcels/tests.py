from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from catalog.models import Category, Product
from core import sms
from core.templatetags.shop import money
from orders.models import Order, OrderItem
from payments.models import Payment
from stores.models import Store

from . import services
from .models import Hub, Parcel, Rider
from .pricing import quote

PAYSWITCH = {"PAYSWITCH_MERCHANT_ID": "TTM-00000001", "PAYSWITCH_API_USER": "wanzam", "PAYSWITCH_API_KEY": "key-123"}
CHECKOUT_URL = "https://test.theteller.net/checkout/checkout/abc123"
S = Parcel.Status


def booking_data(**overrides):
    data = {
        "sender_name": "Ama Mensah", "sender_phone": "0240000001", "sender_email": "ama@x.com",
        "pickup_method": "pickup", "pickup_address": "7 Ring Road", "pickup_city": "Accra", "pickup_region": "Greater Accra",
        "receiver_name": "Kofi Boateng", "receiver_phone": "0200000002", "delivery_address": "22 Prempeh Street",
        "delivery_city": "Kumasi", "delivery_region": "Ashanti", "description": "Books", "size": "small",
        "weight_kg": "1.5", "declared_value": "0", "payment_method": "cash_sender", "no_prohibited_items": "on",
    }
    data.update(overrides)
    return data


@override_settings(SMS_BACKEND="locmem", SITE_URL="https://shop.test", PARCEL_PICKUP_FEE="10.00",
                   PARCEL_INSURANCE_PERCENT="1.5", PARCEL_INSURANCE_MIN_FEE="5.00", PAYSWITCH_MERCHANT_ID="")  # no online payments unless a test turns them on
class ParcelTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sender = User.objects.create_user("ama@x.com", "pw-12345!", first_name="Ama")
        cls.other = User.objects.create_user("other@x.com", "pw-12345!")
        cls.rider_user = User.objects.create_user("rider@x.com", "pw-12345!", first_name="Kwame", phone="0550000009")
        cls.rider = Rider.objects.create(user=cls.rider_user, city="Accra")
        cls.dispatcher = User.objects.create_user("desk@x.com", "pw-12345!", is_staff=True)
        cls.dispatcher.user_permissions.add(Permission.objects.get(codename="dispatch_parcel"))
        cls.hub = Hub.objects.create(name="Kumasi Hub", city="Kumasi", region="Ashanti", address="Harper Road")

    def setUp(self):
        sms.outbox.clear()

    def book(self, user=None, **overrides):
        self.client.force_login(user or self.sender)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(reverse("parcels:book"), booking_data(**overrides))
        return resp

    def texts_to(self, number):
        return [t["message"] for t in sms.outbox if t["to"] == number]

    def advance(self, parcel, status, by=None, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return services.advance(parcel, status, by=by or self.rider_user, rider=self.rider, **kwargs)


class PricingTests(ParcelTestCase):
    def q(self, **kw):
        args = dict(pickup_city="Accra", pickup_region="Greater Accra", delivery_city="Accra",
                    delivery_region="Greater Accra", size="small", weight_kg=Decimal("1"))
        args.update(kw)
        return quote(**args)

    def test_routes_use_default_rates(self):
        self.assertEqual(self.q().delivery_fee, Decimal("25.00"))  # same city
        self.assertEqual(self.q(delivery_city="Tema").delivery_fee, Decimal("35.00"))  # same region
        self.assertEqual(self.q(delivery_city="Kumasi", delivery_region="Ashanti").delivery_fee, Decimal("55.00"))
        self.assertEqual(self.q(delivery_city=" accra ").route, "same_city")  # spacing and case don't matter

    def test_extra_weight_counts_each_started_kg(self):
        self.assertEqual(self.q(weight_kg=Decimal("2")).delivery_fee, Decimal("25.00"))
        self.assertEqual(self.q(weight_kg=Decimal("2.1")).delivery_fee, Decimal("29.00"))  # +1 kg x 4
        self.assertEqual(self.q(weight_kg=Decimal("5")).delivery_fee, Decimal("37.00"))  # +3 kg x 4

    def test_bulky_parcels_have_a_minimum_weight(self):
        q = self.q(size="large", weight_kg=Decimal("1"))
        self.assertEqual(q.charged_weight_kg, Decimal("8.00"))
        self.assertEqual(q.delivery_fee, Decimal("49.00"))  # 25 + 6 x 4

    def test_pickup_and_insurance_fees(self):
        q = self.q(pickup_method="pickup", insured=True, declared_value=Decimal("1000"))
        self.assertEqual((q.pickup_fee, q.insurance_fee, q.total), (Decimal("10.00"), Decimal("15.00"), Decimal("50.00")))
        self.assertEqual(self.q(insured=True, declared_value=Decimal("100")).insurance_fee, Decimal("5.00"))  # minimum
        self.assertEqual(self.q(pickup_method="dropoff").pickup_fee, Decimal("0.00"))

    def test_quote_json(self):
        resp = self.client.get(reverse("parcels:quote_json"), {
            "pickup_method": "dropoff", "dropoff_hub": self.hub.pk, "delivery_city": "Kumasi",
            "delivery_region": "Ashanti", "size": "small", "weight_kg": "1",
        })
        self.assertEqual(resp.json()["total"], "25.00")  # hub is in Kumasi: same city, no pickup fee
        bad = self.client.get(reverse("parcels:quote_json"), {"delivery_city": "Kumasi"}).json()
        self.assertFalse(bad["ok"])


class BookingTests(ParcelTestCase):
    def test_cash_booking_is_priced_on_the_server_and_texts_both_sides(self):
        resp = self.book(total="0.01", delivery_fee="0.01")  # posted prices are ignored
        parcel = Parcel.objects.get()
        self.assertRedirects(resp, parcel.get_absolute_url())
        self.assertEqual((parcel.status, parcel.total), (S.BOOKED, Decimal("65.00")))  # 55 + 10 pickup
        self.assertTrue(parcel.tracking_number.startswith("WP"))
        self.assertEqual(parcel.sender, self.sender)
        self.assertEqual(parcel.events.count(), 1)
        sender_text = self.texts_to("233240000001")[0]
        self.assertIn(f"Parcel {parcel.tracking_number} booked: Accra to Kumasi, GHS 65.00", sender_text)
        self.assertIn("A rider will call you", sender_text)
        self.assertIn("Ama Mensah is sending you a parcel", self.texts_to("233200000002")[0])
        self.assertEqual(mail.outbox[0].to, ["ama@x.com"])

    def test_value_of_contents_is_optional(self):
        self.book(declared_value="")
        self.assertEqual(Parcel.objects.get().declared_value, Decimal("0"))

    def test_receiver_pays_is_told_the_amount(self):
        self.book(payment_method="cash_receiver", pickup_method="dropoff", dropoff_hub=self.hub.pk,
                  pickup_city="", pickup_region="", delivery_city="Kumasi")
        parcel = Parcel.objects.get()
        self.assertEqual((parcel.pickup_city, parcel.pickup_fee), ("Kumasi", Decimal("0.00")))
        self.assertIn("You'll pay GHS 25.00 on delivery", self.texts_to("233200000002")[0])
        self.assertIn("drop it off at Kumasi Hub", self.texts_to("233240000001")[0])

    def test_booking_validation(self):
        cases = [
            ({"pickup_address": ""}, "pickup_address"),
            ({"weight_kg": "45"}, "weight_kg"),
            ({"weight_kg": "0"}, "weight_kg"),
            ({"insured": "on", "declared_value": "0"}, "declared_value"),
            ({"receiver_phone": "123"}, "receiver_phone"),
            ({"pickup_method": "dropoff"}, "dropoff_hub"),
            ({"no_prohibited_items": ""}, "no_prohibited_items"),
            ({"payment_method": "online"}, "payment_method"),  # Paystack not configured
            ({"payment_method": "marketplace"}, "payment_method"),  # only for shop orders
        ]
        for overrides, field in cases:
            resp = self.book(**overrides)
            self.assertEqual(resp.status_code, 200, overrides)
            self.assertIn(field, resp.context["form"].errors, overrides)
        self.assertFalse(Parcel.objects.exists())

    def test_booking_needs_sign_in(self):
        resp = self.client.post(reverse("parcels:book"), booking_data())
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("accounts:login"), resp["Location"])

    @override_settings(**PAYSWITCH)
    def test_online_payment_books_the_parcel_once(self):
        with mock.patch("payments.payswitch.initiate", return_value=CHECKOUT_URL):
            resp = self.book(payment_method="online")
            parcel = Parcel.objects.get()
            self.assertRedirects(resp, reverse("parcels:pay", args=[parcel.tracking_number]), fetch_redirect_response=False)
            self.assertEqual(parcel.status, S.AWAITING_PAYMENT)
            self.assertEqual(sms.outbox, [])  # nobody is told before payment
            resp = self.client.get(reverse("parcels:pay", args=[parcel.tracking_number]))
            self.assertEqual(resp["Location"], CHECKOUT_URL)

        payment = Payment.objects.get()
        self.assertEqual((payment.parcel, payment.order, payment.amount), (parcel, None, Decimal("65.00")))
        self.assertContains(self.client.get(parcel.get_absolute_url()), "Check payment")
        reply = {"code": "000", "status": "approved", "transaction_id": payment.reference, "amount": "000000006500"}
        for _ in range(2):  # return page, then the scheduled check
            with mock.patch("payments.payswitch.status", return_value=reply), self.captureOnCommitCallbacks(execute=True):
                resp = self.client.get(reverse("payments:payswitch_return"), {"transaction_id": payment.reference})
            self.assertRedirects(resp, parcel.get_absolute_url())
        parcel.refresh_from_db()
        self.assertEqual((parcel.status, parcel.payment_status), (S.BOOKED, Parcel.PaymentStatus.PAID))
        self.assertEqual(len(self.texts_to("233240000001")), 1)
        self.assertFalse(parcel.can_cancel)  # paid online: staff handle refunds

    @override_settings(**PAYSWITCH)
    def test_wrong_amount_does_not_book(self):
        with mock.patch("payments.payswitch.initiate", return_value=CHECKOUT_URL):
            self.book(payment_method="online")
            parcel = Parcel.objects.get()
            self.client.get(reverse("parcels:pay", args=[parcel.tracking_number]))
        payment = Payment.objects.get()
        reply = {"code": "000", "status": "approved", "amount": "000000000100"}
        with mock.patch("payments.payswitch.status", return_value=reply):
            self.client.get(reverse("payments:payswitch_return"), {"transaction_id": payment.reference})
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.AWAITING_PAYMENT)

    def test_sender_can_cancel_until_collected(self):
        self.book()
        parcel = Parcel.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("parcels:cancel", args=[parcel.tracking_number]))
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.CANCELLED)
        self.assertIn("was cancelled", self.texts_to("233200000002")[-1])

        self.book()
        parcel = Parcel.objects.exclude(status=S.CANCELLED).get()
        self.advance(parcel, S.PICKED_UP)
        self.client.post(reverse("parcels:cancel", args=[parcel.tracking_number]))
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.PICKED_UP)


class TrackingAndAccessTests(ParcelTestCase):
    def test_public_tracking_hides_personal_details(self):
        self.book()
        parcel = Parcel.objects.get()
        self.client.logout()
        resp = self.client.get(reverse("parcels:track"), {"number": parcel.tracking_number.lower()})
        self.assertRedirects(resp, parcel.get_tracking_url())
        resp = self.client.get(parcel.get_tracking_url())
        self.assertContains(resp, "Kofi B.")
        for private in ["Kofi Boateng", "0200000002", "22 Prempeh", "7 Ring Road", "0240000001"]:
            self.assertNotContains(resp, private)
        self.assertEqual(self.client.get(reverse("parcels:track_number", args=["WPNOTREAL1"])).status_code, 404)

    def test_only_sender_and_staff_see_full_details(self):
        self.book()
        parcel = Parcel.objects.get()
        url = parcel.get_absolute_url()
        self.assertContains(self.client.get(url), "22 Prempeh Street")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse("parcels:label", args=[parcel.tracking_number])).status_code, 404)
        self.assertEqual(self.client.get(reverse("parcels:manage", args=[parcel.tracking_number])).status_code, 403)
        self.assertEqual(self.client.get(reverse("parcels:dispatch")).status_code, 403)
        self.client.force_login(self.dispatcher)
        self.assertContains(self.client.get(reverse("parcels:dispatch")), parcel.tracking_number)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_rider_sees_only_assigned_parcels(self):
        self.book()
        parcel = Parcel.objects.get()
        manage = reverse("parcels:manage", args=[parcel.tracking_number])
        self.client.force_login(self.rider_user)
        self.assertEqual(self.client.get(manage).status_code, 403)
        self.assertNotContains(self.client.get(reverse("parcels:rider_jobs")), manage)

        self.client.force_login(self.dispatcher)
        self.client.post(manage, {"action": "assign", "rider": self.rider.pk})
        self.client.force_login(self.rider_user)
        self.assertContains(self.client.get(reverse("parcels:rider_jobs")), manage)
        # Riders can move the parcel on but not reassign it.
        self.client.post(manage, {"action": "assign", "rider": ""})
        parcel.refresh_from_db()
        self.assertEqual(parcel.rider, self.rider)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(manage, {"action": "status", "status": "picked_up", "location": "Accra"})
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.PICKED_UP)
        self.assertEqual(self.client.get(reverse("parcels:dispatch")).status_code, 403)


class DeliveryFlowTests(ParcelTestCase):
    def test_full_journey_with_cash_on_delivery(self):
        self.book(payment_method="cash_receiver")
        parcel = Parcel.objects.get()
        services.assign(parcel, self.rider, by=self.dispatcher)
        sms.outbox.clear()
        self.advance(parcel, S.PICKED_UP, location="Accra")
        self.advance(parcel, S.IN_TRANSIT, location="Kintampo")
        self.advance(parcel, S.OUT_FOR_DELIVERY, location="Kumasi")
        out = self.texts_to("233200000002")[-1]
        self.assertIn("out for delivery today. Rider: Kwame, 0550000009.", out)
        self.assertIn("Please have GHS 65.00 ready", out)

        with self.assertRaisesMessage(ValueError, "Enter the name"):
            services.advance(parcel, S.DELIVERED, by=self.rider_user)
        with self.assertRaisesMessage(ValueError, "Say why"):
            services.advance(parcel, S.FAILED_ATTEMPT, by=self.rider_user)
        self.advance(parcel, S.FAILED_ATTEMPT, note="Receiver not answering")
        self.assertIn("Receiver not answering", self.texts_to("233200000002")[-1])
        self.advance(parcel, S.OUT_FOR_DELIVERY)
        parcel = self.advance(parcel, S.DELIVERED, received_by="Kofi Boateng")

        self.assertEqual(parcel.payment_status, Parcel.PaymentStatus.PAID)
        self.assertEqual(parcel.cash_collected_by, self.rider)
        self.assertIn("was delivered to Kofi Boateng", self.texts_to("233240000001")[-1])
        public = [e.status for e in parcel.events.filter(is_public=True)]
        self.assertEqual(public[0], S.DELIVERED)
        # booked, collected, in transit, out, failed, out again, delivered
        self.assertEqual(len(public), 7)
        self.assertFalse(parcel.events.get(is_public=False).note == "")  # rider assignment kept internally

    def test_steps_cannot_be_skipped_or_undone(self):
        self.book()
        parcel = Parcel.objects.get()
        for bad in [S.DELIVERED, S.OUT_FOR_DELIVERY, S.BOOKED, "nonsense"]:
            with self.assertRaises(ValueError):
                services.advance(parcel, bad, by=self.rider_user)
        self.advance(parcel, S.PICKED_UP)
        parcel.refresh_from_db()
        self.assertEqual(parcel.payment_status, Parcel.PaymentStatus.PAID)  # sender paid cash at pickup
        with self.assertRaises(ValueError):
            services.advance(parcel, S.BOOKED, by=self.rider_user)
        with self.assertRaises(ValueError):
            services.cancel(parcel, by=self.dispatcher)


class MarketplaceLinkTests(ParcelTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.vendor = User.objects.create_user("v@x.com", "pw-12345!", phone="0270000003")
        cls.store = Store.objects.create(owner=cls.vendor, name="Gadget Hub", city="Accra",
                                         status=Store.Status.APPROVED, phone="0270000003")
        other_vendor = User.objects.create_user("v2@x.com", "pw-12345!")
        cls.other_store = Store.objects.create(owner=other_vendor, name="Other", status=Store.Status.APPROVED)
        cat = Category.objects.create(name="Phones")
        cls.product = Product.objects.create(store=cls.store, category=cat, name="Phone", price=Decimal("100"), stock=5)
        cls.other_product = Product.objects.create(store=cls.other_store, category=cat, name="Lamp", price=Decimal("50"), stock=5)

    def setUp(self):
        super().setUp()
        self.order = Order.objects.create(
            user=self.sender, full_name="Ama Mensah", email="ama@x.com", phone="0240000001", address="1 Main St",
            city="Kumasi", region="Ashanti", subtotal=Decimal("250"), shipping=Decimal("20"), total=Decimal("270"),
        )
        self.item = OrderItem.objects.create(order=self.order, product=self.product, store=self.store, product_name="Phone",
                                             unit_price=Decimal("100"), quantity=2, line_total=Decimal("200"))
        OrderItem.objects.create(order=self.order, product=self.other_product, store=self.other_store,
                                 product_name="Lamp", unit_price=Decimal("50"), quantity=1, line_total=Decimal("50"))

    def ship_url(self):
        return reverse("parcels:book") + f"?order={self.order.number}"

    def test_vendor_ships_an_order_and_the_order_follows_the_parcel(self):
        self.client.force_login(self.vendor)
        detail = self.client.get(reverse("stores:order_detail", args=[self.order.number]))
        self.assertContains(detail, "Accept the items to ship them")
        self.assertRedirects(self.client.get(self.ship_url()), reverse("stores:order_detail", args=[self.order.number]))

        self.item.set_status(OrderItem.Status.PROCESSING)
        self.assertContains(self.client.get(reverse("stores:order_detail", args=[self.order.number])), "Ship with")
        form = self.client.get(self.ship_url()).context["form"]
        self.assertEqual(form.initial["receiver_name"], "Ama Mensah")
        self.assertEqual(form.initial["description"], "2 x Phone")  # only this vendor's items
        self.assertNotIn("payment_method", form.fields)

        data = booking_data(sender_name="Gadget Hub", sender_phone="0270000003", receiver_name="Ama Mensah",
                            receiver_phone="0240000001")
        data.pop("payment_method")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.ship_url(), data)
        parcel = Parcel.objects.get()
        self.assertEqual((parcel.order, parcel.store, parcel.payment_status),
                         (self.order, self.store, Parcel.PaymentStatus.COVERED))
        self.assertEqual(list(parcel.order_items.all()), [self.item])
        self.assertEqual(self.texts_to("233240000001"), [])  # the shop already told the customer
        self.assertIn("Parcel", self.texts_to("233270000003")[0])
        self.assertNotIn("GHS", self.texts_to("233270000003")[0])  # vendor doesn't pay
        # Can't ship the same items twice.
        self.assertRedirects(self.client.get(self.ship_url()), reverse("stores:order_detail", args=[self.order.number]))

        self.advance(parcel, S.PICKED_UP)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, OrderItem.Status.SHIPPED)
        self.assertIn("on its way", self.texts_to("233240000001")[-1])  # order text, not parcel text
        self.advance(parcel, S.OUT_FOR_DELIVERY)
        parcel = self.advance(parcel, S.DELIVERED, received_by="Ama")
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, OrderItem.Status.DELIVERED)
        # Unpaid cash-on-delivery order: the rider collected this vendor's items plus the order's delivery fee.
        self.assertEqual((parcel.order_cash, parcel.cash_collected), (Decimal("220"), Decimal("220")))
        self.assertIsNotNone(parcel.cash_collected_by)
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_paid)  # the other vendor's 50 is still to come

        self.client.force_login(self.sender)
        self.assertContains(self.client.get(self.order.get_absolute_url()), parcel.tracking_number)

    def test_other_vendors_and_shoppers_cannot_ship_the_order(self):
        self.item.set_status(OrderItem.Status.PROCESSING)
        self.client.force_login(self.sender)  # customer, not a vendor
        self.assertEqual(self.client.get(self.ship_url()).status_code, 403)
        self.client.force_login(self.other_store.owner)  # has items in the order, none accepted
        self.assertRedirects(self.client.get(self.ship_url()),
                             reverse("stores:order_detail", args=[self.order.number]))


class PageTests(ParcelTestCase):
    def test_public_pages_render(self):
        for url in [reverse("parcels:landing"), reverse("parcels:track"), reverse("core:home")]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        resp = self.client.get(reverse("parcels:landing"), {  # exactly what the price checker sends
            "pickup_method": "pickup", "pickup_region": "Ashanti", "pickup_city": "Kumasi",
            "delivery_region": "Greater Accra", "delivery_city": "Accra", "size": "small", "weight_kg": "3",
        })
        self.assertContains(resp, "To another region")
        self.assertEqual(resp.context["result"].delivery_fee, Decimal("64.00"))  # 55 + 1 extra kg x 9
        self.assertContains(resp, "Doorstep pickup adds GH₵ 10.00")

    def test_signed_in_pages_render(self):
        self.book()
        parcel = Parcel.objects.get()
        for url in [reverse("parcels:book"), reverse("parcels:list"), parcel.get_absolute_url(),
                    reverse("parcels:label", args=[parcel.tracking_number])]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.dispatcher)
        for url in [reverse("parcels:dispatch"), reverse("parcels:dispatch") + "?view=all&q=Kofi",
                    reverse("parcels:manage", args=[parcel.tracking_number])]:
            self.assertEqual(self.client.get(url).status_code, 200, url)


class TrackingMapTests(ParcelTestCase):
    def map_for(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context["map_data"]

    def test_town_lookup(self):
        from .places import PLACES, REGION_CENTRES, locate
        self.assertEqual(locate("Kumasi hub"), PLACES["kumasi"])
        self.assertEqual(locate("East Legon"), PLACES["east legon"])  # longest name wins
        self.assertEqual(locate("near KINTAMPO junction"), PLACES["kintampo"])
        self.assertEqual(locate("Somewhere new", "Volta"), REGION_CENTRES["volta"])
        self.assertIsNone(locate("Somewhere new"))
        self.assertIsNone(locate(""))

    def test_map_follows_the_parcel_and_public_page_is_approximate(self):
        from .places import PLACES
        self.book()
        parcel = Parcel.objects.get()
        track = reverse("parcels:track_number", args=[parcel.tracking_number])

        data = self.map_for(track)
        self.assertEqual((data["from"]["lat"], data["from"]["lng"]), PLACES["accra"])
        self.assertEqual((data["to"]["lat"], data["to"]["lng"]), PLACES["kumasi"])
        self.assertEqual((data["current"]["lat"], data["current"]["lng"]), PLACES["accra"])  # waiting for pickup
        self.assertContains(self.client.get(track), 'id="parcel-map-data"')

        self.advance(parcel, S.PICKED_UP, location="Accra")
        self.advance(parcel, S.IN_TRANSIT, location="On the N6", latitude=Decimal("6.123456"), longitude=Decimal("-1.234567"))
        public = self.map_for(track)
        self.assertEqual((public["current"]["lat"], public["current"]["lng"]), (6.12, -1.23))
        self.assertFalse(public["precise"])
        mine = self.map_for(reverse("parcels:detail", args=[parcel.tracking_number]))
        self.assertEqual((mine["current"]["lat"], mine["current"]["lng"]), (6.123456, -1.234567))
        self.assertTrue(mine["trail"][-1]["gps"])

        self.advance(parcel, S.OUT_FOR_DELIVERY, location="Kumasi")
        parcel = self.advance(parcel, S.DELIVERED, received_by="Kofi")
        done = self.map_for(track)
        self.assertTrue(done["delivered"])
        self.assertEqual((done["current"]["lat"], done["current"]["lng"]), PLACES["kumasi"])

    def test_rider_can_attach_gps_to_an_update(self):
        self.book()
        parcel = Parcel.objects.get()
        services.assign(parcel, self.rider, by=self.dispatcher)
        self.client.force_login(self.rider_user)
        url = reverse("parcels:manage", args=[parcel.tracking_number])
        self.assertContains(self.client.get(url), "Add my location to the map")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"action": "status", "status": S.PICKED_UP, "location": "Accra",
                                   "latitude": "5.60371234", "longitude": "-0.18701234"})
        event = parcel.events.get(status=S.PICKED_UP)
        self.assertEqual((event.latitude, event.longitude), (Decimal("5.603712"), Decimal("-0.187012")))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"action": "status", "status": S.IN_TRANSIT, "location": "Kintampo", "latitude": "7.5"})
        event = parcel.events.get(status=S.IN_TRANSIT)
        self.assertIsNone(event.latitude)  # half a position is dropped
        self.client.post(url, {"action": "status", "status": S.OUT_FOR_DELIVERY, "latitude": "95", "longitude": "0"})
        self.assertFalse(parcel.events.filter(status=S.OUT_FOR_DELIVERY).exists())  # not a real latitude

    def test_dropoff_hub_coordinates_are_the_start(self):
        Hub.objects.filter(pk=self.hub.pk).update(latitude=Decimal("6.700000"), longitude=Decimal("-1.600000"))
        self.book(pickup_method="dropoff", dropoff_hub=self.hub.pk, pickup_city="Kumasi", pickup_region="Ashanti",
                  delivery_city="Tamale", delivery_region="Northern")
        parcel = Parcel.objects.get()
        data = self.map_for(reverse("parcels:track_number", args=[parcel.tracking_number]))
        self.assertEqual(data["from"], {"lat": 6.7, "lng": -1.6, "label": "Kumasi Hub"})

    def test_cancelled_parcel_has_no_current_position(self):
        self.book()
        parcel = Parcel.objects.get()
        services.cancel(parcel, by=self.dispatcher)
        data = self.map_for(reverse("parcels:track_number", args=[parcel.tracking_number]))
        self.assertIsNone(data["current"])


class PrintSheetTests(ParcelTestCase):
    """Staff print A4 dispatch sheets for parcels and delivery sheets for orders; customers, riders and vendors can't."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.vendor = User.objects.create_user("v@x.com", "pw-12345!")
        cls.store = Store.objects.create(owner=cls.vendor, name="Gadget Hub", status=Store.Status.APPROVED)
        cls.other_store = Store.objects.create(owner=User.objects.create_user("v2@x.com", "pw-12345!"), name="Other",
                                               status=Store.Status.APPROVED)

    def setUp(self):
        super().setUp()
        self.order = Order.objects.create(
            user=self.sender, full_name="Ama Mensah", email="ama@x.com", phone="0240000001", address="1 Main St",
            city="Kumasi", region="Ashanti", subtotal=Decimal("250"), shipping=Decimal("20"), total=Decimal("270"),
        )
        OrderItem.objects.create(order=self.order, store=self.store, product_name="Phone",
                                 unit_price=Decimal("100"), quantity=2, line_total=Decimal("200"))
        OrderItem.objects.create(order=self.order, store=self.other_store, product_name="Lamp",
                                 unit_price=Decimal("50"), quantity=1, line_total=Decimal("50"))
        self.book()
        self.parcel = Parcel.objects.latest("created_at")

    def test_dispatcher_prints_several_parcel_sheets(self):
        self.book(receiver_name="Yaa Asantewaa")
        second = Parcel.objects.latest("created_at")
        self.client.force_login(self.dispatcher)
        url = reverse("parcels:dispatch_sheets") + f"?n={self.parcel.tracking_number}&n={second.tracking_number}"
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertEqual(html.count('class="ps-sheet"'), 2)
        self.assertIn("Kofi Boateng", html)
        self.assertIn("Yaa Asantewaa", html)
        self.assertIn(f"COLLECT {money(self.parcel.total)} AT PICKUP", html)  # cash from the sender
        self.assertIn("<svg", html)  # barcode and QR code

    def test_only_dispatch_staff_print_parcel_sheets(self):
        url = reverse("parcels:dispatch_sheets") + f"?n={self.parcel.tracking_number}"
        for user in (self.sender, self.rider_user, self.vendor):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403, user)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)  # to sign in
        self.client.force_login(self.dispatcher)
        self.assertEqual(self.client.get(reverse("parcels:dispatch_sheets") + "?n=NOPE").status_code, 404)

    def test_order_delivery_sheet(self):
        self.client.force_login(self.dispatcher)
        page = self.client.get(reverse("orders:delivery_sheets") + f"?n={self.order.number}")
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn("From Gadget Hub", html)
        self.assertIn("From Other", html)
        self.assertIn(f"COLLECT {money(self.order.total)} ON DELIVERY", html)  # cash on delivery, unpaid

        self.order.mark_paid()
        html = self.client.get(reverse("orders:delivery_sheets") + f"?n={self.order.number}").content.decode()
        self.assertIn("PAID: NOTHING TO COLLECT", html)

    def test_customers_and_vendors_cant_print_order_sheets(self):
        url = reverse("orders:delivery_sheets") + f"?n={self.order.number}"
        for user in (self.sender, self.vendor, self.rider_user):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403, user)

    def test_print_buttons_for_staff_only(self):
        self.client.force_login(self.dispatcher)
        self.assertContains(self.client.get(reverse("parcels:dispatch")), "Print sheets")
        self.assertContains(self.client.get(reverse("parcels:manage", args=[self.parcel.tracking_number])),
                            "Print dispatch sheet")
        self.client.force_login(self.sender)
        self.assertNotContains(self.client.get(reverse("parcels:detail", args=[self.parcel.tracking_number])),
                               "dispatch sheet")
