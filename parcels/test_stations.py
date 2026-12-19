"""Pickup stations: customers collect shop orders and parcels; the station officer confirms receipt, then hands over."""
from decimal import Decimal

from django.urls import reverse

from accounts.models import User
from core.tests import MarketplaceTestCase
from orders.models import Order, OrderItem

from . import services, settlements
from .models import Hub, Parcel, StationOfficer
from .tests import ParcelTestCase

S = Parcel.Status


class StationSetup:
    @classmethod
    def make_station(cls, **kw):
        kw.setdefault("name", "Kumasi Station")
        kw.setdefault("city", "Kumasi")
        kw.setdefault("region", "Ashanti")
        kw.setdefault("address", "Adum Road")
        return Hub.objects.create(is_pickup_station=True, **kw)


class StationParcelTests(StationSetup, ParcelTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.station = cls.make_station(pickup_discount=Decimal("10.00"))
        cls.officer_user = User.objects.create_user("officer@x.com", "pw-12345!", first_name="Efua")
        cls.officer = StationOfficer.objects.create(user=cls.officer_user, hub=cls.station)

    def book_to_station(self, **kw):
        self.book(delivery_method="station", delivery_hub=str(self.station.pk), delivery_address="",
                  delivery_city="", delivery_region="", **kw)
        return Parcel.objects.latest("pk")

    def test_booking_to_a_station_uses_its_address_and_discount(self):
        parcel = self.book_to_station()
        self.assertTrue(parcel.to_station)
        self.assertEqual((parcel.delivery_city, parcel.delivery_region), ("Kumasi", "Ashanti"))
        self.assertIn("Kumasi Station", parcel.delivery_address)
        self.assertEqual(parcel.delivery_fee, Decimal("45.00"))  # other region 55.00, less the 10.00 discount

    def test_only_the_officer_can_confirm_receipt(self):
        parcel = self.book_to_station()
        self.advance(parcel, S.PICKED_UP)
        self.advance(parcel, S.OUT_FOR_DELIVERY)
        with self.assertRaisesMessage(ValueError, "Only the pickup station's officer"):
            self.advance(parcel, S.AT_STATION)  # the rider can't
        with self.assertRaisesMessage(ValueError, "must confirm receiving"):
            self.advance(parcel, S.DELIVERED, received_by="Kofi")  # nor skip the station

    def test_officer_receives_then_hands_over_and_holds_the_cash(self):
        parcel = self.book_to_station(payment_method="cash_receiver")
        services.assign(parcel, self.rider, by=self.dispatcher)
        self.advance(parcel, S.PICKED_UP)
        self.advance(parcel, S.OUT_FOR_DELIVERY)
        self.client.force_login(self.officer_user)
        page = self.client.get(reverse("parcels:station"))
        self.assertContains(page, parcel.tracking_number)

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("parcels:station"), {"action": "receive", "number": parcel.tracking_number})
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.AT_STATION)
        self.assertTrue(any("ready for collection at Kumasi Station" in t for t in self.texts_to("233200000002")))
        # The rider who brought it is paid for the delivery.
        self.assertEqual(parcel.events.get(status=S.AT_STATION).rider_pay, self.rider.pay_per_delivery)

        # Not handed over without the ID check and the cash.
        self.client.post(reverse("parcels:station"), {"action": "handover", "number": parcel.tracking_number,
                                                      "received_by": "Kofi Boateng", "checked": "1"})
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.AT_STATION)

        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("parcels:station"), {"action": "handover", "number": parcel.tracking_number,
                                                          "received_by": "Kofi Boateng", "checked": "1",
                                                          "cash_taken": "1"})
        parcel.refresh_from_db()
        self.assertEqual((parcel.status, parcel.received_by), (S.DELIVERED, "Kofi Boateng"))
        self.assertEqual(parcel.cash_officer, self.officer)
        self.assertIsNone(parcel.cash_collected_by)
        self.assertEqual(settlements.officer_summary(self.officer)["cash"], parcel.total)

        handin = settlements.record_officer_handin(self.officer, by=self.dispatcher)
        self.assertEqual(handin.amount, parcel.total)
        self.assertEqual(settlements.officer_summary(self.officer)["cash"], Decimal("0.00"))

    def test_other_officers_and_strangers_are_kept_out(self):
        other_station = self.make_station(name="Tamale Station", city="Tamale", region="Northern")
        other = User.objects.create_user("o2@x.com", "pw-12345!")
        StationOfficer.objects.create(user=other, hub=other_station)
        parcel = self.book_to_station()
        self.client.force_login(other)
        resp = self.client.post(reverse("parcels:station"), {"action": "receive", "number": parcel.tracking_number})
        self.assertEqual(resp.status_code, 404)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("parcels:station")).status_code, 403)

    def test_seller_can_drop_a_booked_parcel_at_the_station(self):
        parcel = self.book_to_station()
        with self.captureOnCommitCallbacks(execute=True):
            services.advance(parcel, S.AT_STATION, by=self.officer_user, officer=self.officer)
        parcel.refresh_from_db()
        self.assertEqual(parcel.status, S.AT_STATION)
        self.assertEqual(parcel.cash_officer, self.officer)  # the sender paid the fee there (cash_sender)
        self.assertEqual(parcel.cash_collected, parcel.total)

    def test_door_parcels_never_go_to_a_station(self):
        self.book()
        parcel = Parcel.objects.latest("pk")
        self.assertFalse(parcel.to_station)
        with self.assertRaisesMessage(ValueError, "not a pickup station"):
            services.advance(parcel, S.AT_STATION, by=self.officer_user, officer=self.officer)


class StationCheckoutTests(StationSetup, MarketplaceTestCase):
    def checkout_to(self, station):
        return self.client.post(reverse("orders:checkout"), {
            "full_name": "Ama Mensah", "email": "c@x.com", "phone": "0240000000", "delivery_method": "station",
            "pickup_station": station.pk, "address": "", "city": "", "region": "", "payment_method": "cod",
        })

    def test_no_station_choice_until_one_is_set_up(self):
        self.client.force_login(self.shopper)
        self.add(self.pa)
        resp = self.client.get(reverse("orders:checkout"))
        self.assertNotIn("delivery_method", resp.context["form"].fields)
        self.assertNotContains(resp, "Pick up at a station")

    def test_order_to_a_station_is_cheaper_and_fills_the_address(self):
        station = self.make_station(name="Accra Mall Station", city="Accra", region="Greater Accra",
                                    pickup_discount=Decimal("5.00"))
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.assertContains(self.client.get(reverse("orders:checkout")), "Pick up at a station")
        self.checkout_to(station)
        order = Order.objects.get()
        self.assertEqual(order.pickup_station, station)
        self.assertEqual(order.shipping, Decimal("15.00"))  # 20.00 home delivery, less 5.00
        self.assertIn("Accra Mall Station", order.address)
        self.assertEqual((order.city, order.region), ("Accra", "Greater Accra"))

    def test_seller_booking_for_a_station_order_goes_to_the_station(self):
        station = self.make_station()
        self.client.force_login(self.shopper)
        self.add(self.pa)
        self.checkout_to(station)
        order = Order.objects.get()
        item = order.items.get()
        item.set_status(OrderItem.Status.PROCESSING)
        self.client.force_login(self.vendor_a)
        resp = self.client.get(reverse("parcels:book") + f"?order={order.number}")
        form = resp.context["form"]
        self.assertEqual(form.initial["delivery_method"], Parcel.DeliveryMethod.STATION)
        self.assertEqual(form.initial["delivery_hub"], station.pk)
