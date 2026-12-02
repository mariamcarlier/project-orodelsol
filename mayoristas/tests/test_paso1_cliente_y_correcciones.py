"""Pruebas del Paso 1: ClienteMayorista, migración 0007, atomicidad y correcciones VM-02/VM-19."""

import importlib
import shutil
import tempfile
from unittest import mock

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from mayoristas import selectors, servicios
from mayoristas.models import (
    ClienteMayorista,
    DocumentoSolicitud,
    SolicitudMayorista,
)

Usuario = get_user_model()
migracion_0007 = importlib.import_module(
    "mayoristas.migrations.0007_poblar_clientes_mayoristas"
)

PDF_VALIDO = b"%PDF-1.4\n%documento-prueba\n"

DATOS_SOLICITUD = {
    "tipo_persona": "EMPRESA",
    "nit": "900.123.456-7",
    "nombre_comercial": "Joyería Aurora",
    "representante_legal": "Ana Pérez",
    "ciudad": "Bogotá",
    "telefono": "3001234567",
    "correo": "contacto@aurora.ejemplo.com",
    "canal_venta": "Tienda física",
    "referido": "Feria",
}


def crear_usuario(nombre, **extra):
    return Usuario.objects.create_user(
        username=nombre,
        email=f"{nombre}@ejemplo.com",
        password="Clave-segura-123",
        **extra,
    )


def crear_grupo_con_permisos(nombre, codenames):
    grupo = Group.objects.create(name=nombre)
    permisos = Permission.objects.filter(
        content_type__app_label="mayoristas",
        codename__in=codenames,
    )
    grupo.permissions.set(permisos)
    return grupo


def capturar_correo():
    return mock.patch(
        "mayoristas.servicios.transaction.on_commit",
        side_effect=lambda funcion, using=None: funcion(),
    )


# ─────────────────────────────────────────────────────────────────────
# 1. Modelo ClienteMayorista e integridad
# ─────────────────────────────────────────────────────────────────────


class ClienteMayoristaModeloTests(TestCase):
    def setUp(self):
        self.usuario = crear_usuario("joyero", rol="MAYORISTA")
        self.solicitud = SolicitudMayorista.objects.create(
            usuario=self.usuario,
            estado=SolicitudMayorista.Estado.APROBADA,
            **DATOS_SOLICITUD,
        )

    def test_normaliza_nit_y_protege_relaciones(self):
        cliente = ClienteMayorista.objects.create(
            usuario=self.usuario,
            solicitud_origen=self.solicitud,
            **DATOS_SOLICITUD,
        )
        self.assertEqual(cliente.nit, "900123456-7")
        self.assertTrue(cliente.esta_activo)

        with self.assertRaises(ProtectedError):
            self.usuario.delete()
        with self.assertRaises(ProtectedError):
            self.solicitud.delete()

    def test_actualizar_datos_vigentes_no_altera_solicitud_historica(self):
        cliente = ClienteMayorista.objects.create(
            usuario=self.usuario,
            solicitud_origen=self.solicitud,
            **DATOS_SOLICITUD,
        )
        cliente.ciudad = "Medellín"
        cliente.telefono = "3119998877"
        cliente.save(update_fields=["ciudad", "telefono"])

        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.ciudad, "Bogotá")
        self.assertEqual(self.solicitud.telefono, "3001234567")

    def test_nit_activo_duplicado_bloqueado_en_bd(self):
        ClienteMayorista.objects.create(
            usuario=self.usuario,
            solicitud_origen=self.solicitud,
            **DATOS_SOLICITUD,
        )
        otro = crear_usuario("otro_joyero", rol="MAYORISTA")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ClienteMayorista.objects.create(
                usuario=otro,
                **{**DATOS_SOLICITUD, "nit": "900123456-7"},
            )


# ─────────────────────────────────────────────────────────────────────
# 2. Migración 0007: BD vacía, Casos A, B, C, idempotencia y reversa
# ─────────────────────────────────────────────────────────────────────


