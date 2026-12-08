"""Live rider position on the tracking map, and QR code / barcode on labels."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from . import services
from .models import Parcel, Rider
from .tests import ParcelTestCase

S = Parcel.Status


class LiveLocationTests(ParcelTestCase):
    def out_for_delivery(self):
        self.book()
        parcel = Parcel.objects.latest("pk")
        services.assign(parcel, self.rider, by=self.dispatcher)
        parcel = self.advance(parcel, S.PICKED_UP)
        return self.advance(parcel, S.OUT_FOR_DELIVERY)

    def share(self, lat="5.603717", lng="-0.186964"):
        self.client.force_login(self.rider_user)
        return self.client.post(reverse("parcels:rider_location"), {"lat": lat, "lng": lng})

    def test_rider_shares_and_tracking_shows_it(self):
        parcel = self.out_for_delivery()
        self.assertEqual(self.share().json(), {"ok": True})
        self.client.logout()
        live = self.client.get(reverse("parcels:track_live", args=[parcel.tracking_number])).json()["live"]
        self.assertEqual((live["lat"], live["lng"]), (5.6, -0.19))  # public: about 1 km
        self.client.force_login(self.sender)
        live = self.client.get(reverse("parcels:track_live", args=[parcel.tracking_number])).json()["live"]
        self.assertEqual((live["lat"], live["lng"]), (5.603717, -0.186964))  # the sender sees it exactly
        page = self.client.get(reverse("parcels:track_number", args=[parcel.tracking_number]))
        self.assertIsNotNone(page.context["map_data"]["live_url"])

    def test_hidden_unless_out_for_delivery_and_fresh(self):
        self.book()
        parcel = Parcel.objects.latest("pk")
        services.assign(parcel, self.rider, by=self.dispatcher)
        self.share()
        url = reverse("parcels:track_live", args=[parcel.tracking_number])
        self.assertIsNone(self.client.get(url).json()["live"])  # only booked
        parcel = self.advance(parcel, S.PICKED_UP)
        parcel = self.advance(parcel, S.OUT_FOR_DELIVERY)
        self.assertIsNotNone(self.client.get(url).json()["live"])
        Rider.objects.filter(pk=self.rider.pk).update(live_at=timezone.now() - timedelta(minutes=11))
        self.assertIsNone(self.client.get(url).json()["live"])  # stale

    def test_stop_sharing_and_bad_input(self):
        parcel = self.out_for_delivery()
        self.share()
        self.client.post(reverse("parcels:rider_location_stop"))
        self.assertIsNone(self.client.get(reverse("parcels:track_live", args=[parcel.tracking_number])).json()["live"])
        self.assertEqual(self.share(lat="95").status_code, 400)
        self.assertEqual(self.share(lat="abc").status_code, 400)

    def test_only_riders_can_send_a_position(self):
        self.client.force_login(self.sender)
        resp = self.client.post(reverse("parcels:rider_location"), {"lat": "5.6", "lng": "-0.2"})
        self.assertEqual(resp.status_code, 403)


class LabelCodeTests(ParcelTestCase):
    def test_label_has_qr_and_barcode(self):
        self.book()
        parcel = Parcel.objects.latest("pk")
        resp = self.client.get(reverse("parcels:label", args=[parcel.tracking_number]))
        self.assertContains(resp, 'class="segno"')  # QR code
        self.assertContains(resp, 'id="barcode_group"')  # Code 128 barcode
        self.assertNotContains(resp, "<?xml")
