"""Pruebas del Paso 2: integración del panel `/panel-admin/`, permisos y Ficha 360°."""

from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.urls import reverse

from core import dashboard
from mayoristas import servicios
from mayoristas.apps import registrar_recursos_panel
from mayoristas.models import (
    ClienteMayorista,
    DiaNoHabil,
    SolicitudMayorista,
    TipoDocumento,
    TramoPrecioReferencia,
)

Usuario = get_user_model()

DATOS_BASE = {
    "tipo_persona": "EMPRESA",
    "nit": "900.456.789-1",
    "nombre_comercial": "Joyería Sol Naciente",
    "representante_legal": "Laura Gómez",
    "ciudad": "Medellín",
    "telefono": "3105554433",
    "correo": "compras@solnaciente.ejemplo.com",
    "canal_venta": "Showroom",
    "referido": "Cliente actual",
}


def crear_usuario(nombre, **extra):
    return Usuario.objects.create_user(
        username=nombre,
        email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123",
        **extra,
    )


def crear_con_grupo(nombre, permisos_app_codename, **extra):
    """Crea un usuario (no staff por defecto) perteneciente a un Grupo Django."""
    usuario = crear_usuario(nombre, **extra)
    grupo = Group.objects.create(name=f"Grupo-{nombre}")
    for app_label, codename in permisos_app_codename:
        permiso = Permission.objects.get(
            content_type__app_label=app_label,
            codename=codename,
        )
        grupo.permissions.add(permiso)
    usuario.groups.add(grupo)
    return Usuario.objects.get(pk=usuario.pk)


def aprobar_nuevo_cliente(nombre_usuario="mayo_p2", nit="900.456.789-1", **extra):
    solicitante = crear_usuario(nombre_usuario)
    revisor = crear_usuario(f"rev_{nombre_usuario}", is_superuser=True, is_staff=True)
    datos = {**DATOS_BASE, "nit": nit, **extra}
    solicitud = servicios.registrar_solicitud(solicitante, datos)
    servicios.aprobar_solicitud(solicitud, revisor=revisor)
    return ClienteMayorista.objects.get(usuario=solicitante)


# ─────────────────────────────────────────────────────────────────────
# 1. Registro extensible de `core/dashboard.py`: idempotencia y aislamiento
# ─────────────────────────────────────────────────────────────────────


class RegistroPanelTests(TestCase):
    def test_registrar_recursos_panel_es_idempotente(self):
        claves_antes = [r["key"] for r in dashboard.RECURSOS]
        grupos_antes = dict(dashboard.GRUPOS_MENU)

        registrar_recursos_panel()
        registrar_recursos_panel()

        claves_despues = [r["key"] for r in dashboard.RECURSOS]
        self.assertEqual(claves_antes, claves_despues)
        self.assertEqual(len(claves_despues), len(set(claves_despues)))
        self.assertEqual(dashboard.GRUPOS_MENU, grupos_antes)

    def test_registro_aislado_no_contamina_registro_global(self):
        total_inicial = len(dashboard.RECURSOS)
        grupos_inicial = set(dashboard.GRUPOS_MENU.keys())

        with dashboard.registro_aislado():
            dashboard.registrar_grupo_menu("temporal", title="Temporal", icon="bx-star")
            dashboard.registrar_recurso(
                {
                    "key": "recurso_temporal",
                    "title": "Recurso temporal",
                    "icon": "bx-star",
                    "tipo": "vista",
                    "url_name": "mayoristas:clientes_lista",
                    "permiso_ver": "mayoristas.view_clientemayorista",
                    "grupo": "temporal",
                }
            )
            self.assertEqual(len(dashboard.RECURSOS), total_inicial + 1)
            self.assertIn("temporal", dashboard.GRUPOS_MENU)

        self.assertEqual(len(dashboard.RECURSOS), total_inicial)
        self.assertEqual(set(dashboard.GRUPOS_MENU.keys()), grupos_inicial)

    def test_validacion_configuracion_invalida_de_recurso(self):
        with dashboard.registro_aislado():
            with self.assertRaises(ValueError):
                dashboard.registrar_recurso({"key": "", "title": "X", "icon": "bx-x"})
            with self.assertRaises(ValueError):
                dashboard.registrar_recurso(
                    {"key": "mal_crud", "title": "X", "icon": "bx-x", "tipo": "crud"}
                )
            with self.assertRaises(ValueError):
                dashboard.registrar_recurso(
                    {
                        "key": "mal_vista",
                        "title": "X",
                        "icon": "bx-x",
                        "tipo": "vista",
                        "url_name": "mayoristas:bandeja",
                    }
                )

    def test_core_dashboard_no_importa_mayoristas(self):
        import inspect

        fuente = inspect.getsource(dashboard)
        self.assertNotIn("mayoristas", fuente)


