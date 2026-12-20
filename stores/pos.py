"""Point of sale: vendors ringing up walk-in customers at their own premises.

Stock is shared with the online shop, so a sale here takes units off the same products
(locked the same way checkout locks them). The vendor keeps the money: no commission, no payout.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from catalog.models import Product, ProductVariant

from .models import PosSale, PosSaleItem

MAX_LINES = 100
MAX_QTY = 9999


class SaleError(Exception):
    pass


def _money(value, field):
    try:
        amount = Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise SaleError(f"Enter a valid amount for {field}.")
    if amount < 0:
        raise SaleError(f"{field.capitalize()} can't be negative.")
    return amount


def parse_lines(raw):
    """[{"product": 3, "variant": 7|None, "qty": 2}, ...] -> {(product_id, variant_id): qty}, merging repeats."""
    if not isinstance(raw, list) or not raw:
        raise SaleError("Add at least one item to the sale.")
    if len(raw) > MAX_LINES:
        raise SaleError(f"A sale can have at most {MAX_LINES} lines.")
    merged = {}
    for line in raw:
        try:
            product_id = int(line["product"])
            variant_id = int(line["variant"]) if line.get("variant") else None
            qty = int(line["qty"])
        except (KeyError, TypeError, ValueError):
            raise SaleError("The sale couldn't be read. Please try again.")
        if qty < 1 or qty > MAX_QTY:
            raise SaleError("Each quantity must be at least 1.")
        key = (product_id, variant_id)
        merged[key] = merged.get(key, 0) + qty
    return merged


def record_sale(store, raw_lines, *, payment_method, discount=0, tendered=None, reference="", note="", by=None):
    lines = parse_lines(raw_lines)
    if payment_method not in PosSale.PaymentMethod.values:
        raise SaleError("Choose how the customer paid.")
    discount = _money(discount, "discount")
    tendered = _money(tendered, "cash received") if tendered not in (None, "") else None

    with transaction.atomic():
        product_ids = {p for p, _ in lines}
        products = {p.pk: p for p in Product.objects.select_for_update().filter(store=store, pk__in=product_ids)}
        variants = {
            v.pk: v for v in ProductVariant.objects.select_for_update()
            .filter(product__store=store, pk__in={v for _, v in lines if v})
        }
        problems, rows = [], []
        for (product_id, variant_id), qty in lines.items():
            product = products.get(product_id)
            variant = variants.get(variant_id) if variant_id else None
            if product is None or (variant_id and (variant is None or variant.product_id != product_id)):
                raise SaleError("One of the items is no longer in your store. Refresh the page and try again.")
            if not (product.is_active and product.sold_in_store):
                raise SaleError(f"{product.name} is not set to be sold in your shop. Change it in Products › Edit.")
            if variant_id is None and product.has_variants:
                raise SaleError(f"Choose an option for {product.name}.")
            if variant is not None and not variant.is_active:
                raise SaleError(f"{product.name} ({variant.name}) is switched off. Turn it on in the product to sell it.")
            name = f"{product.name} ({variant.name})" if variant else product.name
            stock = variant.stock if variant else product.stock
            if stock < qty:
                problems.append(f"Only {stock} of {name} in stock." if stock else f"{name} is out of stock.")
                continue
            price = variant.unit_price if variant else product.price
            rows.append((product, variant, name, price, qty))
        if problems:
            raise SaleError(" ".join(problems))

        subtotal = sum((price * qty for *_, price, qty in rows), Decimal("0.00"))
        if discount > subtotal:
            raise SaleError("The discount can't be more than the sale.")
        total = subtotal - discount
        if payment_method == PosSale.PaymentMethod.CASH and tendered is not None and tendered < total:
            raise SaleError("The cash received is less than the total.")
        if payment_method != PosSale.PaymentMethod.CASH:
            tendered = None

        sale = PosSale.objects.create(
            store=store, payment_method=payment_method, subtotal=subtotal, discount=discount, total=total,
            amount_tendered=tendered, reference=reference.strip()[:80], note=note.strip()[:200], sold_by=by,
        )
        for product, variant, name, price, qty in rows:
            PosSaleItem.objects.create(sale=sale, product=product, variant=variant, name=name[:220],
                                       unit_price=price, quantity=qty, line_total=price * qty)
            Product.objects.filter(pk=product.pk).update(stock=F("stock") - qty)
            if variant:
                ProductVariant.objects.filter(pk=variant.pk).update(stock=F("stock") - qty)
    return sale


def void_sale(sale, *, by=None, reason=""):
    """Cancel a sale (wrong item, customer returned it) and put its units back in stock."""
    with transaction.atomic():
        sale = PosSale.objects.select_for_update().get(pk=sale.pk)
        if sale.is_voided:
            raise SaleError("This sale was already voided.")
        for item in sale.items.all():
            if item.product_id:
                Product.objects.filter(pk=item.product_id).update(stock=F("stock") + item.quantity)
            if item.variant_id:
                ProductVariant.objects.filter(pk=item.variant_id).update(stock=F("stock") + item.quantity)
        sale.voided_at, sale.voided_by, sale.void_reason = timezone.now(), by, reason.strip()[:200]
        sale.save(update_fields=["voided_at", "voided_by", "void_reason"])
    return sale


def summary(sales):
    """Totals for a set of sales, leaving voided ones out: overall and per payment method."""
    live = sales.filter(voided_at__isnull=True)
    totals = live.aggregate(total=Sum("total"), n=Count("pk"), discount=Sum("discount"))
    by_method = {m: Decimal("0.00") for m in PosSale.PaymentMethod.values}
    for row in live.values("payment_method").annotate(t=Sum("total")):
        by_method[row["payment_method"]] = row["t"]
    units = PosSaleItem.objects.filter(sale__in=live).aggregate(u=Sum("quantity"))["u"] or 0
    return {
        "total": totals["total"] or Decimal("0.00"), "count": totals["n"], "discount": totals["discount"] or 0,
        "units": units, "voided": sales.filter(~Q(voided_at=None)).count(),
        "methods": [(label, by_method[value]) for value, label in PosSale.PaymentMethod.choices],
    }
