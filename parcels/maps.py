"""The points for a parcel's tracking map: where it started, where it's going, where it has been and where it is now."""
from django.conf import settings
from django.urls import reverse

from .models import Parcel
from .places import as_point, locate

S = Parcel.Status


def _round(point, precise):
    # The public tracking page only gets positions to about a kilometre, so it can't reveal a doorstep.
    return point if precise else (round(point[0], 2), round(point[1], 2))


def _hub_point(hub):
    return as_point(hub.latitude, hub.longitude) or locate(hub.city, hub.region)


def parcel_map(parcel, events, *, precise=False):
    """A dict for the map script, or None if no point of the journey can be placed."""
    if parcel.pickup_method == Parcel.PickupMethod.DROPOFF and parcel.dropoff_hub:
        start, start_label = _hub_point(parcel.dropoff_hub), parcel.dropoff_hub.name
    else:
        start, start_label = locate(parcel.pickup_city, parcel.pickup_region), parcel.pickup_city
    end = locate(parcel.delivery_city, parcel.delivery_region)
    if not start and not end:
        return None

    trail = []
    for e in sorted(events, key=lambda e: (e.created_at, e.pk)):
        gps = as_point(e.latitude, e.longitude)
        point = _round(gps, precise) if gps else locate(e.location)
        if point:
            trail.append({"lat": point[0], "lng": point[1], "status": e.get_status_display(), "state": e.status,
                          "place": e.location, "when": e.created_at.isoformat(), "gps": bool(gps)})

    status = parcel.status
    here, label = None, ""
    if status in (S.AWAITING_PAYMENT, S.BOOKED):
        here, label = start, start_label  # not collected yet
    elif status == S.DELIVERED:
        last = trail[-1] if trail and trail[-1]["state"] == S.DELIVERED else None
        here, label = ((last["lat"], last["lng"]), last["place"]) if last else (end, parcel.delivery_city)
        label = label or parcel.delivery_city
    elif status != S.CANCELLED:
        if trail:
            here, label = (trail[-1]["lat"], trail[-1]["lng"]), trail[-1]["place"]
        else:
            here, label = start, start_label
    current = None
    if here:
        current = {"lat": here[0], "lng": here[1], "label": label, "status": parcel.get_status_display(), "state": status}

    def point(p, label):
        return {"lat": p[0], "lng": p[1], "label": label} if p else None

    live = None
    if status == S.OUT_FOR_DELIVERY and parcel.rider_id:
        spot = parcel.rider.live_point
        if spot:
            spot = _round(spot, precise)
            live = {"lat": spot[0], "lng": spot[1], "at": parcel.rider.live_at.isoformat()}

    return {
        "from": point(start, start_label),
        "live": live,
        # While out for delivery the map asks for the rider's position every 30 seconds.
        "live_url": reverse("parcels:track_live", args=[parcel.tracking_number]) if status == S.OUT_FOR_DELIVERY else None,
        "to": point(end, parcel.delivery_city),
        "trail": trail,
        "current": current,
        "delivered": status == S.DELIVERED,
        "precise": precise,
        "tiles": settings.MAP_TILE_URL,
        "attribution": settings.MAP_TILE_ATTRIBUTION,
    }
