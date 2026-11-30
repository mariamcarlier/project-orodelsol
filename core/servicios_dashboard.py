from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from usuarios.models import Usuario

from .models import (
    Categoria,
    Coleccion,
    DetallePedido,
    Gasto,
    MetaVentas,
    Pedido,
    Producto,
    VarianteProducto,
)

ESTADOS_VENTA = (
    Pedido.Estado.PAGADO,
    Pedido.Estado.EN_ENVIO,
    Pedido.Estado.ENTREGADO,
)
MESES_CORTOS = (
    "ene", "feb", "mar", "abr", "may", "jun",
    "jul", "ago", "sep", "oct", "nov", "dic",
)
UMBRAL_STOCK_BAJO = getattr(settings, "STOCK_MINIMO", 5)


def _rango_mes(fecha):
    inicio = fecha.replace(day=1)
    fin = fecha.replace(day=monthrange(fecha.year, fecha.month)[1])
    return inicio, fin


def _mes_anterior(inicio_mes):
    fin = inicio_mes - timedelta(days=1)
    return fin.replace(day=1), fin


def _variacion(actual, anterior):
    if not anterior:
        return None
    variacion = (Decimal(actual) - Decimal(anterior)) * Decimal("100")
    return (variacion / Decimal(anterior)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )


def _total_ventas(desde, hasta):
    total = Pedido.objects.filter(
        estado__in=ESTADOS_VENTA,
        fecha_creacion__date__range=(desde, hasta),
    ).aggregate(total=Sum("total"))["total"]
    return total or Decimal("0.00")


def _conteo_clientes(desde, hasta):
    return (
        Usuario.objects.filter(
            rol="CLIENTE",
            is_active=True,
            is_staff=False,
            is_superuser=False,
            date_joined__date__range=(desde, hasta),
        )
        .exclude(groups__name="Administrador")
        .distinct()
        .count()
    )


def _conteo_pedidos(desde, hasta):
    return Pedido.objects.filter(
        fecha_creacion__date__range=(desde, hasta),
    ).count()


def _datos_grafica_ventas(fecha_hoy):
    desde = fecha_hoy - timedelta(days=29)
    filas = (
        Pedido.objects.filter(
            estado__in=ESTADOS_VENTA,
            fecha_creacion__date__range=(desde, fecha_hoy),
        )
        .annotate(dia=TruncDate("fecha_creacion", tzinfo=timezone.get_current_timezone()))
        .values("dia")
        .annotate(total=Sum("total"))
    )
    por_dia = {fila["dia"]: fila["total"] for fila in filas}
    dias = [desde + timedelta(days=offset) for offset in range(30)]
    return {
        "labels": [f"{dia.day} {MESES_CORTOS[dia.month - 1]}" for dia in dias],
        "values": [float(por_dia.get(dia, Decimal("0.00"))) for dia in dias],
    }


def _productos_mas_vendidos(desde, hasta):
    filas = list(
        DetallePedido.objects.filter(
            pedido__estado__in=ESTADOS_VENTA,
            pedido__fecha_creacion__date__range=(desde, hasta),
        )
        .values("variante__producto_id")
        .annotate(unidades_vendidas=Sum("cantidad"))
        .order_by("-unidades_vendidas", "variante__producto_id")[:4]
    )
    productos = Producto.objects.filter(
        pk__in=[fila["variante__producto_id"] for fila in filas]
    ).con_fotografia_principal()
    por_id = {producto.pk: producto for producto in productos}
    return [
        {
            "nombre": por_id[fila["variante__producto_id"]].nombre,
            "imagen_url": por_id[fila["variante__producto_id"]].imagen_catalogo,
            "unidades_vendidas": fila["unidades_vendidas"],
        }
        for fila in filas
    ]


def _ultimos_pedidos():
    pedidos = (
        Pedido.objects.select_related("cliente")
        .order_by("-fecha_creacion")[:5]
    )
    resultado = []
    for pedido in pedidos:
        nombre_cliente = " ".join(
            parte
            for parte in (pedido.cliente.first_name, pedido.cliente.last_name)
            if parte
        ).strip()
        resultado.append(
            {
                "codigo": f"#{pedido.pk}",
                "cliente": nombre_cliente or pedido.cliente.username,
                "total": pedido.total,
                "estado": pedido.get_estado_display(),
            }
        )
    return resultado


def _inventario_por_categoria():
    categorias = Categoria.objects.filter(activa=True).annotate(
        unidades=Coalesce(
            Sum(
                "productos__variantes__stock",
                filter=Q(productos__variantes__activa=True),
            ),
            Value(0),
        ),
        variantes=Count(
            "productos__variantes",
            filter=Q(productos__variantes__activa=True),
            distinct=True,
        ),
        variantes_bajo_stock=Count(
            "productos__variantes",
            filter=Q(
                productos__variantes__activa=True,
                productos__variantes__stock__lte=UMBRAL_STOCK_BAJO,
            ),
            distinct=True,
        ),
    )
    resultado = [
        {
            "nombre": categoria.nombre,
            "unidades": categoria.unidades,
            "stock_bajo": categoria.variantes_bajo_stock > 0,
        }
        for categoria in categorias
    ]

    sin_categoria = VarianteProducto.objects.filter(
        activa=True,
        producto__categoria__isnull=True,
    ).aggregate(
        unidades=Sum("stock"),
        variantes=Count("pk"),
        variantes_bajo_stock=Count("pk", filter=Q(stock__lte=UMBRAL_STOCK_BAJO)),
    )
    if sin_categoria["variantes"]:
        unidades = sin_categoria["unidades"] or 0
        resultado.append(
            {
                "nombre": "Sin categoría",
                "unidades": unidades,
                "stock_bajo": sin_categoria["variantes_bajo_stock"] > 0,
            }
        )
    return resultado