class Migracion0007Tests(TestCase):
    def test_bd_vacia_no_crea_ni_reporta_inconsistencias(self):
        informe = migracion_0007.clasificar_y_poblar_clientes(
            django_apps, aplicar=True
        )
        self.assertEqual(ClienteMayorista.objects.count(), 0)
        self.assertEqual(
            informe["totales"],
            {
                "caso_a_creados": 0,
                "caso_a_ya_existentes": 0,
                "caso_b_mayoristas_sin_solicitud": 0,
                "caso_c_contradictorios": 0,
            },
        )

    def test_casos_a_b_c_idempotencia_y_reversibilidad(self):
        revisor = crear_usuario("revisor_mig", rol="ADMIN")

        # Caso A: solicitud aprobada + rol MAYORISTA
        u_a = crear_usuario("caso_a", rol="MAYORISTA")
        sol_a = SolicitudMayorista.objects.create(
            usuario=u_a,
            estado=SolicitudMayorista.Estado.APROBADA,
            revisado_por=revisor,
            **{**DATOS_SOLICITUD, "nit": "900.111.111-1"},
        )

        # Caso B: rol MAYORISTA sin solicitud aprobada (tiene solo rechazada)
        u_b = crear_usuario("caso_b", rol="MAYORISTA")
        SolicitudMayorista.objects.create(
            usuario=u_b,
            estado=SolicitudMayorista.Estado.RECHAZADA,
            motivo_rechazo="Falta RUT",
            **{**DATOS_SOLICITUD, "nit": "900.222.222-2"},
        )

        # Caso C: solicitud aprobada pero usuario sigue con rol CLIENTE
        u_c = crear_usuario("caso_c", rol="CLIENTE")
        sol_c = SolicitudMayorista.objects.create(
            usuario=u_c,
            estado=SolicitudMayorista.Estado.APROBADA,
            **{**DATOS_SOLICITUD, "nit": "900.333.333-3"},
        )

        # Primera ejecución
        informe_1 = migracion_0007.clasificar_y_poblar_clientes(
            django_apps, aplicar=True
        )
        self.assertEqual(informe_1["totales"]["caso_a_creados"], 1)
        self.assertEqual(informe_1["totales"]["caso_a_ya_existentes"], 0)
        self.assertEqual(informe_1["totales"]["caso_b_mayoristas_sin_solicitud"], 1)
        self.assertEqual(informe_1["totales"]["caso_c_contradictorios"], 1)

        # Caso A creado con trazabilidad
        cliente_a = ClienteMayorista.objects.get(usuario=u_a)
        self.assertEqual(cliente_a.solicitud_origen_id, sol_a.pk)
        self.assertEqual(cliente_a.aprobado_por_id, revisor.pk)
        self.assertEqual(cliente_a.nit, "900111111-1")

        # Caso B: NO creado, rol intacto, VM-03 conservado, sin anclaje activo
        self.assertFalse(ClienteMayorista.objects.filter(usuario=u_b).exists())
        u_b.refresh_from_db()
        self.assertEqual(u_b.rol, "MAYORISTA")
        self.assertTrue(selectors.tiene_acceso_b2b(u_b))
        self.assertIsNone(selectors.cliente_mayorista_activo_de(u_b))
        self.assertEqual(
            informe_1["caso_b_mayoristas_sin_solicitud"][0]["usuario_id"], u_b.pk
        )

        # Caso C: NO creado ni corregido silenciosamente
        self.assertFalse(ClienteMayorista.objects.filter(usuario=u_c).exists())
        u_c.refresh_from_db()
        self.assertEqual(u_c.rol, "CLIENTE")
        self.assertEqual(
            informe_1["caso_c_contradictorios"][0]["tipo"],
            "solicitud_aprobada_con_rol_incoherente",
        )
        self.assertEqual(
            informe_1["caso_c_contradictorios"][0]["solicitud_ids"], [sol_c.pk]
        )

        # El informe no expone correos ni teléfonos (sin PII)
        texto_informe = str(informe_1)
        self.assertNotIn("@ejemplo.com", texto_informe)
        self.assertNotIn("3001234567", texto_informe)

        # Segunda ejecución: idempotente
        informe_2 = migracion_0007.clasificar_y_poblar_clientes(
            django_apps, aplicar=True
        )
        self.assertEqual(informe_2["totales"]["caso_a_creados"], 0)
        self.assertEqual(informe_2["totales"]["caso_a_ya_existentes"], 1)
        self.assertEqual(ClienteMayorista.objects.count(), 1)

        # Selector de solo lectura coincide
        informe_sel = selectors.informe_inconsistencias_mayoristas()
        self.assertEqual(informe_sel["totales"]["caso_a_con_anclaje"], 1)
        self.assertEqual(informe_sel["totales"]["caso_b_mayoristas_sin_solicitud"], 1)
        self.assertEqual(informe_sel["totales"]["caso_c_contradictorios"], 1)

        # Reversibilidad segura
        migracion_0007.revertir_poblar_clientes_mayoristas(django_apps, None)
        self.assertEqual(ClienteMayorista.objects.count(), 0)
        self.assertEqual(SolicitudMayorista.objects.count(), 3)
        u_a.refresh_from_db()
        self.assertEqual(u_a.rol, "MAYORISTA")


