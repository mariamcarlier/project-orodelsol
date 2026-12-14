from datetime import date, datetime, time
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    Categoria,
    Coleccion,
    DetallePedido,
    Gasto,
    MetaVentas,
    Material,
    Pedido,
    Producto,
    Talla,
    VarianteProducto,
)
from .servicios_dashboard import obtener_estadisticas_dashboard
from .templatetags.dashboard_formatos import cop, cop_valor


User = get_user_model()
HOY = date(2026, 3, 15)


class FormatoMonedaTests(TestCase):
    def test_formatea_pesos_colombianos_sin_decimales(self):
        self.assertEqual(cop(Decimal("1234567.50")), "$ 1.234.568 COP")
        self.assertEqual(cop_valor(Decimal("4235000.00")), "$ 4.235.000")
        self.assertEqual(cop(None), "Sin definir")


def _fecha_hora(fecha):
    momento = datetime.combine(fecha, time(12))
    if timezone.is_aware(timezone.now()):
        return timezone.make_aware(momento, timezone.get_current_timezone())
    return momento


class DashboardEstadisticasTests(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user(
            username="cliente-stats",
            email="cliente-stats@example.com",
            password="ClaveSegura123!",
            rol="CLIENTE",
        )
        self.categoria = Categoria.objects.create(nombre="Categoría de estadísticas")
        self.coleccion = Coleccion.objects.create(nombre="Colección de estadísticas")
        self.producto = Producto.objects.create(
            categoria=self.categoria,
            coleccion=self.coleccion,
            nombre="Anillo de estadísticas",
            precio=Decimal("100.00"),
            imagen_url="https://example.com/anillo.jpg",
        )
        self.segundo_producto = Producto.objects.create(
            categoria=self.categoria,
            coleccion=self.coleccion,
            nombre="Dije de estadísticas",
            precio=Decimal("50.00"),
            imagen_url="https://example.com/dije.jpg",
        )
        self.talla = Talla.objects.create(talla_us=Decimal("7.0"))
        self.material = Material.objects.create(nombre="Oro de estadísticas")
        self.variante = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla,
            material=self.material,
            sku="STATS-ANILLO",
            stock=10,
        )
        otra_talla = Talla.objects.create(talla_us=Decimal("8.0"))
        self.segunda_variante = VarianteProducto.objects.create(
            producto=self.segundo_producto,
            talla=otra_talla,
            material=self.material,
            sku="STATS-DIJE",
            stock=10,
        )
        User.objects.filter(pk=self.cliente.pk).update(
            date_joined=_fecha_hora(HOY)
        )
        User.objects.create_user(
            username="cliente-stats-anterior",
            email="cliente-stats-anterior@example.com",
            password="ClaveSegura123!",
            rol="CLIENTE",
            date_joined=_fecha_hora(date(2026, 2, 15)),
        )

    def crear_pedido(self, fecha, estado, variante, cantidad, precio):
        pedido = Pedido.objects.create(
            cliente=self.cliente,
            metodo_pago="Transferencia",
            direccion_envio=f"Dirección {fecha} {estado} {variante.pk}",
        )
        DetallePedido.objects.create(
            pedido=pedido,
            variante=variante,
            cantidad=cantidad,
            precio_unitario=Decimal(precio),
        )
        if estado != Pedido.Estado.PENDIENTE:
            pedido.estado = estado
            pedido.save()
        Pedido.objects.filter(pk=pedido.pk).update(
            fecha_creacion=_fecha_hora(fecha)
        )
        return pedido

    @patch("core.servicios_dashboard.timezone.localdate", return_value=HOY)
    def test_estadisticas_agrupan_ventas_pedidos_gastos_metas_e_inventario(
        self, _localdate
    ):
        self.crear_pedido(
            date(2026, 2, 15),
            Pedido.Estado.PAGADO,
            self.variante,
            1,
            "100.00",
        )
        pagado = self.crear_pedido(
            HOY, Pedido.Estado.PAGADO, self.variante, 2, "100.00"
        )
        en_envio = self.crear_pedido(
            date(2026, 3, 10),
            Pedido.Estado.EN_ENVIO,
            self.variante,
            1,
            "100.00",
        )
        entregado = self.crear_pedido(
            date(2026, 3, 5),
            Pedido.Estado.ENTREGADO,
            self.segunda_variante,
            1,
            "50.00",
        )
        self.crear_pedido(
            date(2026, 3, 12),
            Pedido.Estado.CANCELADO,
            self.segunda_variante,
            10,
            "999.00",
        )
        Gasto.objects.create(
            concepto="Envío de muestra",
            monto=Decimal("75.00"),
            fecha=HOY,
            categoria=Gasto.Categoria.ENVIO,
        )
        MetaVentas.objects.create(
            tipo=MetaVentas.Tipo.DIARIA,
            monto=Decimal("400.00"),
            fecha_inicio=HOY,
            fecha_fin=HOY,
        )
        MetaVentas.objects.create(
            tipo=MetaVentas.Tipo.MENSUAL,
            monto=Decimal("1000.00"),
            fecha_inicio=date(2026, 3, 1),
            fecha_fin=date(2026, 3, 31),
        )

        estadisticas = obtener_estadisticas_dashboard()

        self.assertEqual(estadisticas["ventas_mes"], Decimal("350.00"))
        self.assertEqual(estadisticas["ventas_hoy"], Decimal("200.00"))
        self.assertEqual(estadisticas["ventas_variacion"], Decimal("250.0"))
        self.assertEqual(estadisticas["pedidos"], 4)
        self.assertEqual(estadisticas["pedidos_variacion"], Decimal("300.0"))
        self.assertEqual(estadisticas["clientes"], 2)
        self.assertEqual(estadisticas["clientes_variacion"], Decimal("0.0"))
        self.assertEqual(estadisticas["entregas_pendientes"], 3)
        self.assertEqual(estadisticas["ingresos"], Decimal("350.00"))
        self.assertEqual(estadisticas["gastos"], Decimal("75.00"))
        self.assertEqual(estadisticas["balance"], Decimal("275.00"))
        self.assertEqual(estadisticas["avance_meta_diaria"], Decimal("50.0"))
        self.assertEqual(estadisticas["avance_meta_mensual"], Decimal("35.0"))
        self.assertEqual(estadisticas["ventas_chart"]["values"][-1], 200.0)
        self.assertEqual(sum(estadisticas["ventas_chart"]["values"]), 450.0)
        self.assertEqual(
            estadisticas["productos_mas_vendidos"][0]["unidades_vendidas"],
            4,
        )
        self.assertEqual(len(estadisticas["ultimos_pedidos"]), 5)
        self.assertEqual(estadisticas["unidades_stock"], 15)
        self.assertEqual(
            estadisticas["inventario_por_categoria"][0]["unidades"], 15
        )

        pagado.refresh_from_db()
        en_envio.refresh_from_db()
        entregado.refresh_from_db()
        self.assertEqual(pagado.total, Decimal("200.00"))
        self.assertEqual(en_envio.total, Decimal("100.00"))
        self.assertEqual(entregado.total, Decimal("50.00"))

    @patch("core.servicios_dashboard.timezone.localdate", return_value=HOY)
    def test_variacion_no_muestra_porcentaje_si_el_periodo_anterior_es_cero(
        self, _localdate
    ):
        self.crear_pedido(
            HOY, Pedido.Estado.PAGADO, self.variante, 1, "100.00"
        )

        estadisticas = obtener_estadisticas_dashboard()

        self.assertIsNone(estadisticas["ventas_variacion"])
        self.assertIsNone(estadisticas["pedidos_variacion"])

    def test_dashboard_sin_datos_de_ventas_responde_y_muestra_estados_vacios(self):
        administrador = User.objects.create_user(
            username="admin-stats",
            email="admin-stats@example.com",
            password="ClaveSegura123!",
            rol="ADMIN",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(administrador)

        respuesta = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "topbar__title")
        self.assertNotContains(respuesta, "topbar__date")
        self.assertContains(respuesta, "Aún no hay ventas")
        self.assertContains(respuesta, "Aún no hay pedidos registrados.")
        self.assertContains(respuesta, "No hay una meta diaria vigente.")
        self.assertContains(respuesta, "No hay una meta mensual vigente.")
        self.assertNotContains(respuesta, "TODO")

    @patch("core.servicios_dashboard.timezone.localdate", return_value=HOY)
    def test_dashboard_muestra_progreso_diario_y_mensual_en_barras(self, _localdate):
        self.crear_pedido(HOY, Pedido.Estado.PAGADO, self.variante, 2, "100.00")
        MetaVentas.objects.create(
            tipo=MetaVentas.Tipo.DIARIA,
            monto=Decimal("400.00"),
            fecha_inicio=HOY,
            fecha_fin=HOY,
        )
        MetaVentas.objects.create(
            tipo=MetaVentas.Tipo.MENSUAL,
            monto=Decimal("1000.00"),
            fecha_inicio=date(2026, 3, 1),
            fecha_fin=date(2026, 3, 31),
        )
        administrador = User.objects.create_user(
            username="admin-metas",
            email="admin-metas@example.com",
            password="ClaveSegura123!",
            rol="ADMIN",
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_login(administrador)

        respuesta = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'style="width: 50%;"', html=False)
        self.assertContains(respuesta, 'style="width: 20%;"', html=False)
        self.assertContains(respuesta, "$ 200 de $ 400 COP")
        self.assertContains(respuesta, "$ 200 de $ 1.000 COP")


