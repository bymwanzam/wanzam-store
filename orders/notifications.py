"""Order emails and text messages (SMS) to customers, vendors and the Wanzam team.

Every public function schedules its messages to go out after the current database
transaction commits, and a failure to send is logged but never breaks the
checkout, payment or status update that triggered it. Texts are kept short and
link to the full details; the email carries everything.
"""
import logging
from collections import defaultdict

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from core import sms
from core.models import SiteSettings
from core.tasks import run_later

from .models import Order, OrderItem

log = logging.getLogger(__name__)


def _send(subject, to, template, context):
    to = [addr for addr in to if addr]
    if not to:
        return
    context = {**context, "SITE_NAME": SiteSettings.name(), "SITE_URL": settings.SITE_URL, "subject": subject}
    try:
        text = render_to_string(f"emails/{template}.txt", context)
        html = render_to_string(f"emails/{template}.html", context)
        msg = EmailMultiAlternatives(f"{SiteSettings.name()}: {subject}", text, settings.DEFAULT_FROM_EMAIL, to)
        msg.attach_alternative(html, "text/html")
        msg.send()
        log.info("Sent %r to %s", subject, ", ".join(to))
    except Exception:  # noqa: BLE001 - email must never break the order flow
        log.exception("Could not send %r to %s", subject, ", ".join(to))


def _text(phone, message):
    sms.send(phone, f"{SiteSettings.name()}: {message}")


def _amount(value):
    return f"{settings.CURRENCY} {value:,.2f}"


def _later(fn, *args):
    """Send after the transaction commits (in the background worker when BACKGROUND_TASKS is on)."""
    run_later(f"{fn.__module__}.{fn.__name__}", *args)


def _load(order_id):
    return Order.objects.prefetch_related("items__store__owner").get(pk=order_id)


def _items_by_store(order):
    groups = defaultdict(list)
    for item in order.items.all():
        if item.store_id:
            groups[item.store].append(item)
    return groups


def _vendor_address(store):
    return store.email or store.owner.email


def _vendor_phone(store):
    return store.phone or store.owner.phone


def _item_list(items):
    return ", ".join(f"{i.quantity} x {sms.shorten(i.product_name, 25)}" for i in items)


def _order_url(order):
    return f"{settings.SITE_URL}{order.get_absolute_url()}"


def _vendor_order_url(order):
    from django.urls import reverse

    return f"{settings.SITE_URL}{reverse('stores:order_detail', args=[order.number])}"


# ---- Senders (run after commit) -------------------------------------------------

def _send_confirmation(order_id, paid):
    order = _load(order_id)
    subject = f"Payment received for order {order.number}" if paid else f"Order {order.number} confirmed"
    _send(subject, [order.email], "order_confirmation", {"order": order, "paid": paid, "url": _order_url(order)})
    if paid:
        _text(order.phone, f"Payment of {_amount(order.total)} received for order {order.number}. "
                           f"We'll text you when it ships. {_order_url(order)}")
    else:
        _text(order.phone, f"Order {order.number} confirmed. Total {_amount(order.total)}, pay cash on delivery. "
                           f"We'll text you when it ships. {_order_url(order)}")

    for store, items in _items_by_store(order).items():
        _send(
            f"New order {order.number}" + (" (paid)" if paid else ""),
            [_vendor_address(store)],
            "vendor_new_order",
            {
                "order": order, "store": store, "items": items, "paid": paid,
                "earning": sum(i.vendor_earning for i in items), "url": _vendor_order_url(order),
            },
        )
        how = "Paid online" if paid else "Cash on delivery"
        _text(_vendor_phone(store), f"New order {order.number}: {_item_list(items)}. "
                                    f"You earn {_amount(sum(i.vendor_earning for i in items))}. {how}. "
                                    f"{_vendor_order_url(order)}")

    if settings.ORDER_NOTIFICATION_EMAILS:
        _send(f"New order {order.number}", settings.ORDER_NOTIFICATION_EMAILS, "staff_new_order",
              {"order": order, "paid": paid, "url": f"{settings.SITE_URL}/admin/orders/order/{order.pk}/change/"})
    for phone in settings.ORDER_NOTIFICATION_PHONES:
        _text(phone, f"New order {order.number}, {_amount(order.total)}, "
                     f"{'paid online' if paid else 'cash on delivery'}, {order.city}.")


def _send_item_update(item_id):
    item = OrderItem.objects.select_related("order", "store").get(pk=item_id)
    order = item.order
    titles = {
        OrderItem.Status.PROCESSING: "is being prepared",
        OrderItem.Status.SHIPPED: "is on its way",
        OrderItem.Status.DELIVERED: "was delivered",
        OrderItem.Status.CANCELLED: "was cancelled by the seller",
    }
    _send(f"Your {item.product_name} {titles.get(item.status, 'was updated')}", [order.email], "item_status",
          {"order": order, "item": item, "url": _order_url(order)})
    name = sms.shorten(item.product_name, 30)
    texts = {
        OrderItem.Status.SHIPPED: f"Your {name} (order {order.number}) is on its way."
                                  + (" Please have cash ready on delivery." if not order.is_paid else ""),
        OrderItem.Status.DELIVERED: f"Your {name} (order {order.number}) was delivered. Thank you for shopping with us!",
        OrderItem.Status.CANCELLED: f"Sorry, the seller cancelled {name} from order {order.number}. {_order_url(order)}",
    }
    if item.status in texts:
        _text(order.phone, texts[item.status])


def _send_cancelled(order_id, by_customer):
    order = _load(order_id)
    _send(f"Order {order.number} cancelled", [order.email], "order_cancelled",
          {"order": order, "by_customer": by_customer, "url": _order_url(order)})
    if by_customer:
        message = f"Order {order.number} was cancelled as you asked."
    else:
        message = f"Sorry, order {order.number} had to be cancelled."
    message += f" Your payment of {_amount(order.total)} will be refunded." if order.is_paid else " You have not been charged."
    _text(order.phone, message)
    if order.payment_method == Order.PaymentMethod.ONLINE and not order.is_paid:
        return  # vendors were never told about this unpaid order
    for store, items in _items_by_store(order).items():
        _send(f"Order {order.number} cancelled - do not ship", [_vendor_address(store)], "vendor_order_cancelled",
              {"order": order, "store": store, "items": items, "url": _vendor_order_url(order)})
        _text(_vendor_phone(store), f"Order {order.number} was CANCELLED. Do not ship: {_item_list(items)}.")


# ---- Public hooks ----------------------------------------------------------------

def order_placed(order):
    """Call after checkout. Card/MoMo orders wait for payment before anyone is notified."""
    if order.payment_method == Order.PaymentMethod.COD:
        _later(_send_confirmation, order.pk, False)


def order_paid(order):
    """Call once when an online payment is confirmed."""
    _later(_send_confirmation, order.pk, True)


# Statuses worth emailing/texting the customer about (accepting an item is internal).
CUSTOMER_ITEM_UPDATES = {OrderItem.Status.SHIPPED, OrderItem.Status.DELIVERED, OrderItem.Status.CANCELLED}


def item_status_changed(item):
    """Call after a vendor moves an item on. Whole-order cancellations use order_cancelled instead."""
    if item.status in CUSTOMER_ITEM_UPDATES:
        _later(_send_item_update, item.pk)


def order_cancelled(order, by_customer):
    _later(_send_cancelled, order.pk, by_customer)
