"""Servicio de registro de solicitudes de acceso mayorista (VM-01, JODS-95).

Capa de servicios: la vista no construye modelos ni decide reglas. Aquí se concentra la regla de negocio del registro y la transacción.

La normalización del NIT **no** vive aquí: vive en el modelo, para que también la apliquen el panel de Django y el ORM directo. Este servicio no duplica esa
lógica; solo garantiza que la validación y el guardado ocurran en una sola transacción.
"""

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import selectors
from .models import (
    ClienteMayorista,
    CondicionComercialMayorista,
    ItemSolicitudCotizacion,
    ObservacionComercial,
    SolicitudCotizacion,
    SolicitudMayorista,
)

logger = logging.getLogger(__name__)

# Campos que el servicio acepta del formulario. Es una lista blanca: cualquier otro dato (`estado`, `motivo_rechazo`, `usuario`…) se descarta en silencio, de modo que nadie puede autoaprobarse enviando campos extra.
CAMPOS_FORMULARIO = (
    "tipo_persona",
    "nit",
    "nombre_comercial",
    "representante_legal",
    "ciudad",
    "telefono",
    "correo",
    "canal_venta",
    "referido",
)


@transaction.atomic
def registrar_solicitud(usuario, datos):
    """Crea una solicitud en estado PENDIENTE para `usuario`.

    Args:
        usuario: instancia de `Usuario` ya autenticada.
        datos: diccionario con los campos de `CAMPOS_FORMULARIO`.

    Returns:
        La `SolicitudMayorista` guardada, siempre en estado PENDIENTE.

    Raises:
        ValidationError: si el usuario ya tiene una solicitud activa, si el
            NIT ya está ocupado por otra solicitud activa, o si algún campo no
            cumple su formato. Los mensajes son los que se muestran en pantalla.
    """
    limpios = {c: datos[c] for c in CAMPOS_FORMULARIO if c in datos}
    solicitud = SolicitudMayorista(usuario=usuario, **limpios)

    # Comprobaciones de negocio ANTES de tocar la base de datos: dan un
    # mensaje legible en lugar de un IntegrityError. La restricción de la
    # base de datos sigue estando detrás como última barrera.
    activas = SolicitudMayorista.objects.activas()
    if activas.filter(usuario=usuario).exists():
        raise ValidationError("Ya tienes una solicitud en curso o aprobada.")
    if activas.filter(nit=solicitud.nit).exists():
        raise ValidationError("Ya existe una solicitud con este NIT o cédula.")

    solicitud.full_clean()
    try:
        solicitud.save()
    except IntegrityError as exc:
        # Dos envíos simultáneos del mismo NIT pueden pasar las dos
        # comprobaciones anteriores y chocar en la restricción única.
        raise ValidationError(
            "Ya existe una solicitud con este NIT o cédula."
        ) from exc
    return solicitud


# ═══════════════════════════════════════════════════════════════════════
# VM-02 (JODS-96) · Verificación y decisión de la solicitud
# ═══════════════════════════════════════════════════════════════════════
#
# Toda transición de estado pasa por aquí. La vista comprueba permisos; el
# servicio comprueba la REGLA. Si mañana el estado se cambia desde un comando
# o desde una integración, la regla se sigue cumpliendo.
#
# Concurrencia: se relee la fila con `select_for_update()` dentro de la
# transacción. Sin ese bloqueo, dos personas con permiso pulsando «Aprobar» a
# la vez leerían PENDIENTE las dos y la segunda sobrescribiría a la primera.

ESTADOS_QUE_PERMITEN_DECISION = (SolicitudMayorista.Estado.PENDIENTE,)


def _solicitud_bloqueada(solicitud):
    """Relee la solicitud con bloqueo de fila dentro de la transacción abierta."""
    return (
        SolicitudMayorista.objects.select_for_update()
        .select_related("usuario")
        .get(pk=solicitud.pk)
    )


def _exigir_pendiente(solicitud):
    """DEC-08: una solicitud ya decidida no se vuelve a decidir."""
    if solicitud.estado != SolicitudMayorista.Estado.PENDIENTE:
        raise ValidationError(
            "Esta solicitud ya fue revisada. Recarga la página para ver su estado actual."
        )


def asegurar_cliente_mayorista_desde_solicitud(solicitud, revisor=None):
    """Crea o asegura el `ClienteMayorista` a partir de una solicitud aprobada.

    Debe ejecutarse dentro de la transacción de `aprobar_solicitud()`: si falla
    (por ejemplo por una colisión de NIT activo o datos inválidos), la
    transacción completa se revierte y la solicitud queda en PENDIENTE.
    """
    existente = (
        ClienteMayorista.objects.select_for_update()
        .filter(usuario=solicitud.usuario)
        .first()
    )
    if existente is not None:
        if existente.solicitud_origen_id not in (None, solicitud.pk):
            raise ValidationError(
                "Esta cuenta ya tiene un cliente mayorista vinculado a otra solicitud."
            )
        if existente.solicitud_origen_id is None:
            existente.solicitud_origen = solicitud
            existente.aprobado_por = revisor or solicitud.revisado_por
            existente.aprobado_en = solicitud.revisado_en or timezone.now()
            existente.save(
                update_fields=["solicitud_origen", "aprobado_por", "aprobado_en", "actualizado_en"]
            )
        return existente

    cliente = ClienteMayorista(
        usuario=solicitud.usuario,
        solicitud_origen=solicitud,
        tipo_persona=solicitud.tipo_persona,
        nit=solicitud.nit,
        nombre_comercial=solicitud.nombre_comercial,
        representante_legal=solicitud.representante_legal,
        ciudad=solicitud.ciudad,
        telefono=solicitud.telefono,
        correo=solicitud.correo,
        canal_venta=solicitud.canal_venta,
        referido=solicitud.referido,
        estado_comercial=ClienteMayorista.EstadoComercial.ACTIVO,
        aprobado_por=revisor or solicitud.revisado_por,
        aprobado_en=solicitud.revisado_en or timezone.now(),
    )
    cliente.full_clean()
    cliente.save()
    return cliente


