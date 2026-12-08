"""Cash on delivery for shop orders, riders' cash hand-ins and rider pay."""
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.urls import reverse

from accounts.models import User
from orders.models import Order, OrderItem

from . import services, settlements
from .models import CashHandIn, Parcel, ParcelEvent, RiderPayout
from .tests import MarketplaceLinkTests, ParcelTestCase, booking_data

S = Parcel.Status


class ShopOrderCashTests(MarketplaceLinkTests):
    """Reuses the two-vendor order from MarketplaceLinkTests (items 200 + 50, delivery 20, total 270)."""

    def ship(self, store, vendor, items):
        self.client.force_login(vendor)
        for item in items:
            item.set_status(OrderItem.Status.PROCESSING)
        data = booking_data(sender_name=store.name, sender_phone="0270000003")
        data.pop("payment_method")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("parcels:book") + f"?order={self.order.number}", data)
        return Parcel.objects.filter(store=store).latest("pk")

    def deliver(self, parcel):
        services.assign(parcel, self.rider, by=self.dispatcher)
        for status in (S.PICKED_UP, S.OUT_FOR_DELIVERY):
            parcel = self.advance(parcel, status)
        return self.advance(parcel, S.DELIVERED, received_by="Ama")

    def test_order_is_paid_once_every_parcel_collected_its_cash(self):
        lamp = self.order.items.get(store=self.other_store)
        first = self.ship(self.store, self.vendor, [self.item])
        second = self.ship(self.other_store, self.other_store.owner, [lamp])
        self.assertEqual((first.order_cash, second.order_cash), (Decimal("220.00"), Decimal("50.00")))
        label = self.client.get(reverse("parcels:label", args=[second.tracking_number]))
        self.assertContains(label, "COLLECT GH₵ 50.00 ON DELIVERY")

        self.deliver(first)
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_paid)
        self.deliver(second)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_paid)
        self.assertEqual(settlements.summary(self.rider)["cash"], Decimal("270.00"))

    def test_paid_orders_need_no_cash(self):
        self.order.payment_method = Order.PaymentMethod.ONLINE
        self.order.save()
        self.order.mark_paid()
        parcel = self.ship(self.store, self.vendor, [self.item])
        self.assertEqual(parcel.order_cash, 0)
        self.assertEqual(self.deliver(parcel).cash_collected, 0)

    def test_cancelled_items_are_not_charged(self):
        lamp = self.order.items.get(store=self.other_store)
        lamp.status = OrderItem.Status.CANCELLED
        lamp.save()
        parcel = self.ship(self.store, self.vendor, [self.item])
        self.assertEqual(parcel.order_cash, Decimal("220.00"))
        self.deliver(parcel)
        self.order.refresh_from_db()
        self.assertTrue(self.order.is_paid)  # 270 - 50 cancelled = 220, all collected


class RiderMoneyTests(ParcelTestCase):
    def deliver_cash_parcel(self, **booking):
        self.book(**booking)
        parcel = Parcel.objects.latest("pk")
        services.assign(parcel, self.rider, by=self.dispatcher)
        for status in (S.PICKED_UP, S.OUT_FOR_DELIVERY):
            parcel = self.advance(parcel, status)
        return self.advance(parcel, S.DELIVERED, received_by="Kofi")

    def test_cash_and_pay_add_up_and_are_settled_once(self):
        self.rider.pay_per_pickup, self.rider.pay_per_delivery = Decimal("4"), Decimal("9")
        self.rider.save()
        a = self.deliver_cash_parcel()  # sender pays cash at pickup
        b = self.deliver_cash_parcel(payment_method="cash_receiver")
        s = settlements.summary(self.rider)
        self.assertEqual(s["cash"], a.total + b.total)
        self.assertEqual((s["pay"], s["jobs"]), (Decimal("26.00"), 4))  # 2 pickups + 2 deliveries

        handin = settlements.record_handin(self.rider, by=self.dispatcher, expected_amount=s["cash"])
        self.assertEqual(set(handin.parcels.all()), {a, b})
        payout = settlements.record_payout(self.rider, by=self.dispatcher, method="cash")
        self.assertEqual(payout.amount, Decimal("26.00"))
        self.assertEqual(settlements.summary(self.rider), {"cash": 0, "cash_parcels": 0, "pay": 0, "jobs": 0})
        with self.assertRaises(settlements.SettlementError):
            settlements.record_handin(self.rider, by=self.dispatcher)

    def test_rate_changes_do_not_change_past_pay(self):
        self.deliver_cash_parcel()
        self.rider.pay_per_delivery = Decimal("99")
        self.rider.save()
        self.assertEqual(settlements.summary(self.rider)["pay"], Decimal("15.00"))  # default 5 + 10

    def test_steps_recorded_by_the_desk_earn_nothing(self):
        self.book()
        parcel = Parcel.objects.latest("pk")
        with self.captureOnCommitCallbacks(execute=True):
            services.advance(parcel, S.PICKED_UP, by=self.dispatcher)
        self.assertFalse(ParcelEvent.objects.filter(rider_pay__gt=0).exists())

    def test_amount_changed_while_staff_was_looking(self):
        self.deliver_cash_parcel()
        with self.assertRaisesMessage(settlements.SettlementError, "changed"):
            settlements.record_handin(self.rider, by=self.dispatcher, expected_amount="1.00")
        with self.assertRaisesMessage(settlements.SettlementError, "reference"):
            settlements.record_payout(self.rider, by=self.dispatcher, method="momo")

    def test_rider_page_and_admin(self):
        parcel = self.deliver_cash_parcel()
        self.client.force_login(self.rider_user)
        resp = self.client.get(reverse("parcels:rider_jobs"))
        self.assertEqual(resp.context["money"]["cash"], parcel.total)

        boss = User.objects.create_superuser("boss@x.com", "pw-12345!")
        self.client.force_login(boss)
        self.assertContains(self.client.get(reverse("admin:parcels_rider_money")), "Settle up")
        url = reverse("admin:parcels_rider_settle", args=[self.rider.pk])
        self.assertContains(self.client.get(url), parcel.tracking_number)
        self.client.post(url, {"what": "cash", "expected_amount": str(parcel.total)})
        self.client.post(url, {"what": "pay", "method": "momo", "reference": "MP1", "expected_amount": "15.00"})
        self.assertEqual(CashHandIn.objects.get().received_by, boss)
        self.assertEqual(RiderPayout.objects.get().reference, "MP1")
        for name in ["admin:parcels_cashhandin_changelist", "admin:parcels_riderpayout_changelist"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_staff_without_permission_cannot_settle(self):
        parcel = self.deliver_cash_parcel()
        self.client.force_login(self.dispatcher)  # staff, but no hand-in/payout permissions
        self.dispatcher.user_permissions.add(Permission.objects.get(codename="view_rider"))
        self.client.post(reverse("admin:parcels_rider_settle", args=[self.rider.pk]),
                         {"what": "cash", "expected_amount": str(parcel.total)})
        self.assertFalse(CashHandIn.objects.exists())