# ─────────────────────────────────────────────────────────────────────
# 2. Seguridad de entrada al panel `/panel-admin/` vs Django Admin
# ─────────────────────────────────────────────────────────────────────


class SeguridadPanelPropioTests(TestCase):
    def test_anonimo_redirige_a_login_del_sitio(self):
        resp = self.client.get(reverse("core:admin_dashboard"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_usuarios_sin_permisos_reciben_403_en_panel_propio(self):
        perfiles = (
            crear_usuario("cli_sin", rol="CLIENTE"),
            crear_usuario("may_sin", rol="MAYORISTA"),
            crear_usuario("adm_sin", rol="ADMIN"),
            crear_usuario("staff_sin", rol="CLIENTE", is_staff=True),
        )
        for usuario in perfiles:
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(
                    self.client.get(reverse("core:admin_dashboard")).status_code,
                    403,
                )
                # Tampoco ven el enlace al panel en el header ni en su perfil
                inicio = self.client.get(reverse("core:inicio"))
                self.assertNotContains(inicio, reverse("core:admin_dashboard"))

    def test_comercial_por_grupo_sin_is_staff_accede_solo_a_sus_secciones(self):
        comercial = crear_con_grupo(
            "comercial_panel",
            [("mayoristas", "view_clientemayorista")],
            rol="CLIENTE",
            is_staff=False,
        )
        self.client.force_login(comercial)

        # Entra a /panel-admin/ y ve SOLO Gestión mayorista -> Clientes mayoristas
        resp = self.client.get(reverse("core:admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        claves = [r["key"] for r in resp.context["recursos"]]
        self.assertEqual(claves, ["clientes_mayoristas"])
        self.assertContains(resp, "Gestión mayorista")
        self.assertContains(resp, "Clientes mayoristas")
        self.assertNotContains(resp, "Configuración")
        self.assertNotContains(resp, "Solicitudes de acceso")

        # Ve el enlace al panel en el header y en su perfil
        self.assertContains(
            self.client.get(reverse("core:inicio")),
            reverse("core:admin_dashboard"),
        )
        self.assertContains(
            self.client.get(reverse("usuarios:perfil")),
            'id="card-panel"',
        )

        # Acceso directo por URL a secciones sin permiso -> 403
        self.assertEqual(
            self.client.get(
                reverse("core:admin_section", kwargs={"seccion": "productos"})
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse("mayoristas:bandeja")).status_code,
            403,
        )

        # Django Admin (/admin/) conserva su política técnica de is_staff
        admin_resp = self.client.get("/admin/")
        self.assertEqual(admin_resp.status_code, 302)
        self.assertIn("/admin/login/", admin_resp["Location"])

    def test_superusuario_accede_al_panel_y_ve_gestion_mayorista(self):
        superu = crear_usuario("super_p2", is_superuser=True, is_staff=True)
        self.client.force_login(superu)
        resp = self.client.get(reverse("core:admin_dashboard"))
        self.assertEqual(resp.status_code, 200)
        grupos = {g["key"] for g in resp.context["menu_lateral"]["grupos"]}
        self.assertIn("configuracion", grupos)
        self.assertIn("mayoristas", grupos)

    def test_recurso_vista_en_admin_section_verifica_permiso_y_redirige(self):
        comercial = crear_con_grupo(
            "com_redir",
            [("mayoristas", "view_clientemayorista")],
            is_staff=False,
        )
        self.client.force_login(comercial)
        ok = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "clientes_mayoristas"})
        )
        self.assertRedirects(ok, reverse("mayoristas:clientes_lista"))

        denegado = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "solicitudes_mayoristas"})
        )
        self.assertEqual(denegado.status_code, 403)


# ─────────────────────────────────────────────────────────────────────
# 3. Directorio, Ficha 360° y granularidad de permisos
# ─────────────────────────────────────────────────────────────────────


