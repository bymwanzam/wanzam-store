"""Session-based shopping cart. Prices always come from the database.

The session holds {key: quantity}, where the key is "<product id>" for a product without options
and "<product id>:<option id>" for one option of a product (e.g. size M of a T-shirt).
"""
import re
from decimal import Decimal

from catalog.models import FlashSale, Product, ProductVariant

SESSION_KEY = "cart"
COUPON_KEY = "cart_coupon"
MAX_QTY = 99
KEY_RE = re.compile(r"^(\d+)(?::(\d+))?$")


def line_key(product_id, variant_id=None):
    return f"{product_id}:{variant_id}" if variant_id else str(product_id)


def parse_key(key):
    """'12' -> (12, None); '12:5' -> (12, 5); anything else -> None."""
    m = KEY_RE.match(str(key))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)) if m.group(2) else None


def assign_flash(lines):
    """Give each line the flash price if its whole quantity fits in the units still left.

    Lines are taken in cart order and several options of one product share that product's
    units, exactly as place_order does, so the cart shows what will be charged.
    """
    left = {}
    for line in lines:
        sale = line.product.flash_sale
        line.flash_sale, line.flash_units_left = None, None
        if not sale:
            continue
        remaining = left.setdefault(sale.pk, sale.remaining)
        if line.quantity <= remaining:
            line.flash_sale = sale
            left[sale.pk] = remaining - line.quantity
        else:
            line.flash_units_left = remaining


class CartLine:
    def __init__(self, product, quantity, variant=None):
        self.product = product
        self.quantity = quantity
        self.variant = variant
        self.key = line_key(product.pk, variant.pk if variant else None)
        # Set by assign_flash(): the sale whose price applies, or how many units are left at it.
        self.flash_sale = None
        self.flash_units_left = None

    @property
    def name(self):
        return f"{self.product.name} - {self.variant.name}" if self.variant else self.product.name

    @property
    def stock(self):
        return self.variant.stock if self.variant else self.product.stock

    @property
    def unit_price(self):
        if self.flash_sale:
            return self.flash_sale.sale_price
        return self.variant.unit_price if self.variant else self.product.price

    @property
    def total(self):
        return self.unit_price * self.quantity

    @property
    def weight_kg(self):
        return self.product.weight_kg * self.quantity


class Cart:
    def __init__(self, request):
        self.session = request.session
        raw = self.session.get(SESSION_KEY, {})
        self.data = {}
        for k, v in raw.items():
            try:
                qty = int(v)
            except (TypeError, ValueError):
                continue
            if parse_key(k) and qty > 0:
                self.data[str(k)] = qty
        # Human-readable notes about lines that lines() had to drop or reduce.
        self.adjustments = []

    def _save(self):
        self.session[SESSION_KEY] = self.data
        self.session.modified = True

    def add(self, product, quantity=1, variant=None):
        current = self.data.get(line_key(product.pk, variant.pk if variant else None), 0)
        self.set(product, current + quantity, variant)

    def set(self, product, quantity, variant=None):
        stock = variant.stock if variant else product.stock
        key = line_key(product.pk, variant.pk if variant else None)
        quantity = max(0, min(int(quantity), MAX_QTY, stock))
        if quantity:
            self.data[key] = quantity
        else:
            self.data.pop(key, None)
        self._save()

    def quantity_of(self, product, variant=None):
        return self.data.get(line_key(product.pk, variant.pk if variant else None), 0)

    def remove(self, key):
        self.data.pop(str(key), None)
        self._save()

    def clear(self):
        self.data = {}
        self._save()
        self.coupon_code = ""

    # The coupon code typed on the cart page; checked again at every step.
    @property
    def coupon_code(self):
        return self.session.get(COUPON_KEY, "")

    @coupon_code.setter
    def coupon_code(self, code):
        if code:
            self.session[COUPON_KEY] = code
        else:
            self.session.pop(COUPON_KEY, None)
        self.session.modified = True

    def lines(self):
        """Current lines; drops what is no longer sold and caps quantities to stock."""
        keys = {k: parse_key(k) for k in self.data}
        products = {
            p.pk: p for p in Product.objects.visible().select_related("store").prefetch_related("variants")
            .filter(pk__in={pid for pid, _ in keys.values()})
        }
        variants = {
            v.pk: v for v in ProductVariant.objects.filter(pk__in={vid for _, vid in keys.values() if vid})
        }
        lines, changed = [], False
        for key, qty in list(self.data.items()):
            pid, vid = keys[key]
            product = products.get(pid)
            variant = variants.get(vid) if vid else None
            if variant is not None:
                variant.product = product  # share the object, so prices and names line up
            name = f"{product.name} - {variant.name}" if product and variant else product.name if product else ""
            gone = (
                product is None
                or (vid and (variant is None or variant.product_id != pid or not variant.is_active))
                or (not vid and product.has_variants)  # options were added since: they must pick one
            )
            stock = variant.stock if variant else product.stock if product else 0
            if gone or stock == 0:
                self.data.pop(key)
                changed = True
                self.adjustments.append(
                    f"{name} sold out and was removed." if product and not gone else "An unavailable item was removed."
                )
                continue
            if qty > stock:
                qty = self.data[key] = stock
                changed = True
                self.adjustments.append(f"Only {stock} of {name} left, so we reduced the quantity.")
            lines.append(CartLine(product, qty, variant))
        if changed:
            self._save()
        FlashSale.attach(line.product for line in lines)
        assign_flash(lines)
        return lines

    def count(self):
        return sum(self.data.values())

    @staticmethod
    def subtotal_of(lines):
        return sum((line.total for line in lines), Decimal("0.00"))

    @staticmethod
    def weight_of(lines):
        return sum((line.weight_kg for line in lines), Decimal("0"))

    def quantity_of_product(self, product):
        """Units of `product` in the cart, all its options together."""
        return sum(qty for key, qty in self.data.items() if parse_key(key)[0] == product.pk)

    def __len__(self):
        return len(self.data)
