"""Migración de datos controlada para poblar `ClienteMayorista`.
Política obligatoria de transición (sin asumir que la BD local representa producción):

- Caso A (solicitud APROBADA y coherente con el usuario): crea `ClienteMayorista`
  enlazado al usuario y a la solicitud aprobada. Es idempotente: si ya existe para esa misma solicitud, lo contabiliza sin duplicarlo.
- Caso B (usuario con `rol="MAYORISTA"` sin solicitud aprobada): NO crea `ClienteMayorista`, NO altera `rol` y NO elimina el usuario. Reporta la
  inconsistencia con identificadores no sensibles.
- Caso C (datos contradictorios: múltiples aprobadas, solicitud aprobada con `rol="CLIENTE"`, colisión de NIT activo o vínculo contradictorio): NO corrige
  en silencio; reporta para revisión manual.
"""

import logging
import re

from django.conf import settings
from django.db import migrations

logger = logging.getLogger("mayoristas.migraciones")


def _normalizar_nit(valor):
    return re.sub(r"[\s.]", "", (valor or ""))


def _dividir_modelo_usuario():
    return settings.AUTH_USER_MODEL.split(".", 1)


def clasificar_y_poblar_clientes(apps, *, aplicar=True):
    """Clasifica casos A, B y C y opcionalmente crea los registros del Caso A.

    Devuelve un dict estructurado con cantidades e identificadores no sensibles
    (sin correos, teléfonos ni documentos personales).
    """
    app_usuario, nombre_usuario = _dividir_modelo_usuario()
    Usuario = apps.get_model(app_usuario, nombre_usuario)
    SolicitudMayorista = apps.get_model("mayoristas", "SolicitudMayorista")
    ClienteMayorista = apps.get_model("mayoristas", "ClienteMayorista")

    informe = {
        "caso_a_creados": [],
        "caso_a_ya_existentes": [],
        "caso_b_mayoristas_sin_solicitud": [],
        "caso_c_contradictorios": [],
    }

    clientes_por_usuario = {
        cliente.usuario_id: cliente
        for cliente in ClienteMayorista.objects.all().order_by("pk")
    }
    nits_activos = {
        _normalizar_nit(cliente.nit): cliente.usuario_id
        for cliente in clientes_por_usuario.values()
        if cliente.estado_comercial == "ACTIVO"
    }

    aprobadas_por_usuario = {}
    for solicitud in SolicitudMayorista.objects.filter(estado="APROBADA").order_by("pk"):
        aprobadas_por_usuario.setdefault(solicitud.usuario_id, []).append(solicitud)

    usuarios_map = {
        u.pk: u
        for u in Usuario.objects.filter(pk__in=aprobadas_por_usuario.keys())
    }

    # ── Evaluación de solicitudes aprobadas (Casos A y C) ──
    for usuario_id, solicitudes in aprobadas_por_usuario.items():
        usuario = usuarios_map.get(usuario_id)
        if usuario is None:
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "usuario_inexistente",
                    "usuario_id": usuario_id,
                    "solicitud_ids": [s.pk for s in solicitudes],
                }
            )
            continue

        if len(solicitudes) > 1:
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "multiples_solicitudes_aprobadas",
                    "usuario_id": usuario_id,
                    "solicitud_ids": [s.pk for s in solicitudes],
                }
            )
            continue

        solicitud = solicitudes[0]
        existente = clientes_por_usuario.get(usuario_id)
        if existente is not None:
            if existente.solicitud_origen_id == solicitud.pk:
                informe["caso_a_ya_existentes"].append(
                    {
                        "usuario_id": usuario_id,
                        "solicitud_id": solicitud.pk,
                        "cliente_id": existente.pk,
                    }
                )
            else:
                informe["caso_c_contradictorios"].append(
                    {
                        "tipo": "cliente_vinculado_a_otra_solicitud",
                        "usuario_id": usuario_id,
                        "solicitud_ids": [solicitud.pk],
                        "cliente_id": existente.pk,
                        "solicitud_origen_actual_id": existente.solicitud_origen_id,
                    }
                )
            continue

        es_rol_coherente = (
            usuario.rol == "MAYORISTA"
            or usuario.rol == "ADMIN"
            or usuario.is_superuser
        )
        if not es_rol_coherente:
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "solicitud_aprobada_con_rol_incoherente",
                    "usuario_id": usuario_id,
                    "solicitud_ids": [solicitud.pk],
                    "rol_actual": usuario.rol,
                }
            )
            continue

        nit_limpio = _normalizar_nit(solicitud.nit)
        dueno_nit = nits_activos.get(nit_limpio)
        if dueno_nit is not None and dueno_nit != usuario_id:
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "nit_duplicado_en_clientes_activos",
                    "usuario_id": usuario_id,
                    "solicitud_ids": [solicitud.pk],
                    "usuario_conflicto_id": dueno_nit,
                }
            )
            continue

        if aplicar:
            cliente = ClienteMayorista.objects.create(
                usuario_id=usuario_id,
                solicitud_origen_id=solicitud.pk,
                tipo_persona=solicitud.tipo_persona,
                nit=nit_limpio,
                nombre_comercial=solicitud.nombre_comercial,
                representante_legal=solicitud.representante_legal,
                ciudad=solicitud.ciudad,
                telefono=solicitud.telefono,
                correo=solicitud.correo,
                canal_venta=solicitud.canal_venta,
                referido=solicitud.referido,
                estado_comercial="ACTIVO",
                aprobado_por_id=solicitud.revisado_por_id,
                aprobado_en=solicitud.revisado_en or solicitud.creado_en,
            )
            clientes_por_usuario[usuario_id] = cliente
            nits_activos[nit_limpio] = usuario_id
            cliente_id = cliente.pk
        else:
            nits_activos[nit_limpio] = usuario_id
            cliente_id = None

        informe["caso_a_creados"].append(
            {
                "usuario_id": usuario_id,
                "solicitud_id": solicitud.pk,
                "cliente_id": cliente_id,
            }
        )

    # ── Caso B: usuarios con rol MAYORISTA sin solicitud aprobada ni cliente ──
    mayoristas_sin_aprobada = (
        Usuario.objects.filter(rol="MAYORISTA")
        .exclude(pk__in=aprobadas_por_usuario.keys())
        .order_by("pk")
    )
    for usuario in mayoristas_sin_aprobada:
        if usuario.pk in clientes_por_usuario:
            continue
        solicitudes_previas = list(
            SolicitudMayorista.objects.filter(usuario_id=usuario.pk)
            .order_by("pk")
            .values_list("pk", "estado")
        )
        informe["caso_b_mayoristas_sin_solicitud"].append(
            {
                "usuario_id": usuario.pk,
                "solicitudes": [
                    {"solicitud_id": pk, "estado": estado}
                    for pk, estado in solicitudes_previas
                ],
            }
        )

    # ── Caso C adicional: clientes existentes con usuario de rol CLIENTE ──
    usuarios_clientes = {
        u.pk: u
        for u in Usuario.objects.filter(pk__in=clientes_por_usuario.keys())
    }
    for usuario_id, cliente in clientes_por_usuario.items():
        usuario = usuarios_clientes.get(usuario_id)
        if usuario is None:
            continue
        if (
            usuario.rol == "CLIENTE"
            and not usuario.is_superuser
        ):
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "cliente_con_usuario_rol_cliente",
                    "usuario_id": usuario_id,
                    "cliente_id": cliente.pk,
                    "solicitud_ids": (
                        [cliente.solicitud_origen_id]
                        if cliente.solicitud_origen_id
                        else []
                    ),
                }
            )

    informe["totales"] = {
        "caso_a_creados": len(informe["caso_a_creados"]),
        "caso_a_ya_existentes": len(informe["caso_a_ya_existentes"]),
        "caso_b_mayoristas_sin_solicitud": len(
            informe["caso_b_mayoristas_sin_solicitud"]
        ),
        "caso_c_contradictorios": len(informe["caso_c_contradictorios"]),
    }
    return informe