CAMPOS_CLIENTE_EDITABLES = (
    "tipo_persona",
    "nit",
    "nombre_comercial",
    "representante_legal",
    "ciudad",
    "telefono",
    "correo",
    "canal_venta",
    "referido",
    "estado_comercial",
)


@transaction.atomic
def actualizar_cliente_mayorista(cliente, datos):
    """Actualiza los datos comerciales vigentes de un `ClienteMayorista`.

    Lista blanca explícita: nunca modifica `usuario`, `solicitud_origen`,
    `aprobado_por`, `aprobado_en` ni el expediente histórico en
    `SolicitudMayorista`.
    """
    bloqueado = ClienteMayorista.objects.select_for_update().get(pk=cliente.pk)
    for campo in CAMPOS_CLIENTE_EDITABLES:
        if campo in datos:
            setattr(bloqueado, campo, datos[campo])

    bloqueado.full_clean()
    try:
        bloqueado.save()
    except IntegrityError as exc:
        raise ValidationError(
            "Ya existe otro cliente mayorista activo con este NIT o cédula."
        ) from exc
    return bloqueado


@transaction.atomic
def aprobar_solicitud(solicitud, revisor):
    """Aprueba la solicitud, otorga el rol MAYORISTA y crea el `ClienteMayorista`.

    Reglas que aplica (en una única transacción atómica):

    - Solo se aprueba lo que está PENDIENTE (DEC-08).
    - El rol solo sube de CLIENTE a MAYORISTA. Si la cuenta es de
      administración, no se le cambia el rol: un administrador no necesita
      acceso mayorista y no se le debe alterar la cuenta. Tampoco se tocan
      `is_staff` ni `is_superuser` (DEC-07).
    - Crea o asegura la entidad `ClienteMayorista` con trazabilidad a la
      solicitud aprobada. Si falla, se revierte toda la aprobación.
    - El correo sale al terminar la transacción (`on_commit`), no antes: si el
      guardado falla, no se manda ningún aviso.

    Args:
        solicitud: la `SolicitudMayorista` a aprobar.
        revisor: usuario que decide; queda registrado en `revisado_por`.

    Returns:
        La solicitud recargada y ya aprobada.

    Raises:
        ValidationError: si la solicitud no está pendiente o falla la creación
            del anclaje comercial.
    """
    bloqueada = _solicitud_bloqueada(solicitud)
    _exigir_pendiente(bloqueada)

    bloqueada.estado = SolicitudMayorista.Estado.APROBADA
    bloqueada.motivo_rechazo = ""
    bloqueada.revisado_por = revisor
    bloqueada.revisado_en = timezone.now()
    bloqueada.save(
        update_fields=["estado", "motivo_rechazo", "revisado_por", "revisado_en"]
    )

    usuario = bloqueada.usuario
    if usuario.rol == "CLIENTE" and not usuario.es_administrador:
        usuario.rol = "MAYORISTA"
        usuario.save(update_fields=["rol"])

    asegurar_cliente_mayorista_desde_solicitud(bloqueada, revisor=revisor)

    transaction.on_commit(lambda: notificar_decision(bloqueada))
    return bloqueada


@transaction.atomic
def rechazar_solicitud(solicitud, revisor, motivo):
    """Rechaza la solicitud con un motivo obligatorio.

    El motivo es obligatorio porque es lo único que el cliente recibe para
    saber qué corregir; sin él, «rechazada» no le dice nada. Al rechazar, ni
    el usuario ni el NIT quedan ocupados: la restricción de unicidad solo
    cubre solicitudes activas, de modo que puede volver a solicitar (DEC-08).

    Raises:
        ValidationError: si la solicitud no está pendiente o el motivo está vacío.
    """
    motivo = (motivo or "").strip()
    if not motivo:
        raise ValidationError("Escribe el motivo del rechazo: el cliente lo verá.")

    bloqueada = _solicitud_bloqueada(solicitud)
    _exigir_pendiente(bloqueada)

    bloqueada.estado = SolicitudMayorista.Estado.RECHAZADA
    bloqueada.motivo_rechazo = motivo
    bloqueada.revisado_por = revisor
    bloqueada.revisado_en = timezone.now()
    bloqueada.save(
        update_fields=["estado", "motivo_rechazo", "revisado_por", "revisado_en"]
    )

    transaction.on_commit(lambda: notificar_decision(bloqueada))
    return bloqueada


