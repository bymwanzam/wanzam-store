from decimal import Decimal, InvalidOperation

from django import template
from django.conf import settings

register = template.Library()


@register.filter
def money(value):
    """12345.5 -> 'GH₵ 12,345.50'"""
    try:
        amount = Decimal(value or 0)
    except (InvalidOperation, TypeError, ValueError):
        return value
    return f"{settings.CURRENCY_SYMBOL} {amount:,.2f}"


@register.filter
def kg(value):
    """A weight without trailing zeros: 0.80 -> 0.8, 10.00 -> 10."""
    try:
        return format(Decimal(value).normalize(), "f")
    except (TypeError, ValueError, ArithmeticError):
        return value


@register.filter
def stars(value):
    """Average rating -> list of 'full' / 'half' / 'empty' for five star icons."""
    try:
        v = float(value or 0)
    except (TypeError, ValueError):
        v = 0
    out = []
    for i in range(1, 6):
        out.append("full" if v >= i - 0.25 else "half" if v >= i - 0.75 else "empty")
    return out


@register.simple_tag(takes_context=True)
def query(context, **kwargs):
    """Current query string with some parameters replaced, e.g. {% query page=2 %}."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return params.urlencode()
