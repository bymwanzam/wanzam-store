"""Starter Help Center topics, written to match how the shop works. The owner edits them in the admin."""
from django.db import migrations

TOPICS = [
    ("Place an order", "place-an-order", """1. Find what you want: search at the top of the page, or browse the categories.
2. If the product comes in sizes or colours, choose one, then tap Add to cart.
3. Open your cart and tap Checkout. You'll be asked to sign in, or to create an account if you don't have one.
4. Enter your name, phone number and delivery address, and choose how you'd like to pay.
5. Place your order. You'll see your order number straight away, and we'll send you a confirmation.

Every order you've placed is listed under My orders."""),
    ("Pay for your order", "pay-for-your-order", """You can pay in two ways, chosen at checkout:

Mobile Money or card: MTN MoMo, Telecel Cash, AT Money, Visa or Mastercard, through our secure payment partner.

Cash on delivery: pay when your order arrives.

If an online payment didn't go through, open the order under My orders and tap Pay now to try again. If money has left your account but the order still shows Unpaid, please contact us with your order number before paying again, so you're not charged twice."""),
    ("Delivery & tracking", "delivery-and-tracking", """Delivery fees depend on your region. You'll see the fee and the expected delivery time at checkout, before you pay. Orders above a set amount are delivered free; the amount is shown at the top of every page.

To follow your order, open My orders and choose the order. Each item shows where it is: Pending, Processing, Shipped or Delivered. When a seller sends your item, a tracking number appears on the order. Tap it to see where your parcel is.

If you bought from more than one seller, your order may arrive in separate packages."""),
    ("Cancel an order", "cancel-an-order", """You can cancel an order yourself while it is still Pending (before the seller starts preparing it), as long as you haven't paid for it online:

1. Open My orders and choose the order.
2. Tap Cancel order.

If there's no Cancel button, the seller has already started on your order or it has been paid online. Contact us with your order number and we'll help."""),
    ("Returns & refunds", "returns-and-refunds", """If an item arrives damaged, faulty or different from what you ordered, contact us as soon as you can. Tell us your order number and send a photo of the item.

We'll look into it with the seller and let you know what happens next."""),
]


def add_topics(apps, schema_editor):
    HelpTopic = apps.get_model("core", "HelpTopic")
    for i, (title, slug, body) in enumerate(TOPICS):
        HelpTopic.objects.get_or_create(slug=slug, defaults={"title": title, "body": body, "sort_order": (i + 1) * 10})


class Migration(migrations.Migration):
    dependencies = [("core", "0003_help_topics")]
    operations = [migrations.RunPython(add_topics, migrations.RunPython.noop)]