def notificar_decision(solicitud):
    """Avisa al cliente del resultado (DEC-13).

    Se manda al correo de la CUENTA, no al «correo de contacto» que la persona
    escribió en el formulario: ese dato lo pudo escribir cualquiera y no está
    verificado, así que no sirve para avisar de una decisión sobre su cuenta.

    Nunca lanza: un fallo de SMTP no puede deshacer una aprobación ya
    guardada. El error se registra y la decisión queda tomada.
    """
    destinatario = (solicitud.usuario.email or "").strip()
    if not destinatario:
        logger.warning(
            "Solicitud %s decidida sin correo de cuenta: no se pudo notificar.",
            solicitud.pk,
        )
        return

    if solicitud.estado == SolicitudMayorista.Estado.APROBADA:
        asunto = "Tu acceso mayorista fue aprobado"
        mensaje = (
            f"Hola, {solicitud.usuario.nombre_visible}:\n\n"
            f"Revisamos la solicitud de {solicitud.nombre_comercial} y fue aprobada.\n"
            "Tu cuenta ya tiene el rol de mayorista.\n\n"
            "Ya puedes ingresar al catálogo mayorista para consultar las piezas "
            "disponibles y sus precios de referencia (sujetos a cotización).\n\n"
            "Joyería Oro del Sol"
        )
    else:
        asunto = "Sobre tu solicitud de acceso mayorista"
        mensaje = (
            f"Hola, {solicitud.usuario.nombre_visible}:\n\n"
            f"Revisamos la solicitud de {solicitud.nombre_comercial} y por ahora "
            "no pudimos aprobarla.\n\n"
            f"Motivo: {solicitud.motivo_rechazo}\n\n"
            "Puedes corregir la información y volver a enviar tu solicitud "
            "cuando quieras.\n\n"
            "Joyería Oro del Sol"
        )

    try:
        send_mail(
            asunto,
            mensaje,
            None,  # usa DEFAULT_FROM_EMAIL
            [destinatario],
            fail_silently=False,
        )
    except Exception:  # noqa: BLE001 - el correo no puede tumbar la decisión
        logger.exception(
            "No se pudo enviar el correo de la solicitud %s a %s",
            solicitud.pk,
            destinatario,
        )


# ═══════════════════════════════════════════════════════════════════════
# VM-16 (JODS-110) · Precio de referencia con tramo
# ═══════════════════════════════════════════════════════════════════════
#
# DEC-18: sin porcentaje configurado NO se calcula. Este servicio devuelve
# ``None`` en ``precio_con_tramo`` y la plantilla enseña el aviso. No hay
# ningún valor por defecto escondido: si no hay cifra comercial, no hay cifra.


def precio_con_tramo(precio_base, cantidad):
    """Aplica el tramo que corresponde a `cantidad` sobre `precio_base`.

    Args:
        precio_base: `Decimal` con el precio unitario (ya sea el «Desde» del
            catálogo o el de una línea de cotización).
        cantidad: unidades. Nunca se inventa un tramo para cantidades fuera
            de rango.

    Returns:
        dict con:
          - ``tramo``: el `TramoPrecioReferencia` cuyo rango contiene la cantidad, tenga cifra o no. Es None solo si la cantidad no cae en ningún rango. Se distingue a propósito: «sin descuento definido» (hay tramo, no hay cifra) y «no alcanza el primer tramo» (no hay tramo) son mensajes distintos para quien cotiza; antes ambos llegaban como ``tramo: None`` y la pantalla no podía separarlos.
          - ``porcentaje``: el porcentaje aplicado, o None.
          - ``precio_unitario``: precio con el descuento, o el base si no hay cifra que aplicar.
          - ``total``: ``precio_unitario × cantidad``.
          - ``calculado``: False si no se aplicó ningún descuento (DEC-18).
          - ``existe_tramo``: True si la cantidad cae en un tramo definido.

    No guarda nada ni toca la base de datos más allá de leer los tramos.
    """
    from decimal import Decimal, ROUND_HALF_UP

    from . import selectors

    precio_base = Decimal(precio_base or 0)
    cantidad = int(cantidad or 0)
    # Se busca el tramo por RANGO (tenga o no cifra) y se aplica el porcentaje solo si existe. Una sola fórmula, sin duplicarla aquí.
    tramo = selectors.tramo_definido_para_cantidad(cantidad)

    if tramo is None or tramo.porcentaje is None:
        return {
            "tramo": tramo,
            "porcentaje": None,
            "precio_unitario": precio_base,
            "total": (precio_base * cantidad).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            ),
            "calculado": False,
            "existe_tramo": tramo is not None,
        }

    factor = (Decimal("100") - tramo.porcentaje) / Decimal("100")
    unitario = (precio_base * factor).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return {
        "tramo": tramo,
        "porcentaje": tramo.porcentaje,
        "precio_unitario": unitario,
        "total": (unitario * cantidad).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ),
        "calculado": True,
        "existe_tramo": True,
    }