def _meta_vigente(tipo, hoy):
    return (
        MetaVentas.objects.filter(
            tipo=tipo,
            fecha_inicio__lte=hoy,
            fecha_fin__gte=hoy,
        )
        .order_by("-fecha_inicio", "-pk")
        .first()
    )


def _avance_meta(ventas, meta):
    if meta is None or not meta.monto:
        return None
    return (
        (ventas * Decimal("100") / meta.monto)
        .quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    )


def obtener_estadisticas_dashboard():
    hoy = timezone.localdate()
    inicio_mes, fin_mes = _rango_mes(hoy)
    inicio_mes_anterior, fin_mes_anterior = _mes_anterior(inicio_mes)
    inicio_ultimos_30_dias = hoy - timedelta(days=29)

    ventas_mes = _total_ventas(inicio_mes, fin_mes)
    ventas_mes_anterior = _total_ventas(inicio_mes_anterior, fin_mes_anterior)
    ventas_hoy = _total_ventas(hoy, hoy)
    clientes_activos = (
        Usuario.objects.filter(
            rol="CLIENTE",
            is_active=True,
            is_staff=False,
            is_superuser=False,
        )
        .exclude(groups__name="Administrador")
        .distinct()
        .count()
    )
    clientes_mes = _conteo_clientes(inicio_mes, fin_mes)
    clientes_mes_anterior = _conteo_clientes(
        inicio_mes_anterior, fin_mes_anterior
    )
    pedidos_mes = _conteo_pedidos(inicio_mes, fin_mes)
    pedidos_mes_anterior = _conteo_pedidos(
        inicio_mes_anterior, fin_mes_anterior
    )
    inventario = VarianteProducto.objects.filter(activa=True).aggregate(
        unidades=Sum("stock"),
        variantes_bajo_stock=Count(
            "pk", filter=Q(stock__lte=UMBRAL_STOCK_BAJO)
        ),
    )
    gastos = Gasto.objects.filter(fecha__range=(inicio_mes, fin_mes)).aggregate(
        total=Sum("monto")
    )["total"] or Decimal("0.00")
    meta_diaria = _meta_vigente(MetaVentas.Tipo.DIARIA, hoy)
    meta_mensual = _meta_vigente(MetaVentas.Tipo.MENSUAL, hoy)

    ventas_chart = _datos_grafica_ventas(hoy)

    return {
        "clientes": clientes_activos,
        "clientes_variacion": _variacion(clientes_mes, clientes_mes_anterior),
        "productos_publicados": Producto.objects.publicos().count(),
        "colecciones_activas": Coleccion.objects.filter(activa=True).count(),
        "stock_bajo": inventario["variantes_bajo_stock"] or 0,
        "unidades_stock": inventario["unidades"] or 0,
        "umbral_stock_bajo": UMBRAL_STOCK_BAJO,
        "ventas_mes": ventas_mes,
        "ventas_variacion": _variacion(ventas_mes, ventas_mes_anterior),
        "pedidos": pedidos_mes,
        "pedidos_variacion": _variacion(
            pedidos_mes, pedidos_mes_anterior
        ),
        "entregas_pendientes": Pedido.objects.filter(
            estado__in=(Pedido.Estado.PAGADO, Pedido.Estado.EN_ENVIO)
        ).count(),
        "ventas_hoy": ventas_hoy,
        "ingresos": ventas_mes,
        "gastos": gastos,
        "balance": ventas_mes - gastos,
        "meta_diaria": meta_diaria.monto if meta_diaria else None,
        "meta_mensual": meta_mensual.monto if meta_mensual else None,
        "avance_meta_diaria": _avance_meta(ventas_hoy, meta_diaria),
        "avance_meta_mensual": _avance_meta(ventas_mes, meta_mensual),
        "ventas_chart": ventas_chart,
        "hay_ventas": any(ventas_chart["values"]),
        "hay_datos_demo": (
            Pedido.objects.filter(es_demo=True).exists()
            or Gasto.objects.filter(es_demo=True).exists()
            or MetaVentas.objects.filter(es_demo=True).exists()
            or Producto.objects.filter(nombre__startswith="[DEMO] ").exists()
        ),
        "productos_mas_vendidos": _productos_mas_vendidos(
            inicio_ultimos_30_dias, hoy
        ),
        "ultimos_pedidos": _ultimos_pedidos(),
        "inventario_por_categoria": _inventario_por_categoria(),
    }