class ComandosDemoTests(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user(
            username="cliente-demo",
            email="cliente-demo@example.com",
            password="ClaveSegura123!",
            rol="CLIENTE",
        )
        self.clientes_originales = User.objects.count()

    @override_settings(DEBUG=False)
    def test_comandos_demo_se_bloquean_fuera_de_debug(self):
        with self.assertRaises(CommandError):
            call_command("cargar_demo", stdout=StringIO())
        with self.assertRaises(CommandError):
            call_command("borrar_demo", stdout=StringIO())

        self.assertEqual(User.objects.count(), self.clientes_originales)
        self.assertFalse(Producto.objects.filter(nombre__startswith="[DEMO]").exists())

    @override_settings(DEBUG=True)
    def test_cargar_demo_es_idempotente_y_borrar_demo_no_toca_clientes(self):
        call_command("cargar_demo", stdout=StringIO())
        conteos_primera_carga = (
            Producto.objects.filter(nombre__startswith="[DEMO]").count(),
            Pedido.objects.filter(es_demo=True).count(),
            Gasto.objects.filter(es_demo=True).count(),
            MetaVentas.objects.filter(es_demo=True).count(),
        )
        call_command("cargar_demo", stdout=StringIO())
        conteos_segunda_carga = (
            Producto.objects.filter(nombre__startswith="[DEMO]").count(),
            Pedido.objects.filter(es_demo=True).count(),
            Gasto.objects.filter(es_demo=True).count(),
            MetaVentas.objects.filter(es_demo=True).count(),
        )

        self.assertEqual(conteos_primera_carga, (10, 10, 3, 2))
        self.assertEqual(conteos_segunda_carga, conteos_primera_carga)
        self.assertEqual(User.objects.count(), self.clientes_originales)
        self.assertEqual(
            Producto.objects.filter(
                nombre__startswith="[DEMO]",
                activo=True,
                es_borrador=False,
            ).count(),
            10,
        )
        self.assertTrue(
            VarianteProducto.objects.filter(
                producto__nombre__startswith="[DEMO]",
                stock__gt=0,
            ).exists()
        )
        estadisticas = obtener_estadisticas_dashboard()
        self.assertGreater(estadisticas["stock_bajo"], 0)
        self.assertTrue(
            any(
                categoria["stock_bajo"]
                for categoria in estadisticas["inventario_por_categoria"]
            )
        )
        respuesta_catalogo = self.client.get(reverse("core:catalogo"))
        self.assertEqual(respuesta_catalogo.status_code, 200)
        self.assertContains(respuesta_catalogo, "Anillo Aurora")
        self.assertNotContains(respuesta_catalogo, "[DEMO]")
        self.assertNotContains(respuesta_catalogo, "Producto de demostración")

        call_command("borrar_demo", stdout=StringIO())

        self.assertEqual(User.objects.count(), self.clientes_originales)
        self.assertFalse(Producto.objects.filter(nombre__startswith="[DEMO]").exists())
        self.assertFalse(Pedido.objects.filter(es_demo=True).exists())
        self.assertFalse(Gasto.objects.filter(es_demo=True).exists())
        self.assertFalse(MetaVentas.objects.filter(es_demo=True).exists())