# ═══════════════════════════════════════════════════════════════════════
# VM-16 (JODS-110) · Condiciones comerciales individuales y resolución
# ═══════════════════════════════════════════════════════════════════════
#
# `precio_con_tramo()` conserva su firma y retornos intactos.
# `resolver_precio_referencia()` es la capa superior que evalúa tramo global
# + condición individual del `ClienteMayorista`, sin acumular porcentajes jamás.
#
# DECISIÓN COMERCIAL PENDIENTE: mientras el negocio no apruebe formalmente la
# política de precedencia entre condición individual y tramo global, el valor
# por defecto es `POLITICA_PRECEDENCIA_PENDIENTE`, que conserva el cálculo
# anterior por tramos globales sin activar una precedencia no aprobada.

POLITICA_PRECEDENCIA_PENDIENTE = "PENDIENTE_APROBACION"
POLITICA_MEJOR_BENEFICIO = "MEJOR_BENEFICIO"
POLITICA_INDIVIDUAL_PREVALECE = "INDIVIDUAL_PREVALECE"
POLITICAS_PRECEDENCIA_VALIDAS = (
    POLITICA_PRECEDENCIA_PENDIENTE,
    POLITICA_MEJOR_BENEFICIO,
    POLITICA_INDIVIDUAL_PREVALECE,
)

ORIGEN_SIN_DESCUENTO = "NINGUNO"
ORIGEN_TRAMO_GLOBAL = "TRAMO_GLOBAL"
ORIGEN_INDIVIDUAL = "INDIVIDUAL"

CAMPOS_CONDICION_COMERCIAL = (
    "porcentaje_descuento",
    "cantidad_minima",
    "vigente_desde",
    "vigente_hasta",
    "notas",
    "activa",
)


def obtener_politica_precedencia(politica=None):
    """Resuelve la política de precedencia vigente (por defecto PENDIENTE_APROBACION)."""
    from django.conf import settings

    valor = politica or getattr(
        settings,
        "MAYORISTAS_POLITICA_PRECEDENCIA",
        POLITICA_PRECEDENCIA_PENDIENTE,
    )
    if valor not in POLITICAS_PRECEDENCIA_VALIDAS:
        raise ValueError(f"Política de precedencia no admitida: {valor!r}.")
    return valor


@transaction.atomic
def guardar_condicion_comercial(cliente, datos, responsable=None):
    """Crea o actualiza la condición comercial particular de un `ClienteMayorista`.

    No modifica inventario, `SolicitudMayorista` ni `TramoPrecioReferencia`.
    """
    if cliente is None or not getattr(cliente, "pk", None):
        raise ValidationError("Se requiere un cliente mayorista válido.")

    condicion = (
        CondicionComercialMayorista.objects.select_for_update()
        .filter(cliente=cliente)
        .first()
    )
    if condicion is None:
        condicion = CondicionComercialMayorista(cliente=cliente)

    for campo in CAMPOS_CONDICION_COMERCIAL:
        if campo in datos:
            setattr(condicion, campo, datos[campo])

    condicion.actualizado_por = responsable
    condicion.full_clean()
    condicion.save()
    return condicion


def resolver_precio_referencia(
    precio_base, cantidad, *, cliente=None, fecha=None, politica=None
):
    """Capa superior de resolución de precio orientativo (tramo global + individual).

    Reglas:
      - Invoca siempre a `precio_con_tramo(precio_base, cantidad)` sin alterar
        su contrato ni duplicar la consulta de tramos globales.
      - Nunca acumula (suma) porcentajes globales e individuales.
      - Respeta DEC-18: un porcentaje NULL nunca se trata como 0 %.
      - Respeta vigencia, estado `activa` y `cantidad_minima` opcional.
      - Mientras `politica` sea `PENDIENTE_APROBACION` (valor por defecto hasta
        confirmación comercial), mantiene el resultado del tramo global para no
        activar una precedencia no aprobada, exponiendo la condición individual
        evaluada en el diccionario de respuesta.
    """
    from decimal import Decimal, ROUND_HALF_UP

    precio_base = Decimal(precio_base or 0)
    cantidad = int(cantidad or 0)
    politica_activa = obtener_politica_precedencia(politica)

    resultado_global = precio_con_tramo(precio_base, cantidad)

    condicion = selectors.condicion_comercial_vigente_de(cliente, fecha=fecha)
    condicion_cumple_cantidad = bool(
        condicion is not None and condicion.aplica_a_cantidad(cantidad)
    )
    condicion_elegible = bool(
        condicion_cumple_cantidad and condicion.configurada
    )

    porcentaje_elegido = None
    origen = ORIGEN_SIN_DESCUENTO
    precedencia_pendiente = False

    if politica_activa == POLITICA_PRECEDENCIA_PENDIENTE:
        if resultado_global["calculado"]:
            porcentaje_elegido = resultado_global["porcentaje"]
            origen = ORIGEN_TRAMO_GLOBAL
        if condicion_elegible:
            precedencia_pendiente = True
    elif politica_activa == POLITICA_MEJOR_BENEFICIO:
        candidatos = []
        if resultado_global["calculado"]:
            candidatos.append((resultado_global["porcentaje"], ORIGEN_TRAMO_GLOBAL))
        if condicion_elegible:
            candidatos.append((condicion.porcentaje_descuento, ORIGEN_INDIVIDUAL))
        if candidatos:
            # Mejor beneficio para el mayorista sin acumular porcentajes.
            porcentaje_elegido, origen = max(
                candidatos,
                key=lambda par: (par[0], par[1] == ORIGEN_INDIVIDUAL),
            )
    elif politica_activa == POLITICA_INDIVIDUAL_PREVALECE:
        if condicion_elegible:
            porcentaje_elegido = condicion.porcentaje_descuento
            origen = ORIGEN_INDIVIDUAL
        elif resultado_global["calculado"]:
            porcentaje_elegido = resultado_global["porcentaje"]
            origen = ORIGEN_TRAMO_GLOBAL

    if porcentaje_elegido is None:
        unitario = precio_base
        total = (precio_base * cantidad).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        calculado = False
    else:
        factor = (Decimal("100") - porcentaje_elegido) / Decimal("100")
        unitario = (precio_base * factor).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        total = (unitario * cantidad).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        calculado = True

    return {
        "tramo": resultado_global["tramo"],
        "porcentaje": porcentaje_elegido,
        "precio_unitario": unitario,
        "total": total,
        "calculado": calculado,
        "existe_tramo": resultado_global["existe_tramo"],
        "origen_descuento": origen,
        "condicion_individual": condicion,
        "condicion_cumple_cantidad": condicion_cumple_cantidad,
        "condicion_elegible": condicion_elegible,
        "politica_precedencia": politica_activa,
        "precedencia_pendiente": precedencia_pendiente,
    }


