"""Pruebas del Paso 4 — VM-16 (JODS-110): condiciones comerciales individuales.

Cubre:
  1. Modelo `CondicionComercialMayorista` y restricciones en BD / `clean()`.
  2. Servicio `guardar_condicion_comercial` y capa de resolución
     `resolver_precio_referencia` / `desglose_precio_referencia`:
     - Individual > global (sin acumulación).
     - Individual < global (según política).
     - Política por defecto `PENDIENTE_APROBACION` (conserva tramos globales).
     - Con `cantidad_minima` y sin `cantidad_minima`.
     - `porcentaje_descuento=None` (DEC-18) vs `Decimal("0.00")`.
     - Condición vencida, futura, inactiva, cliente sin condición y cliente suspendido.
     - Contrato intacto de `precio_con_tramo` y sin alteración de inventario.
  3. Permisos, Ficha 360° y vista `GuardarCondicionComercialView` (POST + CSRF + 405).
  4. Integración segura con `DetalleProductoMayoristaView` (VM-03).
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Coleccion, Material, Producto, Talla, VarianteProducto
from mayoristas import selectors, servicios
from mayoristas.models import (
    ClienteMayorista,
    CondicionComercialMayorista,
    SolicitudMayorista,
    TramoPrecioReferencia,
)

Usuario = get_user_model()


def _crear_usuario(username, rol="CLIENTE", permisos=(), is_staff=False):
    usuario = Usuario.objects.create_user(
        username=username,
        email=f"{username}@ejemplo.com",
        password="Clave-segura-123",
        rol=rol,
        is_staff=is_staff,
    )
    if permisos:
        perms = []
        for perm in permisos:
            app_label, codename = perm.split(".")
            perms.append(
                Permission.objects.get(
                    content_type__app_label=app_label,
                    codename=codename,
                )
            )
        usuario.user_permissions.add(*perms)
    return Usuario.objects.get(pk=usuario.pk)


def _crear_cliente_mayorista(
    username="mayo_vm16",
    nit="901555111",
    estado=ClienteMayorista.EstadoComercial.ACTIVO,
):
    usuario = _crear_usuario(username, rol="MAYORISTA")
    solicitud = SolicitudMayorista.objects.create(
        usuario=usuario,
        tipo_persona="EMPRESA",
        nit=nit,
        nombre_comercial=f"Joyería {username}",
        representante_legal="Laura Gómez",
        ciudad="Medellín",
        telefono="3009876543",
        correo=usuario.email,
        canal_venta="Tienda",
        estado="APROBADA",
    )
    cliente = ClienteMayorista.objects.create(
        usuario=usuario,
        solicitud_origen=solicitud,
        tipo_persona="EMPRESA",
        nit=nit,
        nombre_comercial=solicitud.nombre_comercial,
        representante_legal=solicitud.representante_legal,
        ciudad=solicitud.ciudad,
        telefono=solicitud.telefono,
        correo=solicitud.correo,
        canal_venta=solicitud.canal_venta,
        estado_comercial=estado,
    )
    return usuario, cliente


class CondicionComercialModeloTests(TestCase):
    def setUp(self):
        _, self.cliente = _crear_cliente_mayorista()

    def test_porcentaje_nulo_por_defecto_respeta_dec18(self):
        condicion = CondicionComercialMayorista.objects.create(cliente=self.cliente)
        self.assertIsNone(condicion.porcentaje_descuento)
        self.assertFalse(condicion.configurada)
        self.assertTrue(condicion.activa)
        self.assertTrue(condicion.es_vigente())
        self.assertTrue(condicion.aplica_a_cantidad(1))

    def test_cero_por_ciento_es_configurado_distinto_de_nulo(self):
        condicion = CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("0.00"),
        )
        self.assertTrue(condicion.configurada)
        self.assertEqual(condicion.porcentaje_descuento, Decimal("0.00"))

    def test_restricciones_bd_rechazan_valores_invalidos(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            CondicionComercialMayorista.objects.create(
                cliente=self.cliente,
                porcentaje_descuento=Decimal("-0.01"),
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CondicionComercialMayorista.objects.create(
                cliente=self.cliente,
                porcentaje_descuento=Decimal("100.01"),
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CondicionComercialMayorista.objects.create(
                cliente=self.cliente,
                cantidad_minima=0,
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CondicionComercialMayorista.objects.create(
                cliente=self.cliente,
                vigente_desde=date(2026, 6, 10),
                vigente_hasta=date(2026, 6, 1),
            )

    def test_clean_valida_rango_fechas_y_porcentaje(self):
        condicion = CondicionComercialMayorista(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("120.00"),
            vigente_desde=date(2026, 8, 10),
            vigente_hasta=date(2026, 8, 1),
        )
        with self.assertRaises(ValidationError) as ctx:
            condicion.clean()
        self.assertIn("porcentaje_descuento", ctx.exception.message_dict)
        self.assertIn("vigente_hasta", ctx.exception.message_dict)


class ResolucionPrecioReferenciaTests(TestCase):
    def setUp(self):
        _, self.cliente = _crear_cliente_mayorista("mayo_calc", nit="901555222")
        self.tramo = TramoPrecioReferencia.objects.create(
            nombre="Medio mayorista",
            cantidad_minima=10,
            cantidad_maxima=29,
            porcentaje=Decimal("10.00"),
            activo=True,
        )
        self.coleccion = Coleccion.objects.create(nombre="Sol de Oro")
        self.talla = Talla.objects.create(talla_us=Decimal("7.0"))
        self.material = Material.objects.create(nombre="Oro 18K")
        self.producto = Producto.objects.create(
            codigo="PR-VM16",
            nombre="Anillo Imperial",
            coleccion=self.coleccion,
            precio=Decimal("100000.00"),
            activo=True,
        )
        self.variante = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla,
            material=self.material,
            sku="IMP-7",
            stock=12,
            precio_adicional=Decimal("0.00"),
            activa=True,
        )

    def test_contrato_precio_con_tramo_permanece_intacto(self):
        resultado = servicios.precio_con_tramo(Decimal("100000"), 15)
        self.assertEqual(
            set(resultado.keys()),
            {"tramo", "porcentaje", "precio_unitario", "total", "calculado", "existe_tramo"},
        )
        self.assertTrue(resultado["calculado"])
        self.assertEqual(resultado["porcentaje"], Decimal("10.00"))
        self.assertEqual(resultado["precio_unitario"], Decimal("90000.00"))
        self.assertEqual(resultado["total"], Decimal("1350000.00"))

    def test_individual_mayor_que_global_sin_acumulacion(self):
        CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("15.00"),
            activa=True,
        )

        # Por defecto: PENDIENTE_APROBACION conserva tramo global (10 %), no activa precedencia no aprobada.
        res_pendiente = servicios.resolver_precio_referencia(
            Decimal("100000"), 15, cliente=self.cliente
        )
        self.assertEqual(res_pendiente["politica_precedencia"], servicios.POLITICA_PRECEDENCIA_PENDIENTE)
        self.assertTrue(res_pendiente["precedencia_pendiente"])
        self.assertEqual(res_pendiente["porcentaje"], Decimal("10.00"))
        self.assertEqual(res_pendiente["origen_descuento"], servicios.ORIGEN_TRAMO_GLOBAL)

        # Con MEJOR_BENEFICIO: elige 15 % (nunca 25 % acumulado).
        res_mejor = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertTrue(res_mejor["calculado"])
        self.assertEqual(res_mejor["porcentaje"], Decimal("15.00"))
        self.assertEqual(res_mejor["precio_unitario"], Decimal("85000.00"))
        self.assertEqual(res_mejor["total"], Decimal("1275000.00"))
        self.assertEqual(res_mejor["origen_descuento"], servicios.ORIGEN_INDIVIDUAL)

        # Con INDIVIDUAL_PREVALECE: elige 15 % (nunca acumulado).
        res_ind = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertEqual(res_ind["porcentaje"], Decimal("15.00"))
        self.assertEqual(res_ind["origen_descuento"], servicios.ORIGEN_INDIVIDUAL)

    def test_individual_menor_que_global_segun_politica(self):
        CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("5.00"),
            activa=True,
        )

        # MEJOR_BENEFICIO elige el tramo global (10 % > 5 %).
        res_mejor = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertEqual(res_mejor["porcentaje"], Decimal("10.00"))
        self.assertEqual(res_mejor["precio_unitario"], Decimal("90000.00"))
        self.assertEqual(res_mejor["origen_descuento"], servicios.ORIGEN_TRAMO_GLOBAL)

        # INDIVIDUAL_PREVALECE aplica la condición pactada del cliente (5 %).
        res_ind = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertEqual(res_ind["porcentaje"], Decimal("5.00"))
        self.assertEqual(res_ind["precio_unitario"], Decimal("95000.00"))
        self.assertEqual(res_ind["origen_descuento"], servicios.ORIGEN_INDIVIDUAL)

    def test_cantidad_minima_individual_y_sin_minima(self):
        condicion = CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("18.00"),
            cantidad_minima=20,
            activa=True,
        )

        # Debajo de 20 unidades: no aplica individual, cae al tramo global (10 %).
        res_menor = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertFalse(res_menor["condicion_cumple_cantidad"])
        self.assertEqual(res_menor["porcentaje"], Decimal("10.00"))
        self.assertEqual(res_menor["origen_descuento"], servicios.ORIGEN_TRAMO_GLOBAL)

        # Desde 20 unidades: aplica condición individual (18 %).
        res_cumple = servicios.resolver_precio_referencia(
            Decimal("100000"),
            20,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertTrue(res_cumple["condicion_cumple_cantidad"])
        self.assertEqual(res_cumple["porcentaje"], Decimal("18.00"))
        self.assertEqual(res_cumple["origen_descuento"], servicios.ORIGEN_INDIVIDUAL)

        # Sin cantidad_minima: aplica desde 1 unidad incluso debajo del primer tramo global.
        condicion.cantidad_minima = None
        condicion.save(update_fields=["cantidad_minima"])
        res_uno = servicios.resolver_precio_referencia(
            Decimal("100000"),
            1,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertEqual(res_uno["porcentaje"], Decimal("18.00"))
        self.assertEqual(res_uno["precio_unitario"], Decimal("82000.00"))

    def test_porcentaje_nulo_dec18_y_cero_explicito(self):
        self.tramo.delete()
        condicion = CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=None,
            activa=True,
        )
        desglose = servicios.desglose_precio_referencia(
            self.variante,
            5,
            cliente=self.cliente,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertFalse(desglose["calculado"])
        self.assertEqual(desglose["situacion"], servicios.SITUACION_SIN_CIFRA)
        self.assertEqual(desglose["mensaje"], "Sin descuento definido.")
        self.assertEqual(desglose["precio_unitario"], Decimal("100000.00"))

        # 0.00 % explícito sí está configurado.
        condicion.porcentaje_descuento = Decimal("0.00")
        condicion.save(update_fields=["porcentaje_descuento"])
        desglose_cero = servicios.desglose_precio_referencia(
            self.variante,
            5,
            cliente=self.cliente,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertTrue(desglose_cero["calculado"])
        self.assertEqual(desglose_cero["porcentaje"], Decimal("0.00"))
        self.assertEqual(desglose_cero["precio_unitario"], Decimal("100000.00"))
        self.assertEqual(desglose_cero["origen_descuento"], servicios.ORIGEN_INDIVIDUAL)

    def test_condicion_vencida_futura_inactiva_y_cliente_suspendido_no_aplican(self):
        hoy = timezone.localdate()
        condicion = CondicionComercialMayorista.objects.create(
            cliente=self.cliente,
            porcentaje_descuento=Decimal("20.00"),
            vigente_desde=hoy - timedelta(days=10),
            vigente_hasta=hoy - timedelta(days=1),
            activa=True,
        )
        # Vencida
        res_vencida = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            fecha=hoy,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertIsNone(res_vencida["condicion_individual"])
        self.assertEqual(res_vencida["porcentaje"], Decimal("10.00"))

        # Futura
        condicion.vigente_desde = hoy + timedelta(days=2)
        condicion.vigente_hasta = hoy + timedelta(days=30)
        condicion.save()
        res_futura = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            fecha=hoy,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertIsNone(res_futura["condicion_individual"])

        # Inactiva
        condicion.vigente_desde = None
        condicion.vigente_hasta = None
        condicion.activa = False
        condicion.save()
        res_inactiva = servicios.resolver_precio_referencia(
            Decimal("100000"),
            15,
            cliente=self.cliente,
            fecha=hoy,
            politica=servicios.POLITICA_INDIVIDUAL_PREVALECE,
        )
        self.assertIsNone(res_inactiva["condicion_individual"])

        # Cliente suspendido aunque condición activa
        condicion.activa = True
        condicion.save()
        self.cliente.estado_comercial = ClienteMayorista.EstadoComercial.SUSPENDIDO
        self.cliente.save(update_fields=["estado_comercial"])
        self.assertIsNone(selectors.condicion_comercial_vigente_de(self.cliente, fecha=hoy))

    def test_cliente_sin_condicion_y_no_altera_inventario(self):
        stock_inicial = self.variante.stock
        desglose = servicios.desglose_precio_referencia(
            self.variante,
            15,
            cliente=self.cliente,
            politica=servicios.POLITICA_MEJOR_BENEFICIO,
        )
        self.assertTrue(desglose["calculado"])
        self.assertEqual(desglose["porcentaje"], Decimal("10.00"))
        self.variante.refresh_from_db()
        self.assertEqual(self.variante.stock, stock_inicial)


class CondicionComercialVistasYPermisosTests(TestCase):
    def setUp(self):
        self.usuario_mayo, self.cliente_mayo = _crear_cliente_mayorista(
            "mayo_vista", nit="901555333"
        )
        self.url_ficha = reverse(
            "mayoristas:cliente_detalle", kwargs={"pk": self.cliente_mayo.pk}
        )
        self.url_guardar = reverse(
            "mayoristas:cliente_condicion_guardar",
            kwargs={"pk": self.cliente_mayo.pk},
        )

    def test_solo_view_clientemayorista_no_ve_ni_edita_condiciones(self):
        lector_clientes = _crear_usuario(
            "lector_cli",
            permisos=("mayoristas.view_clientemayorista",),
        )
        self.client.force_login(lector_clientes)

        resp_get = self.client.get(self.url_ficha)
        self.assertEqual(resp_get.status_code, 200)
        self.assertNotContains(resp_get, 'id="condiciones-comerciales"')
        self.assertNotContains(resp_get, self.url_guardar)

        resp_post = self.client.post(
            self.url_guardar,
            {"porcentaje_descuento": "12.00", "activa": "on"},
        )
        self.assertEqual(resp_post.status_code, 403)
        self.assertEqual(CondicionComercialMayorista.objects.count(), 0)

    def test_view_condicion_ve_solo_lectura_y_no_puede_escribir(self):
        CondicionComercialMayorista.objects.create(
            cliente=self.cliente_mayo,
            porcentaje_descuento=None,
            activa=True,
        )
        lector_cond = _crear_usuario(
            "lector_cond",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.view_condicioncomercialmayorista",
            ),
        )
        self.client.force_login(lector_cond)

        resp_get = self.client.get(self.url_ficha)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, 'id="condiciones-comerciales"')
        self.assertContains(resp_get, "Sin descuento definido")
        self.assertContains(resp_get, "pendiente de confirmación comercial")
        self.assertNotContains(resp_get, self.url_guardar)

        resp_post = self.client.post(
            self.url_guardar,
            {"porcentaje_descuento": "12.00", "activa": "on"},
        )
        self.assertEqual(resp_post.status_code, 403)

    def test_permiso_add_crea_pero_no_modifica_existente(self):
        creador = _crear_usuario(
            "creador_cond",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.add_condicioncomercialmayorista",
            ),
        )
        self.client.force_login(creador)

        # Primera creación permitida
        resp_crear = self.client.post(
            self.url_guardar,
            {
                "porcentaje_descuento": "8.50",
                "cantidad_minima": "12",
                "notas": "Acuerdo inicial",
                "activa": "on",
            },
        )
        self.assertRedirects(resp_crear, self.url_ficha)
        condicion = CondicionComercialMayorista.objects.get(cliente=self.cliente_mayo)
        self.assertEqual(condicion.porcentaje_descuento, Decimal("8.50"))
        self.assertEqual(condicion.cantidad_minima, 12)
        self.assertEqual(condicion.actualizado_por, creador)

        # Segunda modificación rechazada sin change_condicioncomercialmayorista
        resp_mod = self.client.post(
            self.url_guardar,
            {"porcentaje_descuento": "15.00", "activa": "on"},
        )
        self.assertEqual(resp_mod.status_code, 403)
        condicion.refresh_from_db()
        self.assertEqual(condicion.porcentaje_descuento, Decimal("8.50"))

    def test_permiso_change_crea_actualiza_valida_y_rechaza_get_y_sin_csrf(self):
        editor = _crear_usuario(
            "editor_cond",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.change_condicioncomercialmayorista",
            ),
        )
        self.client.force_login(editor)

        # GET devuelve 405
        resp_get = self.client.get(self.url_guardar)
        self.assertEqual(resp_get.status_code, 405)

        # Fechas invertidas devuelve 400 y no persiste
        resp_invalido = self.client.post(
            self.url_guardar,
            {
                "porcentaje_descuento": "10.00",
                "vigente_desde": "2026-10-20",
                "vigente_hasta": "2026-10-01",
                "activa": "on",
            },
        )
        self.assertEqual(resp_invalido.status_code, 400)
        self.assertEqual(CondicionComercialMayorista.objects.count(), 0)

        # POST válido crea con trazabilidad de responsable
        resp_ok = self.client.post(
            self.url_guardar,
            {
                "porcentaje_descuento": "14.25",
                "cantidad_minima": "5",
                "vigente_desde": "2026-01-01",
                "vigente_hasta": "2026-12-31",
                "notas": "Tarifa anual",
                "activa": "on",
            },
        )
        self.assertRedirects(resp_ok, self.url_ficha)
        condicion = CondicionComercialMayorista.objects.get(cliente=self.cliente_mayo)
        self.assertEqual(condicion.porcentaje_descuento, Decimal("14.25"))
        self.assertEqual(condicion.actualizado_por, editor)

        # POST sin token CSRF devuelve 403
        cliente_csrf = Client(enforce_csrf_checks=True)
        cliente_csrf.force_login(editor)
        resp_sin_csrf = cliente_csrf.post(
            self.url_guardar,
            {"porcentaje_descuento": "20.00", "activa": "on"},
        )
        self.assertEqual(resp_sin_csrf.status_code, 403)
        condicion.refresh_from_db()
        self.assertEqual(condicion.porcentaje_descuento, Decimal("14.25"))

    def test_anonimo_redirige_a_login(self):
        resp = self.client.post(self.url_guardar, {"porcentaje_descuento": "10.00"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp["Location"].lower())

    def test_detalle_producto_integra_condicion_segun_politica(self):
        coleccion = Coleccion.objects.create(nombre="Dorado")
        talla = Talla.objects.create(talla_us=Decimal("6.0"))
        material = Material.objects.create(nombre="Oro 18K")
        producto = Producto.objects.create(
            codigo="PR-DET",
            nombre="Aretes Sol",
            coleccion=coleccion,
            precio=Decimal("200000.00"),
            activo=True,
        )
        variante = VarianteProducto.objects.create(
            producto=producto,
            talla=talla,
            material=material,
            sku="SOL-6",
            stock=10,
            precio_adicional=Decimal("0.00"),
            activa=True,
        )
        TramoPrecioReferencia.objects.create(
            nombre="General",
            cantidad_minima=10,
            cantidad_maxima=29,
            porcentaje=Decimal("8.00"),
            activo=True,
        )
        CondicionComercialMayorista.objects.create(
            cliente=self.cliente_mayo,
            porcentaje_descuento=Decimal("15.00"),
            activa=True,
        )

        self.client.force_login(self.usuario_mayo)
        url = reverse("mayoristas:producto_mayorista", kwargs={"pk": producto.pk})

        # Política por defecto (PENDIENTE_APROBACION): conserva tramo global (8 %).
        resp_default = self.client.get(
            url, {"variante": variante.pk, "cantidad": 10}
        )
        self.assertEqual(resp_default.status_code, 200)
        self.assertEqual(resp_default.context["desglose"]["porcentaje"], Decimal("8.00"))

        # Cuando negocio apruebe MEJOR_BENEFICIO: aplica el 15 % individual.
        with override_settings(
            MAYORISTAS_POLITICA_PRECEDENCIA=servicios.POLITICA_MEJOR_BENEFICIO
        ):
            resp_mejor = self.client.get(
                url, {"variante": variante.pk, "cantidad": 10}
            )
        self.assertEqual(resp_mejor.status_code, 200)
        self.assertEqual(resp_mejor.context["desglose"]["porcentaje"], Decimal("15.00"))
        self.assertEqual(
            resp_mejor.context["desglose"]["precio_unitario"], Decimal("170000.00")
        )
        self.assertEqual(
            resp_mejor.context["desglose"]["origen_descuento"],
            servicios.ORIGEN_INDIVIDUAL,
        )
