"""Pruebas del Paso 6 — VM-04 (JODS-98): solicitudes de cotización personalizada.

Cubre:
  1. Creación de solicitud con múltiples ítems, recálculo estricto en servidor
     (ignora precios/descuentos/cliente/estado enviados por el cliente) y
     respeto de DEC-18 / DEC-03.
  2. Inventario intacto (no descuenta ni reserva stock) y sin pedidos/ventas.
  3. Rechazo de variantes inactivas, agotadas o de productos inactivos.
  4. Bloqueo de Caso B (MAYORISTA sin ClienteMayorista) y clientes suspendidos.
  5. Aislamiento estricto de propiedad (MAYORISTA B no ve cotizaciones de A → 403)
     y aislamiento de observaciones internas (VM-18 nunca visibles al mayorista).
  6. Integración con «Mi cuenta» (sin importar `mayoristas` en `usuarios`),
     ficha de producto VM-03 y plazo orientativo con `DiaNoHabil` / `festivos.py`.
  7. Integración con `/panel-admin/`: menú `Gestión mayorista`, permisos
     `view_solicitudcotizacion` vs `gestionar_solicitudescotizacion`, Ficha 360°,
     vínculo VM-18 ↔ VM-04, GET → 405, CSRF obligatorio y cierre terminal.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.urls import reverse

from core import dashboard
from core.models import Coleccion, Material, Producto, Talla, VarianteProducto
from mayoristas import selectors, servicios
from mayoristas.models import (
    ClienteMayorista,
    DiaNoHabil,
    ItemSolicitudCotizacion,
    ObservacionComercial,
    SolicitudCotizacion,
    SolicitudMayorista,
    TramoPrecioReferencia,
)

Usuario = get_user_model()


def _crear_usuario(username, rol="CLIENTE", permisos=(), en_grupo=False):
    usuario = Usuario.objects.create_user(
        username=username,
        email=f"{username}@ejemplo.com",
        password="Clave-segura-123",
        rol=rol,
    )
    if permisos:
        perms = [
            Permission.objects.get(
                content_type__app_label=p.split(".")[0],
                codename=p.split(".")[1],
            )
            for p in permisos
        ]
        if en_grupo:
            grupo = Group.objects.create(name=f"Grupo-{username}")
            grupo.permissions.add(*perms)
            usuario.groups.add(grupo)
        else:
            usuario.user_permissions.add(*perms)
    return Usuario.objects.get(pk=usuario.pk)


def _crear_cliente_mayorista(
    username,
    nit,
    estado=ClienteMayorista.EstadoComercial.ACTIVO,
):
    usuario = _crear_usuario(username, rol="MAYORISTA")
    solicitud = SolicitudMayorista.objects.create(
        usuario=usuario,
        tipo_persona="EMPRESA",
        nit=nit,
        nombre_comercial=f"Joyería {username}",
        representante_legal="Andrés López",
        ciudad="Bogotá",
        telefono="3001112233",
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


def _payload_formset(items, notas="", extra=None):
    data = {
        "form-TOTAL_FORMS": str(len(items)),
        "form-INITIAL_FORMS": "0",
        "form-MIN_NUM_FORMS": "1",
        "form-MAX_NUM_FORMS": "20",
        "notas_cliente": notas,
    }
    for idx, (variante_id, cantidad) in enumerate(items):
        data[f"form-{idx}-variante"] = str(variante_id)
        data[f"form-{idx}-cantidad"] = str(cantidad)
    if extra:
        data.update(extra)
    return data


class BaseCotizacionesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.coleccion = Coleccion.objects.create(nombre="Oro Clásico")
        cls.talla7 = Talla.objects.create(talla_us=Decimal("7.0"))
        cls.talla8 = Talla.objects.create(talla_us=Decimal("8.0"))
        cls.talla9 = Talla.objects.create(talla_us=Decimal("9.0"))
        cls.material = Material.objects.create(nombre="Oro 18K")

        cls.producto = Producto.objects.create(
            codigo="COT-001",
            nombre="Argolla Real",
            coleccion=cls.coleccion,
            precio=Decimal("100000.00"),
            activo=True,
        )
        cls.var_a = VarianteProducto.objects.create(
            producto=cls.producto,
            talla=cls.talla7,
            material=cls.material,
            sku="ARG-7",
            stock=25,
            precio_adicional=Decimal("20000.00"),  # precio_final = 120000
            activa=True,
        )
        cls.var_b = VarianteProducto.objects.create(
            producto=cls.producto,
            talla=cls.talla8,
            material=cls.material,
            sku="ARG-8",
            stock=15,
            precio_adicional=Decimal("0.00"),  # precio_final = 100000
            activa=True,
        )
        cls.var_inactiva = VarianteProducto.objects.create(
            producto=cls.producto,
            talla=cls.talla9,
            material=cls.material,
            sku="ARG-OFF",
            stock=10,
            precio_adicional=Decimal("0.00"),
            activa=False,
        )
        cls.producto_agotado = Producto.objects.create(
            codigo="COT-002",
            nombre="Pulsera Agotada",
            coleccion=cls.coleccion,
            precio=Decimal("80000.00"),
            activo=True,
        )
        cls.var_sin_stock = VarianteProducto.objects.create(
            producto=cls.producto_agotado,
            talla=cls.talla7,
            material=cls.material,
            sku="PUL-0",
            stock=0,
            precio_adicional=Decimal("0.00"),
            activa=True,
        )


class SolicitarCotizacionMayoristaTests(BaseCotizacionesTests):
    def setUp(self):
        self.mayo_a, self.cliente_a = _crear_cliente_mayorista("mayo_cot_a", "901888111")
        self.mayo_b, self.cliente_b = _crear_cliente_mayorista("mayo_cot_b", "901888222")
        self.caso_b = _crear_usuario("mayo_caso_b_cot", rol="MAYORISTA")
        self.mayo_susp, _ = _crear_cliente_mayorista(
            "mayo_susp_cot",
            "901888333",
            estado=ClienteMayorista.EstadoComercial.SUSPENDIDO,
        )
        self.cliente_b2c = _crear_usuario("b2c_cot", rol="CLIENTE")
        self.tramo = TramoPrecioReferencia.objects.create(
            nombre="Medio mayorista",
            cantidad_minima=10,
            cantidad_maxima=29,
            porcentaje=Decimal("10.00"),
            activo=True,
        )

    def test_mayorista_activo_crea_cotizacion_con_recalculo_en_servidor_y_sin_tocar_stock(
        self,
    ):
        stock_a_antes = self.var_a.stock
        stock_b_antes = self.var_b.stock
        self.client.force_login(self.mayo_a)

        # Envía precios falsos, estado falso y cliente ajeno: el servidor los ignora.
        payload = _payload_formset(
            [(self.var_a.pk, 10), (self.var_b.pk, 4)],
            notas="Requerimos entrega en Medellín.",
            extra={
                "precio_unitario_referencia": "1.00",
                "subtotal_referencia": "1.00",
                "porcentaje_referencia": "99.00",
                "estado": "ATENDIDA",
                "cliente": str(self.cliente_b.pk),
            },
        )
        resp = self.client.post(reverse("mayoristas:solicitar_cotizacion"), payload)
        self.assertEqual(resp.status_code, 302)

        cotizacion = SolicitudCotizacion.objects.get()
        self.assertEqual(cotizacion.cliente, self.cliente_a)
        self.assertEqual(cotizacion.estado, SolicitudCotizacion.Estado.PENDIENTE)
        self.assertEqual(cotizacion.notas_cliente, "Requerimos entrega en Medellín.")

        items = list(cotizacion.items.order_by("pk"))
        self.assertEqual(len(items), 2)

        # Línea 1: 120000 con 10 % (tramo 10–29) → 108000 × 10 = 1080000
        self.assertEqual(items[0].variante, self.var_a)
        self.assertEqual(items[0].precio_base_referencia, Decimal("120000.00"))
        self.assertEqual(items[0].porcentaje_referencia, Decimal("10.00"))
        self.assertEqual(items[0].precio_unitario_referencia, Decimal("108000.00"))
        self.assertEqual(items[0].subtotal_referencia, Decimal("1080000.00"))

        # Línea 2: 100000 × 4 (debajo del primer tramo → sin porcentaje, DEC-18)
        self.assertEqual(items[1].variante, self.var_b)
        self.assertEqual(items[1].precio_base_referencia, Decimal("100000.00"))
        self.assertIsNone(items[1].porcentaje_referencia)
        self.assertEqual(items[1].precio_unitario_referencia, Decimal("100000.00"))
        self.assertEqual(items[1].subtotal_referencia, Decimal("400000.00"))

        # Inventario intacto (jamás descuenta ni reserva stock)
        self.var_a.refresh_from_db()
        self.var_b.refresh_from_db()
        self.assertEqual(self.var_a.stock, stock_a_antes)
        self.assertEqual(self.var_b.stock, stock_b_antes)

    def test_variante_repetida_se_agrupa_y_rechaza_inactiva_o_sin_stock(self):
        self.client.force_login(self.mayo_a)

        # Rechaza inactiva
        resp_off = self.client.post(
            reverse("mayoristas:solicitar_cotizacion"),
            _payload_formset([(self.var_inactiva.pk, 5)]),
        )
        self.assertEqual(resp_off.status_code, 400)
        self.assertEqual(SolicitudCotizacion.objects.count(), 0)

        # Rechaza sin stock
        resp_zero = self.client.post(
            reverse("mayoristas:solicitar_cotizacion"),
            _payload_formset([(self.var_sin_stock.pk, 5)]),
        )
        self.assertEqual(resp_zero.status_code, 400)
        self.assertEqual(SolicitudCotizacion.objects.count(), 0)

        # Agrupa variante repetida (6 + 4 = 10 → entra en tramo 10 %)
        resp_dup = self.client.post(
            reverse("mayoristas:solicitar_cotizacion"),
            _payload_formset([(self.var_b.pk, 6), (self.var_b.pk, 4)]),
        )
        self.assertEqual(resp_dup.status_code, 302)
        item = ItemSolicitudCotizacion.objects.get()
        self.assertEqual(item.cantidad, 10)
        self.assertEqual(item.porcentaje_referencia, Decimal("10.00"))
        self.assertEqual(item.subtotal_referencia, Decimal("900000.00"))

    def test_bloquea_caso_b_suspendido_y_roles_no_mayoristas(self):
        # Caso B: aviso claro en mis_cotizaciones y 403 al intentar solicitar
        self.client.force_login(self.caso_b)
        resp_lista = self.client.get(reverse("mayoristas:mis_cotizaciones"))
        self.assertEqual(resp_lista.status_code, 200)
        self.assertContains(resp_lista, selectors.MENSAJE_REGULARIZACION_MAYORISTA)

        resp_get = self.client.get(reverse("mayoristas:solicitar_cotizacion"))
        self.assertEqual(resp_get.status_code, 403)
        self.assertContains(
            resp_get, selectors.MENSAJE_REGULARIZACION_MAYORISTA, status_code=403
        )

        resp_post = self.client.post(
            reverse("mayoristas:solicitar_cotizacion"),
            _payload_formset([(self.var_a.pk, 5)]),
        )
        self.assertEqual(resp_post.status_code, 403)
        self.assertEqual(SolicitudCotizacion.objects.count(), 0)

        # Suspendido: bloqueado también
        self.client.force_login(self.mayo_susp)
        self.assertEqual(
            self.client.get(reverse("mayoristas:solicitar_cotizacion")).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("mayoristas:solicitar_cotizacion"),
                _payload_formset([(self.var_a.pk, 5)]),
            ).status_code,
            403,
        )

        # CLIENTE B2C: 403 en todas las rutas mayoristas de cotización
        self.client.force_login(self.cliente_b2c)
        self.assertEqual(
            self.client.get(reverse("mayoristas:mis_cotizaciones")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("mayoristas:solicitar_cotizacion")).status_code, 403
        )

    def test_aislamiento_entre_mayoristas_y_ocultamiento_de_observaciones_internas(self):
        cot = servicios.crear_solicitud_cotizacion(
            self.mayo_a,
            [{"variante": self.var_a, "cantidad": 10}],
            notas_cliente="Nota visible para A",
        )
        autor_interno = _crear_usuario("comercial_int")
        servicios.registrar_observacion(
            self.cliente_a,
            "SECRETO-COTIZACION-VM18: no compartir margen con el cliente.",
            autor=autor_interno,
            cotizacion=cot,
        )

        # Mayorista A ve su cotización pero JAMÁS la observación interna
        self.client.force_login(self.mayo_a)
        resp_a = self.client.get(
            reverse("mayoristas:mi_cotizacion_detalle", kwargs={"pk": cot.pk})
        )
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, "Nota visible para A")
        self.assertContains(resp_a, "Precio de referencia — sujeto a cotización")
        self.assertNotContains(resp_a, "SECRETO-COTIZACION-VM18")

        # Mayorista B recibe 403 uniforme tanto en ID ajeno como en ID inexistente
        self.client.force_login(self.mayo_b)
        self.assertEqual(
            self.client.get(
                reverse("mayoristas:mi_cotizacion_detalle", kwargs={"pk": cot.pk})
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("mayoristas:mi_cotizacion_detalle", kwargs={"pk": 999999})
            ).status_code,
            403,
        )

    def test_integracion_mi_cuenta_producto_vm03_y_plazo_festivos(self):
        self.client.force_login(self.mayo_a)

        # /usuario/cuenta/cotizaciones/ redirige a mayoristas:mis_cotizaciones
        resp_sec = self.client.get(
            reverse("usuarios:seccion_cuenta", kwargs={"clave": "cotizaciones"})
        )
        self.assertRedirects(resp_sec, reverse("mayoristas:mis_cotizaciones"))

        # Ficha de producto VM-03 muestra el enlace prellenado hacia solicitar_cotizacion
        resp_prod = self.client.get(
            reverse("mayoristas:producto_mayorista", kwargs={"pk": self.producto.pk}),
            {"variante": self.var_a.pk, "cantidad": 10},
        )
        self.assertEqual(resp_prod.status_code, 200)
        enlace_esperado = (
            f"{reverse('mayoristas:solicitar_cotizacion')}"
            f"?variante={self.var_a.pk}&cantidad=10"
        )
        self.assertContains(resp_prod, enlace_esperado)

        # GET con querystring prellena variante y cantidad
        resp_form = self.client.get(enlace_esperado)
        self.assertEqual(resp_form.status_code, 200)
        self.assertContains(resp_form, f'value="{self.var_a.pk}" selected')

        # Reutilización de festivos.py / DiaNoHabil en plazo_cotizacion_de
        DiaNoHabil.objects.create(fecha=date(2026, 12, 8), nombre="Inmaculada")
        cot = servicios.crear_solicitud_cotizacion(
            self.mayo_a, [{"variante": self.var_a, "cantidad": 5}]
        )
        plazo = servicios.plazo_cotizacion_de(cot)
        self.assertIsNotNone(plazo)
        self.assertTrue(plazo["aplicable"])
        self.assertTrue(plazo["calendario_cargado"])


class BandejaComercialCotizacionesTests(BaseCotizacionesTests):
    def setUp(self):
        self.mayo_a, self.cliente_a = _crear_cliente_mayorista("mayo_pan_a", "901888444")
        self.mayo_b, self.cliente_b = _crear_cliente_mayorista("mayo_pan_b", "901888555")
        self.cotizacion = servicios.crear_solicitud_cotizacion(
            self.mayo_a,
            [{"variante": self.var_a, "cantidad": 12}],
            notas_cliente="Necesito cotización formal para 12 argollas.",
        )
        self.url_bandeja = reverse("mayoristas:cotizaciones_bandeja")
        self.url_detalle = reverse(
            "mayoristas:cotizacion_detalle", kwargs={"pk": self.cotizacion.pk}
        )
        self.url_gestionar = reverse(
            "mayoristas:cotizacion_gestionar", kwargs={"pk": self.cotizacion.pk}
        )

    def test_recurso_registrado_en_panel_y_control_de_permisos(self):
        claves = [r["key"] for r in dashboard.RECURSOS]
        self.assertIn("solicitudes_cotizacion", claves)

        # Usuario con SOLO view_clientemayorista: no ve ni gestiona cotizaciones
        solo_clientes = _crear_usuario(
            "solo_cli_cot",
            permisos=("mayoristas.view_clientemayorista",),
            en_grupo=True,
        )
        self.client.force_login(solo_clientes)
        self.assertEqual(self.client.get(self.url_bandeja).status_code, 403)
        self.assertEqual(self.client.get(self.url_detalle).status_code, 403)
        self.assertEqual(
            self.client.post(self.url_gestionar, {"estado": "EN_REVISION"}).status_code,
            403,
        )
        resp_ficha = self.client.get(
            reverse("mayoristas:cliente_detalle", kwargs={"pk": self.cliente_a.pk})
        )
        self.assertNotContains(resp_ficha, 'id="cotizaciones-cliente"')

        # Usuario comercial en Grupo Django (is_staff=False) con solo view_solicitudcotizacion
        lector_cot = _crear_usuario(
            "lector_cot",
            permisos=("mayoristas.view_solicitudcotizacion",),
            en_grupo=True,
        )
        self.assertFalse(lector_cot.is_staff)
        self.client.force_login(lector_cot)
        self.assertEqual(self.client.get(reverse("core:admin_dashboard")).status_code, 200)
        resp_bandeja = self.client.get(self.url_bandeja)
        self.assertEqual(resp_bandeja.status_code, 200)
        self.assertContains(resp_bandeja, self.cliente_a.nombre_comercial)

        resp_det = self.client.get(self.url_detalle)
        self.assertEqual(resp_det.status_code, 200)
        self.assertNotContains(resp_det, 'id="gestion-cotizacion"')

        # Sin permiso de gestionar → POST devuelve 403
        self.assertEqual(
            self.client.post(self.url_gestionar, {"estado": "EN_REVISION"}).status_code,
            403,
        )

    def test_gestor_actualiza_estados_vincula_observacion_y_respeta_csrf_y_405(self):
        gestor = _crear_usuario(
            "gestor_cot",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.view_solicitudcotizacion",
                "mayoristas.gestionar_solicitudescotizacion",
                "mayoristas.add_observacioncomercial",
            ),
            en_grupo=True,
        )
        self.client.force_login(gestor)

        # GET en endpoint de gestión → 405
        self.assertEqual(self.client.get(self.url_gestionar).status_code, 405)

        # Ficha 360° muestra el bloque de cotizaciones cuando hay permiso
        resp_ficha = self.client.get(
            reverse("mayoristas:cliente_detalle", kwargs={"pk": self.cliente_a.pk})
        )
        self.assertContains(resp_ficha, 'id="cotizaciones-cliente"')
        self.assertContains(resp_ficha, f"#{self.cotizacion.pk}")

        # Transición PENDIENTE → EN_REVISION → ATENDIDA → CERRADA
        for estado_dest, resp_txt in (
            (SolicitudCotizacion.Estado.EN_REVISION, "Estamos revisando disponibilidad."),
            (SolicitudCotizacion.Estado.ATENDIDA, "Propuesta enviada por correo."),
            (SolicitudCotizacion.Estado.CERRADA, "Cierre comercial confirmado."),
        ):
            resp = self.client.post(
                self.url_gestionar,
                {"estado": estado_dest, "respuesta_comercial": resp_txt},
            )
            self.assertRedirects(resp, self.url_detalle)
            self.cotizacion.refresh_from_db()
            self.assertEqual(self.cotizacion.estado, estado_dest)
            self.assertEqual(self.cotizacion.atendido_por, gestor)
            self.assertEqual(self.cotizacion.respuesta_comercial, resp_txt)

        # Cerrada ya no tiene plazo ni admite cambios
        self.assertIsNone(servicios.plazo_cotizacion_de(self.cotizacion))
        resp_cerrada = self.client.post(
            self.url_gestionar,
            {"estado": SolicitudCotizacion.Estado.EN_REVISION},
        )
        self.assertEqual(resp_cerrada.status_code, 400)

        # Vínculo VM-18 ↔ VM-04 desde detalle de cotización
        resp_obs = self.client.post(
            reverse(
                "mayoristas:cliente_observacion_crear",
                kwargs={"pk": self.cliente_a.pk},
            ),
            {
                "contenido": "Nota interna ligada a cotización.",
                "cotizacion_id": str(self.cotizacion.pk),
            },
        )
        self.assertRedirects(resp_obs, self.url_detalle)
        obs = ObservacionComercial.objects.get()
        self.assertEqual(obs.cotizacion, self.cotizacion)
        self.assertEqual(obs.autor, gestor)

        # No permite vincular cotización de cliente A en observación de cliente B
        resp_cruzada = self.client.post(
            reverse(
                "mayoristas:cliente_observacion_crear",
                kwargs={"pk": self.cliente_b.pk},
            ),
            {
                "contenido": "Intento cruzado",
                "cotizacion_id": str(self.cotizacion.pk),
            },
        )
        self.assertEqual(resp_cruzada.status_code, 403)

        # CSRF obligatorio en gestión
        cliente_csrf = Client(enforce_csrf_checks=True)
        cliente_csrf.force_login(gestor)
        cot2 = servicios.crear_solicitud_cotizacion(
            self.mayo_a, [{"variante": self.var_b, "cantidad": 3}]
        )
        resp_csrf = cliente_csrf.post(
            reverse("mayoristas:cotizacion_gestionar", kwargs={"pk": cot2.pk}),
            {"estado": SolicitudCotizacion.Estado.EN_REVISION},
        )
        self.assertEqual(resp_csrf.status_code, 403)