# ═══════════════════════════════════════════════════════════════════════
# VM-19 (JODS-113) · Documentos
# ═══════════════════════════════════════════════════════════════════════
# DEC-09: sube el Administrador; el mayorista solo consulta y descarga.
# DEC-10: el archivo va al almacén privado, nunca a MEDIA_ROOT.
#
# La validación vive aquí y no en el formulario porque una misma regla tiene que valer también si mañana se sube desde la API o desde un comando. El formulario además la llama, para dar el error en el campo.

EXTENSIONES_PERMITIDAS = {"pdf", "jpg", "jpeg", "png", "webp"}


def extension_de(nombre):
    """Extensión en minúsculas sin el punto, o cadena vacía."""
    from pathlib import Path

    return Path(nombre or "").suffix.lower().lstrip(".")


def validar_documento(archivo):
    """Valida extensión, tamaño y que el archivo no venga vacío.

    Devuelve una lista de errores legibles. Lista vacía = válido.

    Por qué extensión y no MIME: el `content_type` lo pone el navegador y se
    puede falsear; la extensión no impide un archivo malicioso, pero el
    almacén es privado y solo el administrador sube, así que el riesgo real
    aquí es operativo (que no se pueda abrir), no un ataque. Se rechaza lo
    que no se pueda revisar.
    """
    from django.conf import settings

    errores = []
    if archivo is None:
        return ["No se recibió ningún archivo."]

    extension = extension_de(getattr(archivo, "name", ""))
    if extension not in EXTENSIONES_PERMITIDAS:
        permitidas = ", ".join(sorted(EXTENSIONES_PERMITIDAS))
        errores.append(
            f"Formato «{extension or 'sin extensión'}» no admitido. "
            f"Se aceptan: {permitidas}."
        )

    limite = getattr(settings, "DOCUMENTO_MAX_BYTES", 10 * 1024 * 1024)
    tamano = getattr(archivo, "size", 0) or 0
    if tamano == 0:
        errores.append("El archivo está vacío.")
    elif tamano > limite:
        errores.append(
            f"El archivo pesa {tamano / (1024 * 1024):.1f} MB y el máximo es "
            f"{limite / (1024 * 1024):.0f} MB."
        )
    return errores


@transaction.atomic
def adjuntar_documento(solicitud, archivo, *, tipo=None, descripcion="", usuario=None):
    """Adjunta un documento a una solicitud. **Solo lo llama el Administrador.**

    El control de quién puede llamarlo está en la vista (`SoloAdministrador`).
    Aquí se valida el archivo y se crea el registro. `usuario` se guarda como
    autor para que quede rastro de quién subió qué, que es lo que se necesita
    el día que se audite una solicitud.

    Returns:
        (documento, errores). Si hay errores, `documento` es None y no se
        escribe nada en disco ni en base de datos.
    """
    from .models import DocumentoSolicitud

    errores = validar_documento(archivo)
    if errores:
        return None, errores

    documento = DocumentoSolicitud.objects.create(
        solicitud=solicitud,
        tipo=tipo,
        archivo=archivo,
        nombre_original=getattr(archivo, "name", "")[:255],
        descripcion=(descripcion or "").strip()[:200],
        subido_por=usuario,
    )
    return documento, []