def poblar_clientes_mayoristas(apps, schema_editor):
    informe = clasificar_y_poblar_clientes(apps, aplicar=True)
    totales = informe["totales"]
    logger.info(
        "Migración 0007 ClienteMayorista · creados(A)=%s, ya_existentes(A)=%s, "
        "sin_solicitud(B)=%s, contradictorios(C)=%s",
        totales["caso_a_creados"],
        totales["caso_a_ya_existentes"],
        totales["caso_b_mayoristas_sin_solicitud"],
        totales["caso_c_contradictorios"],
    )
    if informe["caso_b_mayoristas_sin_solicitud"]:
        logger.warning(
            "Migración 0007 Caso B (revisión manual, NO creados): usuario_ids=%s",
            [item["usuario_id"] for item in informe["caso_b_mayoristas_sin_solicitud"]],
        )
    if informe["caso_c_contradictorios"]:
        logger.warning(
            "Migración 0007 Caso C (datos contradictorios, NO corregidos): %s",
            informe["caso_c_contradictorios"],
        )


def revertir_poblar_clientes_mayoristas(apps, schema_editor):
    """Reversa segura: elimina solo los clientes vinculados a solicitud aprobada.

    No modifica roles de `Usuario` ni elimina `SolicitudMayorista`.
    """
    ClienteMayorista = apps.get_model("mayoristas", "ClienteMayorista")
    ClienteMayorista.objects.filter(solicitud_origen__isnull=False).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("mayoristas", "0006_clientemayorista"),
    ]

    operations = [
        migrations.RunPython(
            poblar_clientes_mayoristas,
            reverse_code=revertir_poblar_clientes_mayoristas,
        ),
    ]
