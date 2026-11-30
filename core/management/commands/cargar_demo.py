from calendar import monthrange
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.templatetags.static import static
from django.utils import timezone

from core.models import (
    Categoria,
    Coleccion,
    DetallePedido,
    Gasto,
    Material,
    MetaVentas,
    Pedido,
    Producto,
    Talla,
    VarianteProducto,
)
from usuarios.models import Usuario

PREFIJO_DEMO = "[DEMO]"
PRODUCTOS = (
    ("Anillo Aurora", "Anillos", "img/coleccion-almadorada.webp", "480000.00"),
    ("Anillo Alba", "Anillos", "img/coleccion-almadorada.webp", "525000.00"),
    ("Anillo Brisa", "Anillos", "img/coleccion-lunademiel.webp", "610000.00"),
    ("Dije Sol", "Dijes", "img/coleccion-quincesoles.webp", "350000.00"),
    ("Dije Luna", "Dijes", "img/coleccion-lunademiel.webp", "390000.00"),
    ("Aretes Destello", "Aretes", "img/coleccion-almadorada.webp", "420000.00"),
    ("Aretes Alba", "Aretes", "img/coleccion-quincesoles.webp", "315000.00"),
    ("Pulsera Horizonte", "Pulseras", "img/coleccion-lunademiel.webp", "570000.00"),
    ("Pulsera Serena", "Pulseras", "img/coleccion-almadorada.webp", "465000.00"),
    ("Anillo Esencia", "Anillos", "img/coleccion-quincesoles.webp", "720000.00"),
)
ESTADOS_DEMO = (
    Pedido.Estado.PAGADO,
    Pedido.Estado.EN_ENVIO,
    Pedido.Estado.ENTREGADO,
    Pedido.Estado.PENDIENTE,
    Pedido.Estado.CANCELADO,
    Pedido.Estado.PAGADO,
    Pedido.Estado.EN_ENVIO,
    Pedido.Estado.ENTREGADO,
    Pedido.Estado.PENDIENTE,
    Pedido.Estado.PAGADO,
)


def _url_imagen(ruta):
    return f"http://localhost:8000{static(ruta)}"