@transaction.atomic
def eliminar_documento(documento, usuario=None):
    """Baja de un documento: borra el registro y el archivo del almacén.

    DEC-11 prohíbe el borrado AUTOMÁTICO, no el manual y deliberado. Esto se
    usa cuando el administrador retira un archivo equivocado (subió el del
    cliente que no era). Queda constancia en el log de Django; no hay borrado
    en cascada desde ningún otro sitio.
    """
    if not documento.archivo:
        documento.delete()
        return

    # Se borra con el storage DEL CAMPO, no con el global: así funciona igual
    # en producción y en las pruebas, que apuntan a un directorio temporal.
    storage = documento.archivo.storage
    nombre = documento.archivo.name
    documento.delete()
    try:
        storage.delete(nombre)
    except OSError:
        # El registro ya no está; si el archivo físico ya no existía, no es un
        # error que deba romper la operación.
        pass


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-108) · Plazo de respuesta (RN-VM-06)
# ═══════════════════════════════════════════════════════════════════════
# RN-VM-06: «24–48 horas hábiles». VM-16 dejó el cálculo puro en `festivos.py`; aquí se decide CÓMO se presenta, que es lo que esta historiaañade. Tres decisiones:
#
# 1. No se prometen plazos garantizados. Se dice la ventana y se añade que es orientativa: un plazo que se incumple es peor que uno que no se prometió.
# 2. Si el calendario está vacío, se avisa. El cálculo solo descuenta fines de semana; sin ese aviso, la fecha parecería exacta.
# 3. Una solicitud ya decidida NO muestra plazo: ya se respondió y seguir enseñando «responderemos entre el X y el Y» confunde.


ESTADOS_ABIERTOS = ("PENDIENTE",)


def plazo_de(solicitud):
    """Plazo de respuesta para una solicitud, o None si ya está decidida.

    Args:
        solicitud: `SolicitudMayorista`.

    Returns:
        dict de `festivos.plazo_de_respuesta` más:
          - ``aplicable``: True si la solicitud sigue esperando respuesta.
          - ``aviso``: frase corta para la pantalla, o cadena vacía.
        o ``None`` si no procede mostrar plazo.
    """
    from . import festivos

    if solicitud is None or solicitud.estado not in ESTADOS_ABIERTOS:
        return None

    datos = festivos.plazo_de_respuesta(solicitud.creado_en.date())
    datos["aplicable"] = True
    if datos["calendario_cargado"]:
        datos["aviso"] = (
            "Plazo orientativo, contado en días hábiles y descontando el "
            "calendario de festivos."
        )
    else:
        datos["aviso"] = (
            "Plazo orientativo. El calendario de festivos aún no está "
            "cargado, así que solo se descuentan sábados y domingos; la "
            "fecha real puede ser anterior."
        )
    return datos


def dias_restantes(plazo):
    """Días hábiles que faltan hasta el máximo del plazo, para el indicador.

    Devuelve 0 si ya se pasó, y None si no hay plazo.
    """
    from django.utils import timezone

    from . import festivos

    if not plazo:
        return None
    hoy = timezone.localdate()
    if hoy >= plazo["hasta"]:
        return 0
    # Se cuentan los días hábiles que FALTAN, sin contar hoy: si el máximo es mañana y mañana es hábil, queda 1 día. Contar el propio día de hoy inflaría el número y haría que el indicador nunca llegara a 0.
    suma = 0
    fecha = hoy
    conjunto = festivos.conjunto_festivos(hoy.year, hoy.year + 1)
    while fecha < plazo["hasta"]:
        fecha += timedelta(days=1)
        if festivos.es_habil(fecha, conjunto):
            suma += 1
    return suma

# ═══════════════════════════════════════════════════════════════════════
# VM-03 (JODS-97) · Cálculo de precio de referencia en pantalla
# ═══════════════════════════════════════════════════════════════════════
# Esta función NO es una segunda fórmula de precios: delega en
# `resolver_precio_referencia()` (que a su vez llama a `precio_con_tramo`).
# Lo que añade es la INTERPRETACIÓN del resultado para una pantalla, que es
# justo lo que la plantilla no debe hacer.
#
# DEC-03: todo lo que devuelve está pensado para mostrarse como referencia.
# DEC-18: sin porcentaje no se calcula nada y se dice explícitamente.

# Situaciones que la pantalla debe distinguir. Son tres, no dos:
#   APLICADO   → hay tramo o condición individual aplicable con cifra.
#   SIN_CIFRA  → hay tramo o condición aplicable pero sin porcentaje (DEC-18).
#   SIN_TRAMO  → la cantidad no llega al mínimo aplicable (o no hay reglas).
SITUACION_APLICADO = "APLICADO"
SITUACION_SIN_CIFRA = "SIN_CIFRA"
SITUACION_SIN_TRAMO = "SIN_TRAMO"


