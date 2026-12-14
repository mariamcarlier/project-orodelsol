"""Pruebas de VM-03 (JODS-97): detalle de producto con cálculo de precio de referencia.

Nota de trazabilidad (ADR 0003 / ADR 0004): este archivo conserva su nombre
histórico `test_vm18_detalle.py` por compatibilidad, pero prueba el cálculo
orientativo del detalle de producto (Alternativa A), que pertenece a **VM-03
(`JODS-97`)**. La historia **VM-18 (`JODS-112`)** corresponde a observaciones
comerciales internas (`test_paso5_vm18_observaciones.py`).

Lo que se comprueba, en el orden de la historia:

  1. Acceso: solo MAYORISTA aprobado (y administración). Anónimo, cliente y mayorista pendiente quedan fuera (DEC-08).
  2. Validación de servidor: variante de otro producto inactiva o sin stock
     se rechaza; cantidad inválida se maneja sin romper.
  3. Cálculo: coincide exactamente con `precio_con_tramo` (sin fórmula
     duplicada).
  4. DEC-18: sin porcentaje → precio base y «Sin descuento definido».
  5. Cantidad por debajo del primer tramo → mensaje con el mínimo leído de
     la configuración.
  6. El precio de la petición se ignora.
  7. No se escribe en base de datos ni se toca el inventario.
  8. DEC-03: todo va etiquetado como referencia.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import (
    Coleccion,
    Material,
    Producto,
    Talla,
    VarianteProducto,
)
from mayoristas import selectors, servicios
from mayoristas.models import SolicitudMayorista, TramoPrecioReferencia

Usuario = get_user_model()

REFERENCIA = "Precio de referencia — sujeto a cotización"


# ─────────────────────────────────────────────────────────────────────
# Utilidades
# ─────────────────────────────────────────────────────────────────────

def crear_admin(nombre="adm"):
    usuario = Usuario.objects.create_user(
        username=nombre, email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123", rol="ADMIN",
    )
    usuario.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="mayoristas",
            codename__in=["ver_bandeja_solicitudesmayoristas",
                          "gestionar_solicitudesmayoristas"],
        )
    )
    return Usuario.objects.get(pk=usuario.pk)


def crear_mayorista(nombre="mayo"):
    """MAYORISTA con solicitud APROBADA, que es el estado real (DEC-08)."""
    usuario = Usuario.objects.create_user(
        username=nombre, email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123", rol="MAYORISTA",
    )
    SolicitudMayorista.objects.create(
        usuario=usuario, tipo_persona="EMPRESA", nit=f"NIT-{nombre}",
        nombre_comercial="Boutique Sol", representante_legal="Ana Pérez",
        ciudad="Bogotá", telefono="3001234567", correo=usuario.email,
        canal_venta="Tienda", estado="APROBADA",
    )
    return usuario


def crear_pendiente(nombre="pend"):
    """Rol CLIENTE con solicitud PENDIENTE: no entra al canal B2B."""
    usuario = Usuario.objects.create_user(
        username=nombre, email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123",
    )
    SolicitudMayorista.objects.create(
        usuario=usuario, tipo_persona="EMPRESA", nit=f"NIT-{nombre}",
        nombre_comercial="Pendiente SAS", representante_legal="Ana",
        ciudad="Bogotá", telefono="3000000000", correo=usuario.email,
        canal_venta="Tienda", estado="PENDIENTE",
    )
    return usuario


class BaseProductoTests(TestCase):
    """Producto con dos variantes disponibles y uno agotado."""

    @classmethod
    def setUpTestData(cls):
        cls.coleccion = Coleccion.objects.create(nombre="Alma Dorada")
        cls.talla = Talla.objects.create(talla_us=Decimal("7.0"))
        cls.talla8 = Talla.objects.create(talla_us=Decimal("8.0"))
        cls.talla9 = Talla.objects.create(talla_us=Decimal("9.0"))
        cls.material = Material.objects.create(nombre="Oro 18K")

        cls.producto = cls._producto("AN-001", "Anillo Aurora", "100000")
        cls.variante_a = cls._variante(cls.producto, cls.talla, "AUR-7", 5, "20000")
        cls.variante_b = cls._variante(cls.producto, cls.talla8, "AUR-8", 2, "45000")

        # Variante inactiva con stock: no debe poder elegirse.
        # Talla distinta: (producto, talla, material) es único.
        cls.variante_inactiva = cls._variante(
            cls.producto, cls.talla9, "AUR-OFF", 9, "0", activa=False
        )

        # Otro producto, para probar el ataque de «variante de otro producto».
        cls.otro = cls._producto("AN-002", "Anillo Eclipse", "90000")
        cls.variante_ajena = cls._variante(cls.otro, cls.talla, "ECL-7", 3, "0")

        # Producto sin stock: su ficha no debe existir para el mayorista.
        cls.agotado = cls._producto("AN-003", "Anillo Vela", "80000")
        cls._variante(cls.agotado, cls.talla, "VEL-7", 0, "0")

    @classmethod
    def _producto(cls, codigo, nombre, precio):
        producto = Producto.objects.create(
            codigo=codigo, nombre=nombre, detalle="Pieza de prueba",
            precio=Decimal(precio), coleccion=cls.coleccion,
        )
        producto.tallas.set([cls.talla, cls.talla8, cls.talla9])
        producto.materiales.set([cls.material])
        return producto

    @classmethod
    def _variante(cls, producto, talla, sku, stock, adicional, activa=True):
        return VarianteProducto.objects.create(
            producto=producto, talla=talla, material=cls.material,
            sku=sku, stock=stock, precio_adicional=Decimal(adicional),
            activa=activa,
        )

    def url(self, producto=None):
        return reverse(
            "mayoristas:producto_mayorista", args=[(producto or self.producto).pk]
        )

    def tramos_por_defecto(self, porcentaje="10.00"):
        TramoPrecioReferencia.objects.create(
            nombre="Medio", cantidad_minima=10, cantidad_maxima=29,
            porcentaje=Decimal(porcentaje),
        )
        TramoPrecioReferencia.objects.create(
            nombre="Alto", cantidad_minima=30, cantidad_maxima=59,
            porcentaje=Decimal("15.00"),
        )
        TramoPrecioReferencia.objects.create(
            nombre="Mayor", cantidad_minima=60, cantidad_maxima=None,
            porcentaje=Decimal("20.00"),
        )


# ─────────────────────────────────────────────────────────────────────
# 1. Acceso (DEC-08)
# ─────────────────────────────────────────────────────────────────────

class AccesoDetalleTests(BaseProductoTests):
    def test_anonimo_va_al_login(self):
        respuesta = self.client.get(self.url())
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/login/", respuesta["Location"])

    def test_un_cliente_sin_solicitud_recibe_403(self):
        cliente = Usuario.objects.create_user(
            username="cli", email="cli@ejemplo.com", password="Clave-segura-123"
        )
        self.client.force_login(cliente)
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_un_mayorista_pendiente_no_entra(self):
        """DEC-08: tener solicitud PENDIENTE no da acceso."""
        self.client.force_login(crear_pendiente())
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_un_mayorista_rechazado_no_entra(self):
        usuario = Usuario.objects.create_user(
            username="rech", email="rech@ejemplo.com", password="Clave-segura-123"
        )
        SolicitudMayorista.objects.create(
            usuario=usuario, tipo_persona="EMPRESA", nit="NIT-RECH",
            nombre_comercial="Rechazada SAS", representante_legal="Ana",
            ciudad="Bogotá", telefono="3000000000", correo=usuario.email,
            canal_venta="Tienda", estado="RECHAZADA",
        )
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_un_mayorista_aprobado_entra(self):
        self.client.force_login(crear_mayorista())
        self.assertEqual(self.client.get(self.url()).status_code, 200)

    def test_administracion_entra(self):
        self.client.force_login(crear_admin())
        self.assertEqual(self.client.get(self.url()).status_code, 200)

    def test_el_selector_de_acceso_es_la_fuente_de_verdad(self):
        self.assertTrue(selectors.tiene_acceso_b2b(crear_mayorista("m2")))
        self.assertFalse(selectors.tiene_acceso_b2b(crear_pendiente("p2")))


# ─────────────────────────────────────────────────────────────────────
# 2. Validación de servidor
# ─────────────────────────────────────────────────────────────────────

class ValidacionTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())
        self.tramos_por_defecto()

    def _get(self, **params):
        return self.client.get(self.url(), params)

    def test_variante_de_otro_producto_se_rechaza(self):
        respuesta = self._get(variante=self.variante_ajena.pk, cantidad=15)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(respuesta.context["desglose"])
        self.assertIn("variante", respuesta.context["formulario"].errors)

    def test_variante_inactiva_se_rechaza(self):
        respuesta = self._get(variante=self.variante_inactiva.pk, cantidad=15)
        self.assertIsNone(respuesta.context["desglose"])

    def test_variante_inexistente_se_rechaza(self):
        respuesta = self._get(variante=99999, cantidad=15)
        self.assertIsNone(respuesta.context["desglose"])

    def test_cantidad_cero_se_rechaza(self):
        respuesta = self._get(variante=self.variante_a.pk, cantidad=0)
        self.assertIsNone(respuesta.context["desglose"])
        self.assertIn("cantidad", respuesta.context["formulario"].errors)

    def test_cantidad_negativa_se_rechaza(self):
        respuesta = self._get(variante=self.variante_a.pk, cantidad=-5)
        self.assertIsNone(respuesta.context["desglose"])

    def test_cantidad_no_numerica_se_rechaza(self):
        respuesta = self._get(variante=self.variante_a.pk, cantidad="muchas")
        self.assertIsNone(respuesta.context["desglose"])
        self.assertIn("cantidad", respuesta.context["formulario"].errors)

    def test_cantidad_decimal_se_rechaza(self):
        respuesta = self._get(variante=self.variante_a.pk, cantidad="12.5")
        self.assertIsNone(respuesta.context["desglose"])

    def test_cantidad_ausente_se_rechaza(self):
        respuesta = self._get(variante=self.variante_a.pk)
        self.assertIsNone(respuesta.context["desglose"])

    def test_sin_parametros_no_hay_error(self):
        respuesta = self.client.get(self.url())
        self.assertEqual(respuesta.status_code, 200)
        self.assertIsNone(respuesta.context["desglose"])
        self.assertFalse(respuesta.context["consultado"])

    def test_una_sola_variante_se_preselecciona(self):
        from mayoristas.forms import CalculoPrecioMayoristaForm

        variantes = selectors.variantes_disponibles_de(self.otro)
        formulario = CalculoPrecioMayoristaForm(variantes=variantes)
        self.assertEqual(formulario.fields["variante"].initial, variantes[0].pk)


# ─────────────────────────────────────────────────────────────────────
# 3. Cálculo sin fórmula duplicada
# ─────────────────────────────────────────────────────────────────────

class CalculoTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())

    def test_coincide_con_el_servicio_de_precios(self):
        """La pantalla no recalcula: el número es el del servicio."""
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_b.pk, "cantidad": 25}
        )
        desglose = respuesta.context["desglose"]

        esperado = servicios.precio_con_tramo(
            self.variante_b.precio_final, 25
        )
        self.assertEqual(desglose["precio_unitario"], esperado["precio_unitario"])
        self.assertEqual(desglose["total"], esperado["total"])
        self.assertEqual(desglose["porcentaje"], esperado["porcentaje"])
        self.assertEqual(desglose["calculado"], esperado["calculado"])

    def test_tramo_con_porcentaje_calcula_bien(self):
        """145 000 con 10 % = 130 500; por 25 = 3 262 500."""
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_b.pk, "cantidad": 25}
        )
        desglose = respuesta.context["desglose"]
        self.assertTrue(desglose["calculado"])
        self.assertEqual(desglose["precio_unitario"], Decimal("130500.00"))
        self.assertEqual(desglose["total"], Decimal("3262500.00"))

    def test_elige_el_tramo_correcto_segun_cantidad(self):
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 60}
        )
        desglose = respuesta.context["desglose"]
        self.assertEqual(desglose["tramo"].nombre, "Mayor")
        self.assertEqual(desglose["porcentaje"], Decimal("20.00"))

    def test_el_precio_base_sale_de_la_variante(self):
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 10}
        )
        self.assertEqual(
            respuesta.context["desglose"]["precio_base"],
            self.variante_a.precio_final,
        )


# ─────────────────────────────────────────────────────────────────────
# 4. DEC-18 y umbral del primer tramo
# ─────────────────────────────────────────────────────────────────────

class SinDescuentoTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())

    def test_sin_porcentaje_precio_base_y_sin_descuento_definido(self):
        TramoPrecioReferencia.objects.create(
            nombre="Medio", cantidad_minima=10, cantidad_maxima=29
        )
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 15}
        )
        desglose = respuesta.context["desglose"]
        self.assertFalse(desglose["calculado"])
        self.assertEqual(desglose["precio_unitario"], self.variante_a.precio_final)
        self.assertIn("Sin descuento definido", desglose["mensaje"])
        self.assertContains(respuesta, "Sin descuento definido")

    def test_tramo_sin_cifra_se_distingue_de_no_tener_tramo(self):
        """Dos situaciones distintas, dos mensajes distintos."""
        TramoPrecioReferencia.objects.create(
            nombre="Medio", cantidad_minima=10, cantidad_maxima=29
        )
        con_tramo = servicios.desglose_precio_referencia(self.variante_a, 15)
        sin_tramo = servicios.desglose_precio_referencia(self.variante_a, 5)

        self.assertEqual(con_tramo["situacion"], servicios.SITUACION_SIN_CIFRA)
        self.assertEqual(sin_tramo["situacion"], servicios.SITUACION_SIN_TRAMO)
        self.assertNotEqual(con_tramo["mensaje"], sin_tramo["mensaje"])

    def test_por_debajo_del_primer_tramo_avisa_con_el_minimo(self):
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 5}
        )
        desglose = respuesta.context["desglose"]
        self.assertFalse(desglose["calculado"])
        self.assertEqual(desglose["precio_unitario"], self.variante_a.precio_final)
        self.assertIn("10", desglose["mensaje"])
        self.assertContains(respuesta, "El primer tramo empieza en 10")

    def test_el_minimo_se_lee_de_la_configuracion_no_de_la_plantilla(self):
        """Si el tramo cambia a 25, el mensaje dice 25 sin tocar el HTML."""
        TramoPrecioReferencia.objects.create(
            nombre="Medio", cantidad_minima=25, cantidad_maxima=49,
            porcentaje=Decimal("10.00"),
        )
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 5}
        )
        self.assertContains(respuesta, "El primer tramo empieza en 25")
        self.assertNotContains(respuesta, "El primer tramo empieza en 10")

    def test_sin_ningun_tramo_lo_dice(self):
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 100}
        )
        desglose = respuesta.context["desglose"]
        self.assertFalse(desglose["calculado"])
        self.assertIn("todavía no hay tramos", desglose["mensaje"].lower())


# ─────────────────────────────────────────────────────────────────────
# 5. El precio del cliente se ignora
# ─────────────────────────────────────────────────────────────────────

class PrecioManipuladoTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())
        self.tramos_por_defecto()

    def test_un_precio_enviado_por_get_se_ignora(self):
        respuesta = self.client.get(
            self.url(),
            {
                "variante": self.variante_a.pk,
                "cantidad": 10,
                "precio": "1",
                "precio_base": "1",
                "precio_unitario": "1",
                "total": "1",
            },
        )
        desglose = respuesta.context["desglose"]
        # 120 000 con 10 % = 108 000. Si el navegador mandara el precio, sería 1.
        self.assertEqual(desglose["precio_base"], Decimal("120000.00"))
        self.assertEqual(desglose["precio_unitario"], Decimal("108000.00"))

    def test_no_existe_campo_de_precio_en_el_formulario(self):
        from mayoristas.forms import CalculoPrecioMayoristaForm

        variantes = selectors.variantes_disponibles_de(self.producto)
        formulario = CalculoPrecioMayoristaForm(variantes=variantes)
        self.assertEqual(
            list(formulario.fields), ["variante", "cantidad"]
        )


# ─────────────────────────────────────────────────────────────────────
# 6. Sin escrituras ni cambios de inventario
# ─────────────────────────────────────────────────────────────────────

class SinEfectosTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())
        self.tramos_por_defecto()

    def test_no_crea_registros(self):
        from django.apps import apps

        antes = {
            m._meta.label: m.objects.count()
            for m in apps.get_models()
            if not m._meta.abstract
        }
        for cantidad in (5, 15, 35, 70):
            self.client.get(
                self.url(), {"variante": self.variante_a.pk, "cantidad": cantidad}
            )
        despues = {
            m._meta.label: m.objects.count()
            for m in apps.get_models()
            if not m._meta.abstract
        }
        self.assertEqual(antes, despues)

    def test_no_modifica_el_inventario(self):
        stock_antes = list(
            VarianteProducto.objects.order_by("pk").values_list("pk", "stock")
        )
        for cantidad in (1, 10, 30, 60, 500):
            self.client.get(
                self.url(), {"variante": self.variante_a.pk, "cantidad": cantidad}
            )
        stock_despues = list(
            VarianteProducto.objects.order_by("pk").values_list("pk", "stock")
        )
        self.assertEqual(stock_antes, stock_despues)

    def test_la_consulta_es_idempotente(self):
        params = {"variante": self.variante_a.pk, "cantidad": 30}
        primera = self.client.get(self.url(), params).context["desglose"]
        segunda = self.client.get(self.url(), params).context["desglose"]
        self.assertEqual(primera["total"], segunda["total"])
        self.assertEqual(primera["precio_unitario"], segunda["precio_unitario"])

    def test_la_vista_solo_hace_lecturas(self):
        """Ningún INSERT/UPDATE/DELETE durante el cálculo."""
        with CaptureQueriesContext(connection) as contexto:
            self.client.get(
                self.url(), {"variante": self.variante_a.pk, "cantidad": 25}
            )
        escrituras = [
            q["sql"] for q in contexto.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(escrituras, [])


# ─────────────────────────────────────────────────────────────────────
# 7. Pantalla: DEC-03 y estado
# ─────────────────────────────────────────────────────────────────────

class PantallaTests(BaseProductoTests):
    def setUp(self):
        self.client.force_login(crear_mayorista())

    def test_el_aviso_de_referencia_esta_sin_calcular(self):
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, REFERENCIA)

    def test_el_aviso_de_referencia_esta_con_calculo(self):
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 15}
        )
        self.assertContains(respuesta, REFERENCIA)
        self.assertContains(respuesta, "asesor autorizado")

    def test_un_producto_agotado_da_404(self):
        self.assertEqual(self.client.get(self.url(self.agotado)).status_code, 404)

    def test_un_producto_inexistente_da_404(self):
        respuesta = self.client.get(
            reverse("mayoristas:producto_mayorista", args=[999999])
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_el_catalogo_enlaza_a_la_ficha(self):
        respuesta = self.client.get(reverse("mayoristas:catalogo"))
        self.assertContains(respuesta, self.url())

    def test_sin_contacto_configurado_no_se_inventa_un_boton(self):
        self.tramos_por_defecto()
        respuesta = self.client.get(
            self.url(), {"variante": self.variante_a.pk, "cantidad": 15}
        )
        self.assertContains(respuesta, "pendiente de configurar")
        self.assertNotContains(respuesta, "wa.me")

    def test_con_contacto_configurado_aparece_el_boton(self):
        self.tramos_por_defecto()
        with self.settings(CONTACTO_MAYORISTAS_URL="https://wa.me/570000000000"):
            respuesta = self.client.get(
                self.url(), {"variante": self.variante_a.pk, "cantidad": 15}
            )
        self.assertContains(respuesta, "Hablar con un asesor")
        self.assertContains(respuesta, "https://wa.me/570000000000")

    def test_el_boton_no_crea_nada(self):
        """El botón es un enlace externo, no un formulario de pedido.

        No se comprueba «no hay method=post» en toda la página porque el
        header incluye el formulario de cerrar sesión, que sí es POST y no
        tiene nada que ver con esta historia. Se comprueba lo que importa: el
        botón de contacto es un <a> y no un <form>.
        """
        self.tramos_por_defecto()
        with self.settings(CONTACTO_MAYORISTAS_URL="https://wa.me/570000000000"):
            respuesta = self.client.get(
                self.url(), {"variante": self.variante_a.pk, "cantidad": 15}
            )
        html = respuesta.content.decode()
        posicion = html.find("Hablar con un asesor")
        self.assertGreater(posicion, 0)
        # El botón cuelga de un <a href="...">, no de un form que envíe datos.
        fragmento = html[max(0, posicion - 220):posicion]
        self.assertIn("<a", fragmento)
        self.assertIn("wa.me", fragmento)
        self.assertNotIn("<form", fragmento)
        self.assertEqual(SolicitudMayorista.objects.count(), 1)