class DirectorioYFicha360Tests(TestCase):
    def setUp(self):
        self.cliente = aprobar_nuevo_cliente("aurora_p2", nit="900.111.222-3")
        self.cliente_susp = aprobar_nuevo_cliente(
            "suspendido_p2",
            nit="900.333.444-5",
            nombre_comercial="Distribuidora Luna",
            ciudad="Cali",
            correo="luna@ejemplo.com",
        )
        self.cliente_susp.estado_comercial = ClienteMayorista.EstadoComercial.SUSPENDIDO
        self.cliente_susp.save(update_fields=["estado_comercial"])

        self.solo_consulta = crear_con_grupo(
            "solo_clientes",
            [("mayoristas", "view_clientemayorista")],
            is_staff=False,
        )
        self.editor = crear_con_grupo(
            "editor_clientes",
            [
                ("mayoristas", "view_clientemayorista"),
                ("mayoristas", "change_clientemayorista"),
                ("mayoristas", "view_documentosolicitud"),
                ("mayoristas", "ver_bandeja_solicitudesmayoristas"),
            ],
            is_staff=False,
        )

    def test_view_clientemayorista_no_concede_editar_aprobar_ni_subir_docs(self):
        self.client.force_login(self.solo_consulta)

        # Directorio y ficha en solo lectura: 200
        lista = self.client.get(reverse("mayoristas:clientes_lista"))
        self.assertEqual(lista.status_code, 200)
        self.assertTemplateUsed(lista, "admin_custom/base_dashboard.html")
        self.assertContains(lista, "Joyería Sol Naciente")

        ficha = self.client.get(
            reverse("mayoristas:cliente_detalle", args=[self.cliente.pk])
        )
        self.assertEqual(ficha.status_code, 200)
        self.assertTemplateUsed(ficha, "admin_custom/base_dashboard.html")
        self.assertNotContains(ficha, "Editar datos comerciales vigentes")
        self.assertNotContains(ficha, "Documentación del cliente")

        # Mutaciones directas por POST -> 403
        upd = self.client.post(
            reverse("mayoristas:cliente_actualizar", args=[self.cliente.pk]),
            {**DATOS_BASE, "ciudad": "Barranquilla", "estado_comercial": "ACTIVO"},
        )
        self.assertEqual(upd.status_code, 403)
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.ciudad, "Medellín")

        # No concede aprobar solicitudes ni subir documentos
        sol_id = self.cliente.solicitud_origen_id
        self.assertEqual(
            self.client.post(reverse("mayoristas:aprobar", args=[sol_id])).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("mayoristas:subir_documento", args=[sol_id])
            ).status_code,
            403,
        )

    def test_directorio_filtra_busca_y_advierte_inconsistencias(self):
        # Crear un Caso B (MAYORISTA sin solicitud aprobada)
        crear_usuario("caso_b_dir", rol="MAYORISTA")

        self.client.force_login(self.solo_consulta)
        resp_all = self.client.get(reverse("mayoristas:clientes_lista"))
        self.assertContains(resp_all, "Caso B")
        self.assertEqual(resp_all.context["resumen"]["TODOS"], 2)

        resp_susp = self.client.get(
            reverse("mayoristas:clientes_lista"), {"estado": "SUSPENDIDO"}
        )
        self.assertEqual(list(resp_susp.context["clientes"]), [self.cliente_susp])

        resp_q = self.client.get(
            reverse("mayoristas:clientes_lista"), {"q": "Cali"}
        )
        self.assertEqual(list(resp_q.context["clientes"]), [self.cliente_susp])

    def test_editar_cliente_actualiza_datos_vigentes_sin_alterar_solicitud_historica(self):
        self.client.force_login(self.editor)
        ficha = self.client.get(
            reverse("mayoristas:cliente_detalle", args=[self.cliente.pk])
        )
        self.assertEqual(ficha.status_code, 200)
        self.assertContains(ficha, "Editar datos comerciales vigentes")
        self.assertContains(ficha, "Documentación del cliente")
        self.assertContains(
            ficha, reverse("mayoristas:revision", args=[self.cliente.solicitud_origen_id])
        )

        # GET en endpoint de actualización -> 405
        self.assertEqual(
            self.client.get(
                reverse("mayoristas:cliente_actualizar", args=[self.cliente.pk])
            ).status_code,
            405,
        )

        # POST válido actualiza ClienteMayorista y deja SolicitudMayorista intacta
        resp = self.client.post(
            reverse("mayoristas:cliente_actualizar", args=[self.cliente.pk]),
            {
                "tipo_persona": "EMPRESA",
                "nit": "900.111.222-3",
                "nombre_comercial": "Joyería Sol Actualizada",
                "representante_legal": "Laura Gómez",
                "ciudad": "Cartagena",
                "telefono": "3120009988",
                "correo": "nuevo@solnaciente.ejemplo.com",
                "canal_venta": "Showroom",
                "referido": "Cliente actual",
                "estado_comercial": "ACTIVO",
            },
        )
        self.assertRedirects(
            resp, reverse("mayoristas:cliente_detalle", args=[self.cliente.pk])
        )
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.nombre_comercial, "Joyería Sol Actualizada")
        self.assertEqual(self.cliente.ciudad, "Cartagena")

        solicitud = SolicitudMayorista.objects.get(pk=self.cliente.solicitud_origen_id)
        self.assertEqual(solicitud.nombre_comercial, "Joyería Sol Naciente")
        self.assertEqual(solicitud.ciudad, "Medellín")

    def test_actualizar_cliente_exige_csrf(self):
        cliente_csrf = Client(enforce_csrf_checks=True)
        cliente_csrf.force_login(self.editor)
        resp = cliente_csrf.post(
            reverse("mayoristas:cliente_actualizar", args=[self.cliente.pk]),
            {"nombre_comercial": "Sin CSRF"},
        )
        self.assertEqual(resp.status_code, 403)


