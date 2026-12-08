"""Session-based shopping cart: {product_id: quantity}. Prices always come from the database."""
from decimal import Decimal

from django.conf import settings

from catalog.models import FlashSale, Product

SESSION_KEY = "cart"
MAX_QTY = 99


class CartLine:
    def __init__(self, product, quantity):
        self.product = product
        self.quantity = quantity

    @property
    def flash_sale(self):
        """The flash sale price applies when the whole quantity fits in the units left at that price."""
        sale = self.product.flash_sale
        return sale if sale and self.quantity <= sale.remaining else None

    @property
    def flash_units_left(self):
        """Set when a flash sale is running but this line wants more units than are left at its price."""
        sale = self.product.flash_sale
        return sale.remaining if sale and self.quantity > sale.remaining else None

    @property
    def unit_price(self):
        return self.flash_sale.sale_price if self.flash_sale else self.product.price

    @property
    def total(self):
        return self.unit_price * self.quantity


class Cart:
    def __init__(self, request):
        self.session = request.session
        raw = self.session.get(SESSION_KEY, {})
        self.data = {str(k): int(v) for k, v in raw.items() if str(k).isdigit() and int(v) > 0}
        # Human-readable notes about lines that lines() had to drop or reduce.
        self.adjustments = []

    def _save(self):
        self.session[SESSION_KEY] = self.data
        self.session.modified = True

    def add(self, product, quantity=1):
        current = self.data.get(str(product.pk), 0)
        self.set(product, current + quantity)

    def set(self, product, quantity):
        quantity = max(0, min(int(quantity), MAX_QTY, product.stock))
        if quantity:
            self.data[str(product.pk)] = quantity
        else:
            self.data.pop(str(product.pk), None)
        self._save()

    def remove(self, product_id):
        self.data.pop(str(product_id), None)
        self._save()

    def clear(self):
        self.data = {}
        self._save()

    def lines(self):
        """Current lines; drops products that are no longer sold and caps quantities to stock."""
        products = Product.objects.visible().select_related("store").filter(pk__in=self.data.keys())
        by_id = {str(p.pk): p for p in products}
        lines, changed = [], False
        for pid, qty in list(self.data.items()):
            product = by_id.get(pid)
            if not product or product.stock == 0:
                self.data.pop(pid)
                changed = True
                self.adjustments.append(
                    f"{product.name} sold out and was removed." if product else "An unavailable item was removed."
                )
                continue
            if qty > product.stock:
                qty = self.data[pid] = product.stock
                changed = True
                self.adjustments.append(f"Only {product.stock} of {product.name} left, so we reduced the quantity.")
            lines.append(CartLine(product, qty))
        if changed:
            self._save()
        FlashSale.attach(line.product for line in lines)
        return lines

    def count(self):
        return sum(self.data.values())

    @staticmethod
    def subtotal_of(lines):
        return sum((line.total for line in lines), Decimal("0.00"))

    @staticmethod
    def shipping_for(subtotal):
        if subtotal <= 0:
            return Decimal("0.00")
        if subtotal >= Decimal(settings.FREE_SHIPPING_OVER):
            return Decimal("0.00")
        return Decimal(settings.SHIPPING_FLAT_FEE)

    def __len__(self):
        return len(self.data)
