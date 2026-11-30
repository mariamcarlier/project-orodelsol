"""Servicio de registro de solicitudes de acceso mayorista (VM-01, JODS-95).

Capa de servicios: la vista no construye modelos ni decide reglas. Aquí se
concentra la regla de negocio del registro y la transacción.

La normalización del NIT **no** vive aquí: vive en el modelo, para que también
la apliquen el panel de Django y el ORM directo. Este servicio no duplica esa
lógica; solo garantiza que la validación y el guardado ocurran en una sola
transacción.
"""

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import selectors
from .models import SolicitudMayorista

logger = logging.getLogger(__name__)

# Campos que el servicio acepta del formulario. Es una lista blanca: cualquier
# otro dato (`estado`, `motivo_rechazo`, `usuario`…) se descarta en silencio,
# de modo que nadie puede autoaprobarse enviando campos extra.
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


@transaction.atomic
def aprobar_solicitud(solicitud, revisor):
    """Aprueba la solicitud y otorga el rol MAYORISTA a su autor.

    Reglas que aplica:

    - Solo se aprueba lo que está PENDIENTE (DEC-08).
    - El rol solo sube de CLIENTE a MAYORISTA. Si la cuenta es de
      administración, no se le cambia el rol: un administrador no necesita
      acceso mayorista y no se le debe alterar la cuenta. Tampoco se tocan
      `is_staff` ni `is_superuser` (DEC-07).
    - El correo sale al terminar la transacción, no antes: si el guardado
      falla, no se manda un aviso de una aprobación que no existió.

    Args:
        solicitud: la `SolicitudMayorista` a aprobar.
        revisor: usuario que decide; queda registrado en `revisado_por`.

    Returns:
        La solicitud recargada y ya aprobada.

    Raises:
        ValidationError: si la solicitud no está pendiente.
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
            "El catálogo mayorista con precios de referencia se habilita en la "
            "siguiente entrega; te avisaremos en cuanto esté disponible.\n\n"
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
          - ``tramo``: el `TramoPrecioReferencia` cuyo rango contiene la
            cantidad, tenga cifra o no. Es None solo si la cantidad no cae en
            ningún rango. Se distingue a propósito: «sin descuento definido»
            (hay tramo, no hay cifra) y «no alcanza el primer tramo» (no hay
            tramo) son mensajes distintos para quien cotiza; antes ambos
            llegaban como ``tramo: None`` y la pantalla no podía separarlos.
          - ``porcentaje``: el porcentaje aplicado, o None.
          - ``precio_unitario``: precio con el descuento, o el base si no hay
            cifra que aplicar.
          - ``total``: ``precio_unitario × cantidad``.
          - ``calculado``: False si no se aplicó ningún descuento (DEC-18).
          - ``existe_tramo``: True si la cantidad cae en un tramo definido.

    No guarda nada ni toca la base de datos más allá de leer los tramos.
    """
    from decimal import Decimal, ROUND_HALF_UP

    from . import selectors

    precio_base = Decimal(precio_base or 0)
    cantidad = int(cantidad or 0)
    # Se busca el tramo por RANGO (tenga o no cifra) y se aplica el
    # porcentaje solo si existe. Una sola fórmula, sin duplicarla aquí.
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
# VM-19 (JODS-113) · Documentos
# ═══════════════════════════════════════════════════════════════════════
#
# DEC-09: sube el Administrador; el mayorista solo consulta y descarga.
# DEC-10: el archivo va al almacén privado, nunca a MEDIA_ROOT.
#
# La validación vive aquí y no en el formulario porque una misma regla tiene
# que valer también si mañana se sube desde la API o desde un comando. El
# formulario además la llama, para dar el error en el campo.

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
#
# RN-VM-06: «24–48 horas hábiles». VM-16 dejó el cálculo puro en
# `festivos.py`; aquí se decide CÓMO se presenta, que es lo que esta historia
# añade. Tres decisiones:
#
# 1. No se prometen plazos garantizados. Se dice la ventana y se añade que es
#    orientativa: un plazo que se incumple es peor que uno que no se prometió.
# 2. Si el calendario está vacío, se avisa. El cálculo solo descuenta fines de
#    semana; sin ese aviso, la fecha parecería exacta.
# 3. Una solicitud ya decidida NO muestra plazo: ya se respondió y seguir
#    enseñando «responderemos entre el X y el Y» confunde.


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
    # Se cuentan los días hábiles que FALTAN, sin contar hoy: si el máximo es
    # mañana y mañana es hábil, queda 1 día. Contar el propio día de hoy
    # inflaría el número y haría que el indicador nunca llegara a 0.
    suma = 0
    fecha = hoy
    conjunto = festivos.conjunto_festivos(hoy.year, hoy.year + 1)
    while fecha < plazo["hasta"]:
        fecha += timedelta(days=1)
        if festivos.es_habil(fecha, conjunto):
            suma += 1
    return suma


# ═══════════════════════════════════════════════════════════════════════
# VM-18 (alternativa A) · Cálculo de precio de referencia en pantalla
# ═══════════════════════════════════════════════════════════════════════
#
# Esta función NO es una segunda fórmula de precios: llama a
# `precio_con_tramo`, que es la única que existe. Lo que añade es la
# INTERPRETACIÓN del resultado para una pantalla, que es justo lo que la
# plantilla no debe hacer (una plantilla con condicionales comerciales es
# una regla de negocio escondida en HTML).
#
# DEC-03: todo lo que devuelve está pensado para mostrarse como referencia.
# DEC-18: sin porcentaje no se calcula nada y se dice explícitamente.

# Situaciones que la pantalla debe distinguir. Son tres, no dos:
#   APLICADO   → hay tramo y hay cifra.
#   SIN_CIFRA  → hay tramo definido pero nadie le puso porcentaje (DEC-18).
#   SIN_TRAMO  → la cantidad no llega al primer tramo (o no hay tramos).
SITUACION_APLICADO = "APLICADO"
SITUACION_SIN_CIFRA = "SIN_CIFRA"
SITUACION_SIN_TRAMO = "SIN_TRAMO"


def desglose_precio_referencia(variante, cantidad):
    """Traduce el cálculo de precios a algo que una plantilla pueda pintar.

    Args:
        variante: `core.VarianteProducto` ya disponible.
        cantidad: unidades (entero ≥ 1, ya validado por el formulario).

    Returns:
        dict con:
          - ``precio_base``: precio unitario sin descuento. Sale SIEMPRE de
            `variante.precio_final`, nunca de la petición.
          - ``precio_unitario``, ``total``, ``porcentaje``, ``tramo``: del
            servicio de precios, sin recalcular.
          - ``situacion``: una de las tres constantes.
          - ``mensaje``: frase para la pantalla.
          - ``primer_tramo``: el tramo de menor mínima, para poder decir
            «desde X unidades» leyéndolo de la configuración.
    """
    precio_base = variante.precio_final
    resultado = precio_con_tramo(precio_base, cantidad)

    datos = dict(resultado)
    datos["precio_base"] = precio_base
    datos["primer_tramo"] = selectors.primer_tramo_definido()

    if resultado["calculado"]:
        datos["situacion"] = SITUACION_APLICADO
        datos["mensaje"] = (
            f"Se aplica el tramo «{resultado['tramo'].nombre}» "
            f"({resultado['tramo'].rango_display} unidades) con un "
            f"{resultado['porcentaje']:.2f} % de descuento de referencia."
        )
    elif resultado["existe_tramo"]:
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