# ─────────────────────────────────────────────────────────────────────
# 4. Recursos CRUD de `mayoristas` en `/panel-admin/`
# ─────────────────────────────────────────────────────────────────────


class RecursosCrudMayoristasEnPanelTests(TestCase):
    def test_comercial_con_permisos_crud_opera_tramos_tipos_y_festivos_en_panel(self):
        operador = crear_con_grupo(
            "op_config_b2b",
            [
                ("mayoristas", "view_tramoprecioreferencia"),
                ("mayoristas", "add_tramoprecioreferencia"),
                ("mayoristas", "view_tipodocumento"),
                ("mayoristas", "add_tipodocumento"),
                ("mayoristas", "view_dianohabil"),
                ("mayoristas", "add_dianohabil"),
            ],
            is_staff=False,
        )
        self.client.force_login(operador)

        # Crear tramo desde el panel (porcentaje vacío por DEC-18)
        url_tramos = reverse(
            "core:admin_section", kwargs={"seccion": "tramos_mayoristas"}
        )
        resp_t = self.client.post(
            url_tramos,
            {
                "recurso": "tramos_mayoristas",
                "accion": "create",
                "tramos_mayoristas-nuevo-nombre": "Medio mayorista",
                "tramos_mayoristas-nuevo-cantidad_minima": "10",
                "tramos_mayoristas-nuevo-cantidad_maxima": "29",
                "tramos_mayoristas-nuevo-porcentaje": "",
                "tramos_mayoristas-nuevo-activo": "on",
            },
        )
        self.assertRedirects(resp_t, f"{url_tramos}#registros")
        tramo = TramoPrecioReferencia.objects.get(nombre="Medio mayorista")
        self.assertIsNone(tramo.porcentaje)

        # Crear tipo de documento desde el panel
        url_tipos = reverse(
            "core:admin_section", kwargs={"seccion": "tipos_documento_mayorista"}
        )
        resp_td = self.client.post(
            url_tipos,
            {
                "recurso": "tipos_documento_mayorista",
                "accion": "create",
                "tipos_documento_mayorista-nuevo-nombre": "RUT",
                "tipos_documento_mayorista-nuevo-descripcion": "Registro Único Tributario",
                "tipos_documento_mayorista-nuevo-activo": "on",
            },
        )
        self.assertRedirects(resp_td, f"{url_tipos}#registros")
        self.assertTrue(TipoDocumento.objects.filter(nombre="RUT").exists())

        # Crear día no hábil desde el panel
        url_dias = reverse(
            "core:admin_section", kwargs={"seccion": "dias_no_habiles_mayoristas"}
        )
        resp_d = self.client.post(
            url_dias,
            {
                "recurso": "dias_no_habiles_mayoristas",
                "accion": "create",
                "dias_no_habiles_mayoristas-nuevo-fecha": "2026-07-20",
                "dias_no_habiles_mayoristas-nuevo-nombre": "Independencia",
            },
        )
        self.assertRedirects(resp_d, f"{url_dias}#registros")
        self.assertTrue(
            DiaNoHabil.objects.filter(fecha=date(2026, 7, 20)).exists()
        )
