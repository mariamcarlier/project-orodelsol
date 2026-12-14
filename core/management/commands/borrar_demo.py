from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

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
)

PREFIJO_DEMO = "[DEMO]"
CATEGORIAS_DEMO = ("Anillos", "Dijes", "Aretes", "Pulseras")


class Command(BaseCommand):
    help = "Elimina registros identificados como demo (solo con DEBUG=True)."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("borrar_demo solo se permite cuando DEBUG=True.")

        pedidos_eliminados = 0
        for pedido in Pedido.objects.filter(es_demo=True).order_by("pk"):
            pedido.delete()
            pedidos_eliminados += 1

        gastos_eliminados, _ = Gasto.objects.filter(es_demo=True).delete()
        metas_eliminadas, _ = MetaVentas.objects.filter(es_demo=True).delete()

        productos_eliminados = 0
        productos_con_uso_real = 0
        productos = Producto.objects.filter(nombre__startswith=f"{PREFIJO_DEMO} ")
        for producto in productos:
            if DetallePedido.objects.filter(
                variante__producto=producto,
            ).exists():
                productos_con_uso_real += 1
                continue
            producto.delete()
            productos_eliminados += 1

        categorias_eliminadas = 0
        categorias_protegidas = 0
        for categoria in Categoria.objects.filter(nombre__in=CATEGORIAS_DEMO):
            if categoria.productos.exists():
                categorias_protegidas += 1
                continue
            categoria.delete()
            categorias_eliminadas += 1

        colecciones_eliminadas = 0
        colecciones_protegidas = 0
        for coleccion in Coleccion.objects.filter(
            nombre__startswith=f"{PREFIJO_DEMO} "
        ):
            if coleccion.productos.exists():
                colecciones_protegidas += 1
                continue
            coleccion.delete()
            colecciones_eliminadas += 1

        materiales_eliminados = 0
        for material in Material.objects.filter(
            nombre__startswith=f"{PREFIJO_DEMO} "
        ):
            if material.productos.exists() or material.variantes.exists():
                continue
            material.delete()
            materiales_eliminados += 1

        tallas_eliminadas = 0
        for talla in Talla.objects.filter(talla_nacional=PREFIJO_DEMO):
            if talla.productos.exists() or talla.variantes.exists():
                continue
            talla.delete()
            tallas_eliminadas += 1

        resumen = (
            f"Demo eliminada: {pedidos_eliminados} pedidos, "
            f"{productos_eliminados} productos, {categorias_eliminadas} categorías, "
            f"{colecciones_eliminadas} colecciones, {gastos_eliminados} gastos y "
            f"{metas_eliminadas} metas."
        )
        self.stdout.write(self.style.SUCCESS(resumen))
        if productos_con_uso_real or categorias_protegidas or colecciones_protegidas:
            self.stdout.write(
                self.style.WARNING(
                    "Se conservaron registros demo vinculados a otros datos: "
                    f"{productos_con_uso_real} productos, "
                    f"{categorias_protegidas} categorías y "
                    f"{colecciones_protegidas} colecciones."
                )
            )
