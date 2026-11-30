from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template

register = template.Library()


@register.filter
def cop(valor):
    if valor is None:
        return "Sin definir"
    try:
        numero = Decimal(valor).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, TypeError, ValueError):
        return "—"
    entero = f"{numero:,.0f}".replace(",", ".")
    return f"$ {entero} COP"


@register.filter
def cop_valor(valor):
    if valor is None:
        return "—"
    try:
        numero = Decimal(valor).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, TypeError, ValueError):
        return "—"
    entero = f"{numero:,.0f}".replace(",", ".")
    return f"$ {entero}"


@register.filter
def porcentaje(valor):
    if valor is None:
        return "Sin periodo previo"
    try:
        numero = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError):
        return "—"
    signo = "+" if numero > 0 else ""
    return f"{signo}{numero:.1f}%"
