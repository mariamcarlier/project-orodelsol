"""Pruebas del Paso 3: integración de «Mi cuenta» y `MiEmpresaMayoristaView`."""

import inspect

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from mayoristas import selectors, servicios
from mayoristas.models import ClienteMayorista
from usuarios import secciones as usuarios_secciones
from usuarios import views as usuarios_views

Usuario = get_user_model()

DATOS_EMPRESA_A = {
    "tipo_persona": "EMPRESA",
    "nit": "900.777.888-1",
    "nombre_comercial": "Joyería Estrella Dorada",
    "representante_legal": "Camila Soto",
    "ciudad": "Bogotá",
    "telefono": "3007778899",
    "correo": "estrella@ejemplo.com",
    "canal_venta": "Tienda física",
    "referido": "",
}

DATOS_EMPRESA_B = {
    "tipo_persona": "EMPRESA",
    "nit": "900.999.111-2",
    "nombre_comercial": "Distribuidora Brillo Real",
    "representante_legal": "Mateo Díaz",
    "ciudad": "Cali",
    "telefono": "3119991122",
    "correo": "brillo@ejemplo.com",
    "canal_venta": "Showroom",
    "referido": "",
}


def crear_usuario(nombre, **extra):
    return Usuario.objects.create_user(
        username=nombre,
        email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123",
        **extra,
    )


def crear_mayorista_aprobado(nombre, datos):
    usuario = crear_usuario(nombre)
    revisor = crear_usuario(f"rev_{nombre}", is_superuser=True, is_staff=True)
    solicitud = servicios.registrar_solicitud(usuario, datos)
    servicios.aprobar_solicitud(solicitud, revisor=revisor)
    usuario.refresh_from_db()
    return usuario, ClienteMayorista.objects.get(usuario=usuario)


class IntegracionMiCuentaTests(TestCase):
    def setUp(self):
        self.may_a, self.cliente_a = crear_mayorista_aprobado("may_a", DATOS_EMPRESA_A)
        self.may_b, self.cliente_b = crear_mayorista_aprobado("may_b", DATOS_EMPRESA_B)
        self.caso_b = crear_usuario("may_sin_anclaje", rol="MAYORISTA")
        self.cliente_b2c = crear_usuario("cliente_b2c", rol="CLIENTE")
        self.admin = crear_usuario("admin_p3", rol="ADMIN", is_staff=True)

    def test_tarjetas_de_mi_cuenta_enlazan_directo_sin_pantallas_duplicadas(self):
        self.client.force_login(self.may_a)
        resp = self.client.get(reverse("usuarios:perfil"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'href="{reverse("mayoristas:mi_empresa")}"')
        self.assertContains(resp, f'href="{reverse("mayoristas:mi_solicitud")}"')
        self.assertContains(resp, f'href="{reverse("mayoristas:mis_cotizaciones")}"')

    def test_rutas_seccion_cuenta_redirigen_a_vistas_reales_para_mayorista(self):
        self.client.force_login(self.may_a)
        resp_emp = self.client.get(
            reverse("usuarios:seccion_cuenta", kwargs={"clave": "empresa"})
        )
        self.assertRedirects(resp_emp, reverse("mayoristas:mi_empresa"))

        resp_sol = self.client.get(
            reverse("usuarios:seccion_cuenta", kwargs={"clave": "solicitud"})
        )
        self.assertRedirects(resp_sol, reverse("mayoristas:mi_solicitud"))

    def test_mayorista_con_anclaje_activo_ve_sus_datos_vigentes(self):
        servicios.actualizar_cliente_mayorista(
            self.cliente_a, {"ciudad": "Barranquilla", "telefono": "3012223344"}
        )
        self.client.force_login(self.may_a)
        resp = self.client.get(reverse("mayoristas:mi_empresa"))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Joyería Estrella Dorada")
        self.assertContains(resp, "900777888-1")
        self.assertContains(resp, "Barranquilla")
        self.assertContains(resp, "3012223344")
        self.assertNotContains(resp, "Distribuidora Brillo Real")
        self.assertContains(resp, reverse("mayoristas:catalogo"))
        self.assertContains(
            resp,
            reverse("mayoristas:documentos", args=[self.cliente_a.solicitud_origen_id]),
        )

    def test_mayorista_sin_anclaje_ve_mensaje_seguro_de_regularizacion(self):
        self.client.force_login(self.caso_b)
        resp = self.client.get(reverse("mayoristas:mi_empresa"))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, selectors.MENSAJE_REGULARIZACION_MAYORISTA)
        self.assertContains(resp, reverse("mayoristas:catalogo"))
        self.assertNotContains(resp, "Joyería Estrella Dorada")

    def test_mayorista_suspendido_ve_aviso_de_estado(self):
        self.cliente_a.estado_comercial = ClienteMayorista.EstadoComercial.SUSPENDIDO
        self.cliente_a.save(update_fields=["estado_comercial"])

        self.client.force_login(self.may_a)
        resp = self.client.get(reverse("mayoristas:mi_empresa"))

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Suspendido")

    def test_cliente_y_admin_no_acceden_a_mi_empresa(self):
        for usuario in (self.cliente_b2c, self.admin):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(
                    self.client.get(reverse("mayoristas:mi_empresa")).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.get(
                        reverse("usuarios:seccion_cuenta", kwargs={"clave": "empresa"})
                    ).status_code,
                    404,
                )

    def test_anonimo_redirige_a_login(self):
        resp = self.client.get(reverse("mayoristas:mi_empresa"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_no_se_puede_consultar_otra_empresa_manipulando_id(self):
        self.client.force_login(self.may_a)
        # Parámetros en querystring se ignoran: siempre muestra la propia
        resp = self.client.get(
            reverse("mayoristas:mi_empresa"),
            {"id": self.cliente_b.pk, "cliente": self.cliente_b.pk},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Joyería Estrella Dorada")
        self.assertNotContains(resp, "Distribuidora Brillo Real")
        self.assertNotContains(resp, "900999111-2")

        # No existe ruta parametrizada por ID
        resp_id = self.client.get(f"/mayoristas/mi-empresa/{self.cliente_b.pk}/")
        self.assertEqual(resp_id.status_code, 404)

    def test_usuarios_se_mantiene_desacoplada_de_mayoristas(self):
        fuente_secciones = inspect.getsource(usuarios_secciones)
        fuente_views = inspect.getsource(usuarios_views)
        self.assertNotIn("import mayoristas", fuente_secciones)
        self.assertNotIn("from mayoristas", fuente_secciones)
        self.assertNotIn("import mayoristas", fuente_views)
        self.assertNotIn("from mayoristas", fuente_views)