def desglose_precio_referencia(
    variante, cantidad, *, cliente=None, fecha=None, politica=None
):
    """Traduce el cálculo de precios a algo que una plantilla pueda pintar.

    Args:
        variante: `core.VarianteProducto` ya disponible.
        cantidad: unidades (entero ≥ 1, ya validado por el formulario).
        cliente: `ClienteMayorista` opcional para evaluar condición individual.
        fecha: fecha opcional para evaluación de vigencia.
        politica: política de precedencia opcional (por defecto la configurada).

    Returns:
        dict con:
          - ``precio_base``: precio unitario sin descuento. Sale SIEMPRE de
            `variante.precio_final`, nunca de la petición.
          - ``precio_unitario``, ``total``, ``porcentaje``, ``tramo`` y
            metadatos de resolución, sin recalcular.
          - ``situacion``: una de las tres constantes.
          - ``mensaje``: frase para la pantalla.
          - ``primer_tramo``: el tramo de menor mínima, para poder decir
            «desde X unidades» leyéndolo de la configuración.
    """
    precio_base = variante.precio_final
    resultado = resolver_precio_referencia(
        precio_base,
        cantidad,
        cliente=cliente,
        fecha=fecha,
        politica=politica,
    )

    datos = dict(resultado)
    datos["precio_base"] = precio_base
    datos["primer_tramo"] = selectors.primer_tramo_definido()

    if resultado["calculado"]:
        datos["situacion"] = SITUACION_APLICADO
        if resultado["origen_descuento"] == ORIGEN_INDIVIDUAL:
            datos["mensaje"] = (
                f"Se aplica tu condición comercial individual con un "
                f"{resultado['porcentaje']:.2f} % de descuento de referencia."
            )
        else:
            datos["mensaje"] = (
                f"Se aplica el tramo «{resultado['tramo'].nombre}» "
                f"({resultado['tramo'].rango_display} unidades) con un "
                f"{resultado['porcentaje']:.2f} % de descuento de referencia."
            )
    elif resultado["existe_tramo"] or resultado["condicion_cumple_cantidad"]:
        datos["situacion"] = SITUACION_SIN_CIFRA
        datos["mensaje"] = "Sin descuento definido."
    else:
        datos["situacion"] = SITUACION_SIN_TRAMO
        primero = datos["primer_tramo"]
        if primero is None:
            datos["mensaje"] = (
                "Todavía no hay tramos por cantidad configurados."
            )
        else:
            datos["mensaje"] = (
                f"El primer tramo empieza en {primero.cantidad_minima} "
                f"unidades. Por debajo de esa cantidad no se aplica ningún "
                f"descuento de referencia."
            )
    return datos


# ═══════════════════════════════════════════════════════════════════════
# VM-18 (JODS-112) · Observaciones comerciales internas
# ═══════════════════════════════════════════════════════════════════════


@transaction.atomic
def registrar_observacion(cliente, contenido, autor, *, cotizacion=None):
    """Registra una observación comercial interna asociada a un `ClienteMayorista`.

    El autor siempre lo aporta el backend a partir del usuario autenticado.
    Valida que el contenido no esté vacío ni supere el límite permitido y, si
    se vincula a una cotización, que pertenezca al mismo cliente.
    """
    if cliente is None or not getattr(cliente, "pk", None):
        raise ValidationError("Se requiere un cliente mayorista válido.")
    if autor is None or not getattr(autor, "is_authenticated", False) or not autor.pk:
        raise ValidationError("Se requiere un autor autenticado válido.")

    observacion = ObservacionComercial(
        cliente=cliente,
        cotizacion=cotizacion,
        autor=autor,
        contenido=(contenido or "").strip(),
    )
    observacion.full_clean()
    observacion.save()
    return observacion


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-98) · Solicitudes de cotización personalizada
# ═══════════════════════════════════════════════════════════════════════

MAX_CANTIDAD_ITEM_COTIZACION = 10000
MAX_LONGITUD_NOTAS_COTIZACION = 2000

ESTADOS_COTIZACION_ABIERTOS = (
    SolicitudCotizacion.Estado.PENDIENTE,
    SolicitudCotizacion.Estado.EN_REVISION,
)

TRANSICIONES_COTIZACION = {
    SolicitudCotizacion.Estado.PENDIENTE: (
        SolicitudCotizacion.Estado.PENDIENTE,
        SolicitudCotizacion.Estado.EN_REVISION,
        SolicitudCotizacion.Estado.ATENDIDA,
        SolicitudCotizacion.Estado.CERRADA,
    ),
    SolicitudCotizacion.Estado.EN_REVISION: (
        SolicitudCotizacion.Estado.EN_REVISION,
        SolicitudCotizacion.Estado.ATENDIDA,
        SolicitudCotizacion.Estado.CERRADA,
    ),
    SolicitudCotizacion.Estado.ATENDIDA: (
        SolicitudCotizacion.Estado.ATENDIDA,
        SolicitudCotizacion.Estado.CERRADA,
    ),
    SolicitudCotizacion.Estado.CERRADA: (),
}


def plazo_cotizacion_de(cotizacion):
    """Reutiliza `festivos.plazo_de_respuesta` (RN-VM-06) para cotizaciones abiertas."""
    from . import festivos

    if cotizacion is None or cotizacion.estado not in ESTADOS_COTIZACION_ABIERTOS:
        return None

    datos = festivos.plazo_de_respuesta(cotizacion.creado_en.date())
    datos["aplicable"] = True
    if datos["calendario_cargado"]:
        datos["aviso"] = (
            "Plazo orientativo de respuesta (24–48 horas hábiles), descontando "
            "el calendario de festivos."
        )
    else:
        datos["aviso"] = (
            "Plazo orientativo de respuesta (24–48 horas hábiles). El calendario "
            "de festivos aún no está cargado, por lo que solo se descuentan "
            "sábados y domingos."
        )
    return datos