# ─────────────────────────────────────────────────────────────────────
# 3. Aprobación atómica y correcciones VM-02
# ─────────────────────────────────────────────────────────────────────


class AprobacionAtomicaYVM02Tests(TestCase):
    def setUp(self):
        self.solicitante = crear_usuario("sol_atom")
        self.solicitud = servicios.registrar_solicitud(self.solicitante, DATOS_SOLICITUD)
        self.revisor = crear_usuario("rev_atom")
        grupo = crear_grupo_con_permisos(
            "Revisores",
            ["ver_bandeja_solicitudesmayoristas", "gestionar_solicitudesmayoristas"],
        )
        self.revisor.groups.add(grupo)
        self.revisor = Usuario.objects.get(pk=self.revisor.pk)

    def test_aprobar_crea_cliente_mayorista_en_la_misma_transaccion(self):
        with capturar_correo():
            servicios.aprobar_solicitud(self.solicitud, revisor=self.revisor)

        self.solicitud.refresh_from_db()
        self.solicitante.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudMayorista.Estado.APROBADA)
        self.assertEqual(self.solicitante.rol, "MAYORISTA")

        cliente = ClienteMayorista.objects.get(usuario=self.solicitante)
        self.assertEqual(cliente.solicitud_origen_id, self.solicitud.pk)
        self.assertEqual(cliente.aprobado_por_id, self.revisor.pk)
        self.assertEqual(cliente.nit, "900123456-7")
        self.assertTrue(cliente.esta_activo)

        # Correo actualizado: no promete "en la siguiente entrega"
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("siguiente entrega", mail.outbox[0].body.lower())
        self.assertIn("catálogo mayorista", mail.outbox[0].body.lower())

    def test_fallo_al_crear_cliente_revierte_aprobacion_y_no_envia_correo(self):
        with mock.patch(
            "mayoristas.servicios.asegurar_cliente_mayorista_desde_solicitud",
            side_effect=ValidationError("Fallo simulado al crear cliente"),
        ):
            with self.assertRaises(ValidationError):
                servicios.aprobar_solicitud(self.solicitud, revisor=self.revisor)

        self.solicitud.refresh_from_db()
        self.solicitante.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudMayorista.Estado.PENDIENTE)
        self.assertIsNone(self.solicitud.revisado_por)
        self.assertEqual(self.solicitante.rol, "CLIENTE")
        self.assertEqual(ClienteMayorista.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_bandeja_renderiza_una_sola_tabla_sin_duplicado(self):
        self.client.force_login(self.revisor)
        respuesta = self.client.get(reverse("mayoristas:bandeja"))
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.assertEqual(html.count('<table class="data-table b2b-tabla">'), 1)

    def test_ficha_revision_enlaza_a_documentos_de_la_solicitud(self):
        self.client.force_login(self.revisor)
        respuesta = self.client.get(
            reverse("mayoristas:revision", args=[self.solicitud.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta, reverse("mayoristas:documentos", args=[self.solicitud.pk])
        )


# ─────────────────────────────────────────────────────────────────────
# 4. Autorización corregida de VM-19 (Grupos/Permisos, cero enumeración)
# ─────────────────────────────────────────────────────────────────────


class VM19AutorizacionCorregidaTests(TestCase):
    def setUp(self):
        self.dir_privado = tempfile.mkdtemp(prefix="priv-p1-")
        self.dir_publico = tempfile.mkdtemp(prefix="pub-p1-")
        self.override = override_settings(
            PRIVATE_MEDIA_ROOT=self.dir_privado,
            MEDIA_ROOT=self.dir_publico,
        )
        self.override.enable()

        from mayoristas import models as mod_models
        from mayoristas import storage as mod_storage

        self.storage = mod_storage.AlmacenamientoPrivado(location=self.dir_privado)
        self._storage_original = mod_models.DocumentoSolicitud._meta.get_field(
            "archivo"
        ).storage
        mod_models.DocumentoSolicitud._meta.get_field("archivo").storage = self.storage

        self.titular = crear_usuario("titular_doc", rol="MAYORISTA")
        self.tercero = crear_usuario("tercero_doc", rol="MAYORISTA")
        self.solicitud = SolicitudMayorista.objects.create(
            usuario=self.titular,
            estado=SolicitudMayorista.Estado.APROBADA,
            **DATOS_SOLICITUD,
        )
        self.documento, _ = servicios.adjuntar_documento(
            self.solicitud,
            SimpleUploadedFile("rut.pdf", PDF_VALIDO, content_type="application/pdf"),
        )

        # Comercial en Grupo solo lectura de bandeja (rol CLIENTE, no staff)
        self.comercial_solo_ver = crear_usuario("com_ver", rol="CLIENTE")
        g_ver = crear_grupo_con_permisos(
            "Comercial Lectura Bandeja", ["ver_bandeja_solicitudesmayoristas"]
        )
        self.comercial_solo_ver.groups.add(g_ver)
        self.comercial_solo_ver = Usuario.objects.get(pk=self.comercial_solo_ver.pk)

        # Comercial en Grupo solo view_documentosolicitud
        self.comercial_ver_doc = crear_usuario("com_ver_doc", rol="CLIENTE")
        g_ver_doc = crear_grupo_con_permisos(
            "Comercial Lectura Docs", ["view_documentosolicitud"]
        )
        self.comercial_ver_doc.groups.add(g_ver_doc)
        self.comercial_ver_doc = Usuario.objects.get(pk=self.comercial_ver_doc.pk)

        # Comercial en Grupo con add_documentosolicitud (sin gestionar solicitudes)
        self.comercial_subir = crear_usuario("com_subir", rol="CLIENTE")
        g_subir = crear_grupo_con_permisos(
            "Comercial Adjuntar Docs",
            ["view_documentosolicitud", "add_documentosolicitud"],
        )
        self.comercial_subir.groups.add(g_subir)
        self.comercial_subir = Usuario.objects.get(pk=self.comercial_subir.pk)

        # Usuario con rol ADMIN pero SIN permisos Django
        self.admin_sin_permisos = crear_usuario("adm_sin_perm", rol="ADMIN")

    def tearDown(self):
        from mayoristas import models as mod_models

        mod_models.DocumentoSolicitud._meta.get_field(
            "archivo"
        ).storage = self._storage_original
        self.override.disable()
        shutil.rmtree(self.dir_privado, ignore_errors=True)
        shutil.rmtree(self.dir_publico, ignore_errors=True)

    def _pdf(self, nombre="camara.pdf"):
        return SimpleUploadedFile(nombre, PDF_VALIDO, content_type="application/pdf")

    def test_comercial_solo_lectura_ve_y_descarga_pero_no_sube(self):
        for usuario in (self.comercial_solo_ver, self.comercial_ver_doc):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)

                lista = self.client.get(
                    reverse("mayoristas:documentos", args=[self.solicitud.pk])
                )
                self.assertEqual(lista.status_code, 200)
                self.assertContains(lista, "rut.pdf")
                self.assertNotContains(lista, 'type="file"')

                descarga = self.client.get(
                    reverse("mayoristas:descargar_documento", args=[self.documento.pk])
                )
                self.assertEqual(descarga.status_code, 200)
                self.assertEqual(b"".join(descarga.streaming_content), PDF_VALIDO)

                subida = self.client.post(
                    reverse("mayoristas:subir_documento", args=[self.solicitud.pk]),
                    {"archivo": self._pdf()},
                )
                self.assertEqual(subida.status_code, 403)
                self.assertEqual(self.solicitud.documentos.count(), 1)

    def test_comercial_con_add_documentosolicitud_sube_sin_poder_aprobar(self):
        self.client.force_login(self.comercial_subir)

        lista = self.client.get(
            reverse("mayoristas:documentos", args=[self.solicitud.pk])
        )
        self.assertEqual(lista.status_code, 200)
        self.assertContains(lista, 'type="file"')

        subida = self.client.post(
            reverse("mayoristas:subir_documento", args=[self.solicitud.pk]),
            {"archivo": self._pdf()},
        )
        self.assertEqual(subida.status_code, 302)
        self.assertEqual(self.solicitud.documentos.count(), 2)
        nuevo = self.solicitud.documentos.order_by("-pk").first()
        self.assertTrue(nuevo.archivo.path.startswith(self.dir_privado))
        self.assertFalse(nuevo.archivo.path.startswith(self.dir_publico))

        # No tiene permiso para aprobar solicitudes
        aprobar = self.client.post(
            reverse("mayoristas:aprobar", args=[self.solicitud.pk])
        )
        self.assertEqual(aprobar.status_code, 403)

    def test_rol_admin_sin_permisos_django_recibe_403(self):
        self.client.force_login(self.admin_sin_permisos)
        self.assertEqual(
            self.client.get(
                reverse("mayoristas:documentos", args=[self.solicitud.pk])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("mayoristas:descargar_documento", args=[self.documento.pk])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("mayoristas:subir_documento", args=[self.solicitud.pk]),
                {"archivo": self._pdf()},
            ).status_code,
            403,
        )

    def test_tercero_recibe_403_uniforme_sin_enumeracion_de_ids(self):
        self.client.force_login(self.tercero)
        # Existente vs inexistente: ambos devuelven 403
        for sol_pk in (self.solicitud.pk, 999999):
            self.assertEqual(
                self.client.get(
                    reverse("mayoristas:documentos", args=[sol_pk])
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    reverse("mayoristas:subir_documento", args=[sol_pk]),
                    {"archivo": self._pdf()},
                ).status_code,
                403,
            )
        for doc_pk in (self.documento.pk, 999999):
            self.assertEqual(
                self.client.get(
                    reverse("mayoristas:descargar_documento", args=[doc_pk])
                ).status_code,
                403,
            )

    def test_archivo_invalido_rechazado_en_subida_autorizada(self):
        self.client.force_login(self.comercial_subir)
        invalido = SimpleUploadedFile("mal.exe", b"MZ", content_type="application/exe")
        respuesta = self.client.post(
            reverse("mayoristas:subir_documento", args=[self.solicitud.pk]),
            {"archivo": invalido},
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.solicitud.documentos.count(), 1)

    def test_enlace_regreso_distingue_revisor_y_titular(self):
        self.client.force_login(self.comercial_solo_ver)
        resp_rev = self.client.get(
            reverse("mayoristas:documentos", args=[self.solicitud.pk])
        )
        self.assertContains(
            resp_rev, reverse("mayoristas:revision", args=[self.solicitud.pk])
        )

        self.client.force_login(self.titular)
        resp_tit = self.client.get(
            reverse("mayoristas:documentos", args=[self.solicitud.pk])
        )
        self.assertContains(resp_tit, reverse("mayoristas:mi_solicitud"))