class Command(BaseCommand):
    help = "Carga registros de demostración para el dashboard (solo con DEBUG=True)."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("cargar_demo solo se permite cuando DEBUG=True.")

        clientes = list(
            Usuario.objects.filter(
                rol="CLIENTE",
                is_active=True,
                is_staff=False,
                is_superuser=False,
            )
            .exclude(groups__name="Administrador")
            .distinct()
            .order_by("pk")
        )
        if not clientes:
            raise CommandError(
                "No hay clientes activos. Crea un cliente real antes de cargar la demo; "
                "el comando no crea ni modifica clientes."
            )

        coleccion, _ = Coleccion.objects.get_or_create(
            nombre=f"{PREFIJO_DEMO} Colección de muestra",
            defaults={
                "descripcion": "Contenido de demostración, no usar en ventas reales.",
                "temporada": "Demo",
                "imagen_url": _url_imagen("img/coleccion-almadorada.webp"),
                "activa": True,
            },
        )
        categorias = {}
        for nombre in ("Anillos", "Dijes", "Aretes", "Pulseras"):
            categorias[nombre], _ = Categoria.objects.get_or_create(
                nombre=nombre,
                defaults={
                    "descripcion": "Categoría de joyería.",
                    "activa": True,
                },
            )

        material = Material.objects.filter(nombre="Oro amarillo 18K").first()
        if material is None:
            material, _ = Material.objects.get_or_create(
                nombre=f"{PREFIJO_DEMO} Oro amarillo 18K"
            )

        tallas = []
        for numero in (Decimal("7.0"), Decimal("8.0")):
            talla = Talla.objects.filter(talla_us=numero).first()
            if talla is None:
                talla, _ = Talla.objects.get_or_create(
                    talla_us=numero,
                    defaults={"talla_nacional": PREFIJO_DEMO},
                )
            tallas.append(talla)

        variantes = []
        for indice, (nombre, categoria, imagen, precio) in enumerate(
            PRODUCTOS, start=1
        ):
            producto, _ = Producto.objects.get_or_create(
                nombre=f"{PREFIJO_DEMO} {nombre}",
                defaults={
                    "coleccion": coleccion,
                    "categoria": categorias[categoria],
                    "detalle": "Producto de demostración",
                    "descripcion": (
                        "Registro de muestra para probar el dashboard en desarrollo."
                    ),
                    "precio": Decimal(precio),
                    "imagen_url": _url_imagen(imagen),
                    "destacado": indice <= 4,
                    "activo": True,
                    "es_borrador": False,
                    "personalizable": False,
                },
            )
            producto.tallas.add(*tallas)
            producto.materiales.add(material)
            for talla_indice, talla in enumerate(tallas):
                sku = f"DEMO-{indice:02d}-{str(talla.talla_us).replace('.', '')}"
                variante, creada = VarianteProducto.objects.get_or_create(
                    sku=sku,
                    defaults={
                        "producto": producto,
                        "talla": talla,
                        "material": material,
                        "stock": 4 if talla_indice else 18 + indice,
                        "activa": True,
                    },
                )
                if not creada and variante.producto_id != producto.pk:
                    raise CommandError(
                        f"El SKU reservado {sku} ya pertenece a otro producto."
                    )
                variantes.append(variante)

        hoy = timezone.localdate()
        ahora = timezone.now()
        for indice, estado in enumerate(ESTADOS_DEMO, start=1):
            direccion = f"{PREFIJO_DEMO} Pedido de muestra {indice:02d}"
            pedido = Pedido.objects.filter(
                es_demo=True,
                direccion_envio=direccion,
            ).first()
            if pedido is None:
                cliente = clientes[(indice - 1) % len(clientes)]
                variante = variantes[(indice - 1) % len(variantes)]
                pedido = Pedido.objects.create(
                    cliente=cliente,
                    metodo_pago="Demo · Transferencia",
                    direccion_envio=direccion,
                    es_demo=True,
                )
                DetallePedido.objects.create(
                    pedido=pedido,
                    variante=variante,
                    cantidad=1 + (indice % 3),
                    precio_unitario=variante.precio_final,
                )
                if estado != Pedido.Estado.PENDIENTE:
                    pedido.estado = estado
                    pedido.save()
                fecha = ahora - timedelta(days=(indice - 1) * 3)
                Pedido.objects.filter(pk=pedido.pk).update(fecha_creacion=fecha)

        for concepto, monto, categoria in (
            ("Compra de empaques", "180000.00", Gasto.Categoria.COMPRA_MATERIAL),
            ("Envíos de prueba", "95000.00", Gasto.Categoria.ENVIO),
            ("Difusión de lanzamiento", "120000.00", Gasto.Categoria.MARKETING),
        ):
            Gasto.objects.get_or_create(
                concepto=f"{PREFIJO_DEMO} {concepto}",
                defaults={
                    "monto": Decimal(monto),
                    "fecha": hoy - timedelta(days=2),
                    "categoria": categoria,
                    "es_demo": True,
                },
            )

        inicio_mes = hoy.replace(day=1)
        fin_mes = hoy.replace(day=monthrange(hoy.year, hoy.month)[1])
        metas = (
            (MetaVentas.Tipo.DIARIA, Decimal("1500000.00"), hoy, hoy),
            (
                MetaVentas.Tipo.MENSUAL,
                Decimal("30000000.00"),
                inicio_mes,
                fin_mes,
            ),
        )
        for tipo, monto, desde, hasta in metas:
            MetaVentas.objects.get_or_create(
                tipo=tipo,
                fecha_inicio=desde,
                fecha_fin=hasta,
                es_demo=True,
                defaults={"monto": monto},
            )

        self.stdout.write(
            self.style.SUCCESS(
                "Datos demo listos: 10 productos, variantes, pedidos, gastos y metas. "
                "Los clientes existentes no se modificaron. Usa borrar_demo para retirarlos."
            )
        )