@transaction.atomic
def crear_solicitud_cotizacion(usuario, items_datos, notas_cliente=""):
    """Crea una `SolicitudCotizacion` con precios orientativos recalculados en servidor.

    Reglas críticas:
      - Requiere un `ClienteMayorista` en estado `ACTIVO` (bloquea Caso B y suspendidos).
      - Valida cada variante directamente en base de datos (`activa`, `stock > 0`,
        `producto.activo`).
      - Recalcula SIEMPRE los precios en servidor mediante
        `desglose_precio_referencia(variante, cantidad, cliente=cliente)` e
        ignora cualquier importe que pudiera llegar en la petición.
      - No modifica inventario ni crea pedidos o ventas.
    """
    cliente = selectors.cliente_mayorista_activo_de(usuario)
    if cliente is None:
        raise ValidationError(
            selectors.MENSAJE_REGULARIZACION_MAYORISTA,
            code="sin_cliente_activo",
        )

    if not items_datos:
        raise ValidationError(
            "Debes incluir al menos un producto válido en la solicitud de cotización."
        )

    # Agrupa cantidades si la misma variante viene repetida en el formulario.
    cantidades_por_variante = {}
    orden_variantes = []
    for entrada in items_datos:
        variante_raw = entrada.get("variante")
        cantidad_raw = entrada.get("cantidad")
        variante_id = getattr(variante_raw, "pk", variante_raw)
        try:
            variante_id = int(variante_id)
            cantidad = int(cantidad_raw)
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                "Indica una variante y una cantidad válidas para cada ítem."
            ) from exc

        if cantidad < 1 or cantidad > MAX_CANTIDAD_ITEM_COTIZACION:
            raise ValidationError(
                f"La cantidad por variante debe estar entre 1 y "
                f"{MAX_CANTIDAD_ITEM_COTIZACION} unidades."
            )

        if variante_id not in cantidades_por_variante:
            orden_variantes.append(variante_id)
            cantidades_por_variante[variante_id] = 0
        cantidades_por_variante[variante_id] += cantidad

    variantes_bd = {
        v.pk: v
        for v in selectors.variantes_mayoristas_disponibles().filter(
            pk__in=orden_variantes
        )
    }
    if len(variantes_bd) != len(orden_variantes):
        raise ValidationError(
            "Una o más variantes seleccionadas no están disponibles en el catálogo mayorista."
        )

    notas_limpias = (notas_cliente or "").strip()
    if len(notas_limpias) > MAX_LONGITUD_NOTAS_COTIZACION:
        raise ValidationError(
            f"Los comentarios no pueden superar {MAX_LONGITUD_NOTAS_COTIZACION} caracteres."
        )

    solicitud = SolicitudCotizacion.objects.create(
        cliente=cliente,
        estado=SolicitudCotizacion.Estado.PENDIENTE,
        notas_cliente=notas_limpias,
    )

    items_a_crear = []
    for variante_id in orden_variantes:
        variante = variantes_bd[variante_id]
        cantidad = cantidades_por_variante[variante_id]
        desglose = desglose_precio_referencia(variante, cantidad, cliente=cliente)
        items_a_crear.append(
            ItemSolicitudCotizacion(
                solicitud=solicitud,
                variante=variante,
                cantidad=cantidad,
                precio_base_referencia=desglose["precio_base"],
                porcentaje_referencia=desglose["porcentaje"],
                precio_unitario_referencia=desglose["precio_unitario"],
                subtotal_referencia=desglose["total"],
                origen_descuento=desglose["origen_descuento"],
            )
        )
    ItemSolicitudCotizacion.objects.bulk_create(items_a_crear)
    return solicitud


@transaction.atomic
def gestionar_solicitud_cotizacion(
    cotizacion, nuevo_estado, respuesta_comercial="", responsable=None
):
    """Actualiza el estado y seguimiento comercial de una `SolicitudCotizacion`.

    No modifica los ítems ni el inventario; registra el `responsable` desde backend.
    """
    if responsable is None or not getattr(responsable, "is_authenticated", False):
        raise ValidationError("Se requiere un usuario comercial autenticado.")

    bloqueada = (
        SolicitudCotizacion.objects.select_for_update()
        .filter(pk=cotizacion.pk)
        .first()
    )
    if bloqueada is None:
        raise ValidationError("La solicitud de cotización no existe.")

    if bloqueada.estado == SolicitudCotizacion.Estado.CERRADA:
        raise ValidationError(
            "Una solicitud de cotización cerrada no puede modificarse."
        )

    permitidos = TRANSICIONES_COTIZACION.get(bloqueada.estado, ())
    if nuevo_estado not in permitidos:
        raise ValidationError(
            f"No se permite cambiar del estado «{bloqueada.get_estado_display()}» "
            f"al estado solicitado."
        )

    respuesta_limpia = (respuesta_comercial or "").strip()
    if len(respuesta_limpia) > MAX_LONGITUD_NOTAS_COTIZACION:
        raise ValidationError(
            f"La respuesta comercial no puede superar "
            f"{MAX_LONGITUD_NOTAS_COTIZACION} caracteres."
        )

    bloqueada.estado = nuevo_estado
    bloqueada.respuesta_comercial = respuesta_limpia
    bloqueada.atendido_por = responsable
    bloqueada.save(
        update_fields=[
            "estado",
            "respuesta_comercial",
            "atendido_por",
            "actualizado_en",
        ]
    )
    return bloqueada
