"""Pruebas del Paso 5 — VM-18 (JODS-112): observaciones comerciales internas.

Cubre:
  1. Modelo `ObservacionComercial`, restricción en BD y servicio `registrar_observacion`.
  2. Validación de contenido vacío / espacios y límite de longitud.
  3. Asignación obligatoria del autor desde el backend (ignora `autor` en POST).
  4. Orden cronológico inverso y ausencia de borrado ordinario en el panel.
  5. Permisos granulares:
     - Solo `view_clientemayorista`: no ve ni crea observaciones (POST → 403).
     - `view_observacioncomercial`: lectura sin formulario (POST → 403).
     - `add_observacioncomercial`: registra por POST con CSRF; GET → 405.
     - `MAYORISTA`: jamás ve observaciones internas en sus pantallas ni accede a la ficha/POST (403).
  6. Escape seguro en plantilla (protección contra XSS).
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from mayoristas import selectors, servicios
from mayoristas.models import (
    MAX_LONGITUD_OBSERVACION,
    ClienteMayorista,
    ObservacionComercial,
    SolicitudMayorista,
)

Usuario = get_user_model()


def _crear_usuario(username, rol="CLIENTE", permisos=()):
    usuario = Usuario.objects.create_user(
        username=username,
        email=f"{username}@ejemplo.com",
        password="Clave-segura-123",
        rol=rol,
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


def _crear_cliente_mayorista(username="mayo_vm18", nit="901777111"):
    usuario = _crear_usuario(username, rol="MAYORISTA")
    solicitud = SolicitudMayorista.objects.create(
        usuario=usuario,
        tipo_persona="EMPRESA",
        nit=nit,
        nombre_comercial=f"Joyería {username}",
        representante_legal="Camila Torres",
        ciudad="Cali",
        telefono="3015551212",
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
        estado_comercial=ClienteMayorista.EstadoComercial.ACTIVO,
    )
    return usuario, cliente


class ObservacionComercialModeloYServicioTests(TestCase):
    def setUp(self):
        _, self.cliente = _crear_cliente_mayorista()
        self.comercial = _crear_usuario(
            "asesor_obs",
            permisos=("mayoristas.add_observacioncomercial",),
        )

    def test_registrar_observacion_persiste_autor_y_orden_cronologico(self):
        obs1 = servicios.registrar_observacion(
            self.cliente,
            "  Primera llamada de seguimiento comercial.  ",
            autor=self.comercial,
        )
        obs2 = servicios.registrar_observacion(
            self.cliente,
            "Segunda reunión: solicita catálogo de argollas 18K.",
            autor=self.comercial,
        )

        self.assertEqual(obs1.contenido, "Primera llamada de seguimiento comercial.")
        self.assertEqual(obs1.autor, self.comercial)
        self.assertIsNotNone(obs1.creado_en)

        lista = list(selectors.observaciones_de_cliente(self.cliente))
        self.assertEqual([o.pk for o in lista], [obs2.pk, obs1.pk])

    def test_rechaza_contenido_vacio_o_exceso_de_longitud(self):
        with self.assertRaises(ValidationError):
            servicios.registrar_observacion(
                self.cliente, "    ", autor=self.comercial
            )

        texto_largo = "A" * (MAX_LONGITUD_OBSERVACION + 1)
        with self.assertRaises(ValidationError):
            servicios.registrar_observacion(
                self.cliente, texto_largo, autor=self.comercial
            )

        # Restricción de BD también rechaza cadena vacía directa.
        with self.assertRaises(IntegrityError), transaction.atomic():
            ObservacionComercial.objects.create(
                cliente=self.cliente, autor=self.comercial, contenido=""
            )

    def test_rechaza_cliente_o_autor_invalidos(self):
        with self.assertRaises(ValidationError):
            servicios.registrar_observacion(None, "Nota válida", autor=self.comercial)
        with self.assertRaises(ValidationError):
            servicios.registrar_observacion(self.cliente, "Nota válida", autor=None)


class ObservacionComercialVistasYSeguridadTests(TestCase):
    def setUp(self):
        self.usuario_mayo, self.cliente_mayo = _crear_cliente_mayorista(
            "mayo_obs_sec", nit="901777222"
        )
        self.autor_existente = _crear_usuario("autor_interno")
        self.obs_secreta = servicios.registrar_observacion(
            self.cliente_mayo,
            "SECRETO-INTERNO-VM18: cliente con margen sensible en oro 18K.",
            autor=self.autor_existente,
        )
        self.url_ficha = reverse(
            "mayoristas:cliente_detalle", kwargs={"pk": self.cliente_mayo.pk}
        )
        self.url_crear = reverse(
            "mayoristas:cliente_observacion_crear",
            kwargs={"pk": self.cliente_mayo.pk},
        )

    def test_solo_view_clientemayorista_no_ve_ni_registra_observaciones(self):
        lector = _crear_usuario(
            "lector_solo_cli",
            permisos=("mayoristas.view_clientemayorista",),
        )
        self.client.force_login(lector)

        resp_get = self.client.get(self.url_ficha)
        self.assertEqual(resp_get.status_code, 200)
        self.assertNotContains(resp_get, 'id="observaciones-comerciales"')
        self.assertNotContains(resp_get, "SECRETO-INTERNO-VM18")
        self.assertNotContains(resp_get, self.url_crear)

        resp_post = self.client.post(
            self.url_crear, {"contenido": "Intento sin permiso"}
        )
        self.assertEqual(resp_post.status_code, 403)
        self.assertEqual(ObservacionComercial.objects.count(), 1)

    def test_view_observacion_solo_lectura_y_sin_formulario_ni_borrado(self):
        lector_obs = _crear_usuario(
            "lector_obs",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.view_observacioncomercial",
            ),
        )
        self.client.force_login(lector_obs)

        resp_get = self.client.get(self.url_ficha)
        self.assertEqual(resp_get.status_code, 200)
        self.assertContains(resp_get, 'id="observaciones-comerciales"')
        self.assertContains(resp_get, "SECRETO-INTERNO-VM18")
        self.assertNotContains(resp_get, self.url_crear)
        self.assertNotContains(resp_get, "Eliminar observación")

        resp_post = self.client.post(
            self.url_crear, {"contenido": "No debo poder crear"}
        )
        self.assertEqual(resp_post.status_code, 403)

    def test_add_observacion_registra_asigna_autor_backend_valida_csrf_y_rechaza_get(
        self,
    ):
        comercial = _crear_usuario(
            "comercial_obs",
            permisos=(
                "mayoristas.view_clientemayorista",
                "mayoristas.add_observacioncomercial",
            ),
        )
        otro_usuario = _crear_usuario("suplantado")
        self.client.force_login(comercial)

        # GET devuelve 405
        self.assertEqual(self.client.get(self.url_crear).status_code, 405)

        # Contenido vacío devuelve 400
        resp_vacio = self.client.post(self.url_crear, {"contenido": "   "})
        self.assertEqual(resp_vacio.status_code, 400)
        self.assertEqual(ObservacionComercial.objects.count(), 1)

        # POST válido ignora intento de suplantación de `autor` y escapa HTML/XSS
        payload_xss = '<script>alert("xss")</script> Seguimiento confirmado.'
        resp_ok = self.client.post(
            self.url_crear,
            {
                "contenido": payload_xss,
                "autor": otro_usuario.pk,
            },
        )
        self.assertRedirects(resp_ok, self.url_ficha)
        nueva = ObservacionComercial.objects.order_by("-pk").first()
        self.assertEqual(nueva.autor, comercial)
        self.assertNotEqual(nueva.autor, otro_usuario)

        # Verifica renderizado escapado (sin ejecutar <script>)
        resp_ficha = self.client.get(self.url_ficha)
        self.assertNotContains(resp_ficha, "<script>alert")
        self.assertContains(resp_ficha, "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;")

        # CSRF obligatorio
        cliente_csrf = Client(enforce_csrf_checks=True)
        cliente_csrf.force_login(comercial)
        resp_sin_csrf = cliente_csrf.post(
            self.url_crear, {"contenido": "Sin CSRF"}
        )
        self.assertEqual(resp_sin_csrf.status_code, 403)

    def test_mayorista_nunca_ve_observaciones_internas_ni_accede_a_rutas_internas(self):
        self.client.force_login(self.usuario_mayo)

        for nombre_url in (
            "mayoristas:mi_empresa",
            "mayoristas:mi_solicitud",
            "mayoristas:catalogo",
        ):
            resp = self.client.get(reverse(nombre_url))
            self.assertEqual(resp.status_code, 200)
            self.assertNotContains(resp, "SECRETO-INTERNO-VM18")

        self.assertEqual(self.client.get(self.url_ficha).status_code, 403)
        self.assertEqual(
            self.client.post(self.url_crear, {"contenido": "Intento cliente"}).status_code,
            403,
        )

    def test_anonimo_redirige_a_login(self):
        resp = self.client.post(self.url_crear, {"contenido": "Anónimo"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login", resp["Location"].lower())
