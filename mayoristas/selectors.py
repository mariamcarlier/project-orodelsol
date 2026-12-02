"""Selectores del canal B2B: SOLO lectura.

Un selector no escribe, no valida ni lanza reglas de negocio: devuelve datos
ya preparados para una vista. Así las consultas quedan en un único sitio y la
vista no arma querysets a mano.
"""

from django.contrib.auth import get_user_model
from django.db.models import Count, Q

from .models import (
    ClienteMayorista,
    CondicionComercialMayorista,
    ObservacionComercial,
    SolicitudCotizacion,
    SolicitudMayorista,
    normalizar_nit,
)

MENSAJE_REGULARIZACION_MAYORISTA = (
    "Tu cuenta mayorista requiere regularización comercial antes de utilizar "
    "esta funcionalidad. Contacta con administración."
)


def solicitud_activa_de(usuario):
    """Solicitud PENDIENTE o APROBADA del usuario, o None si no tiene.

    Es la consulta que decide si alguien puede volver a solicitar. Solo tiene
    sentido con un usuario autenticado.
    """
    if not getattr(usuario, "is_authenticated", False):
        return None
    return (
        SolicitudMayorista.objects.activas()
        .filter(usuario=usuario)
        .order_by("-creado_en")
        .first()
    )


def ultima_solicitud_de(usuario):
    """La solicitud más reciente del usuario, sea cual sea su estado.

    Es la que se muestra en «Estado de mi solicitud»: si la última fue
    rechazada, hay que poder enseñar el motivo y el enlace para volver a
    solicitar.
    """
    if not getattr(usuario, "is_authenticated", False):
        return None
    return (
        SolicitudMayorista.objects.filter(usuario=usuario)
        .order_by("-creado_en")
        .first()
    )


def puede_solicitar(usuario, solicitud=None):
    """Datos de decisión para la vista de solicitud, sin lógica duplicada.

    Devuelve un diccionario con:
      - ``puede``: si el formulario debe mostrarse.
      - ``motivo``: por qué no, con el texto que se enseña en pantalla.
      - ``solicitud``: la solicitud activa que bloquea, si la hay.

    Nota: **no** decide por rol. Que el rol sea o no CLIENTE se comprueba en la
    vista con `Usuario.rol_efectivo`, porque es una regla de acceso y no de
    datos.
    """
    activa = solicitud if solicitud is not None else solicitud_activa_de(usuario)
    if activa is None:
        return {"puede": True, "motivo": "", "solicitud": None}
    if activa.estado == SolicitudMayorista.Estado.PENDIENTE:
        motivo = "Tu solicitud está en revisión."
    else:
        motivo = "Tu acceso mayorista ya está aprobado."
    return {"puede": False, "motivo": motivo, "solicitud": activa}


# ═══════════════════════════════════════════════════════════════════════
# VM-02 (JODS-96) · Bandeja de verificación
# ═══════════════════════════════════════════════════════════════════════

ESTADOS_FILTRO = (
    SolicitudMayorista.Estado.PENDIENTE,
    SolicitudMayorista.Estado.APROBADA,
    SolicitudMayorista.Estado.RECHAZADA,
)


def bandeja_solicitudes(estado=None, busqueda=""):
    """Solicitudes para la bandeja de verificación, ya ordenadas.

    Args:
        estado: uno de los códigos de `ESTADOS_FILTRO`; cualquier otro valor o
            vacío devuelve todas.
        busqueda: texto libre que se compara con nombre comercial, NIT,
            ciudad y correo del solicitante. Los filtros se combinan con AND.

    Returns:
        QuerySet con `select_related("usuario")` y `revisado_por` precargados,
        para que la tabla no dispare una consulta por fila.
    """
    consulta = SolicitudMayorista.objects.select_related("usuario", "revisado_por")

    if estado in ESTADOS_FILTRO:
        consulta = consulta.filter(estado=estado)

    texto = (busqueda or "").strip()
    if texto:
        consulta = consulta.filter(
            Q(nombre_comercial__icontains=texto)
            | Q(nit__icontains=texto)
            | Q(ciudad__icontains=texto)
            | Q(correo__icontains=texto)
            | Q(usuario__email__icontains=texto)
        )

    return consulta


def resumen_bandeja():
    """Cuántas solicitudes hay en cada estado, para las pestañas de la bandeja.

    Un solo agregado en lugar de tres `count()`: la bandeja enseña siempre los
    tres números aunque esté filtrando por uno.
    """
    conteo = dict(
        SolicitudMayorista.objects.values_list("estado")
        .annotate(total=Count("pk"))
        .values_list("estado", "total")
    )
    resumen = {clave: conteo.get(clave, 0) for clave in ESTADOS_FILTRO}
    resumen["TODAS"] = sum(resumen.values())
    return resumen


def solicitud_para_revision(pk):
    """Una solicitud concreta con lo necesario para revisarla, o None.

    Devuelve None en lugar de lanzar `DoesNotExist`: la vista decide si eso es
    un 404. Se precargan usuario y revisor para no repetir consultas.
    """
    return (
        SolicitudMayorista.objects.select_related("usuario", "revisado_por")
        .filter(pk=pk)
        .first()
    )


# ═══════════════════════════════════════════════════════════════════════
# VM-16 (JODS-110) · Tramos de precio de referencia
# ═══════════════════════════════════════════════════════════════════════


def tramos_de_referencia():
    """Tramos activos, ordenados por cantidad mínima.

    Incluye los que NO tienen porcentaje: la pantalla debe poder distinguir
    «tramo definido pero sin cifra» de «tramo inexistente».
    """
    from .models import TramoPrecioReferencia

    return TramoPrecioReferencia.objects.filter(activo=True).order_by(
        "cantidad_minima"
    )


def tramos_configurados():
    """Solo los tramos ACTIVOS y CON porcentaje: los únicos aplicables.

    Es el selector que consulta el catálogo antes de decidir si puede mostrar
    un precio con descuento. Si devuelve vacío, no se calcula nada (DEC-18).
    """
    from .models import TramoPrecioReferencia

    return TramoPrecioReferencia.objects.filter(
        activo=True, porcentaje__isnull=False
    ).order_by("cantidad_minima")


def hay_tramos_configurados():
    """True si existe al menos un tramo aplicable.

    Se usa en las plantillas para decidir entre enseñar los porcentajes o el
    aviso «Tramos pendientes de configuración» (DEC-18).
    """
    return tramos_configurados().exists()


def tramo_para_cantidad(cantidad):
    """Tramo aplicable a una cantidad, o None.

    Devuelve None en dos casos distintos:
    - no hay ningún tramo configurado (DEC-18), o
    - la cantidad no cae en ningún rango definido.

    Solo considera tramos ACTIVOS CON porcentaje: un tramo sin cifra no es aplicable y hacerlo pasar por aquí obligaría al consumidor a comprobar el porcentaje otra vez. Para saber si la cantidad cae en un tramo definido aunque todavía no tenga cifra, existe `tramo_definido_para_cantidad`.

    No calcula precios: solo elige el tramo. El cálculo vive en el servicio.
    """
    if not cantidad or cantidad < 1:
        return None
    for tramo in tramos_configurados():
        if tramo.cantidad_maxima is None:
            if cantidad >= tramo.cantidad_minima:
                return tramo
        elif tramo.cantidad_minima <= cantidad <= tramo.cantidad_maxima:
            return tramo
    return None

def tramo_definido_para_cantidad(cantidad, *, solo_configurados=False):
    """Tramo cuyo RANGO contiene la cantidad, tenga porcentaje o no.

    Existe por una diferencia que la pantalla de VM-03 (JODS-97) necesita distinguir y
    que `tramo_para_cantidad` no puede expresar:    

    - «no hay ningún tramo definido para 5 unidades» → el mínimo del primer tramo se lee de la configuración y se avisa de que no se alcanza.
    - «hay un tramo definido para 25 unidades, pero nadie le puso cifra» → precio base y «Sin descuento definido» (DEC-18).

    Args:
        cantidad: unidades.
        solo_configurados: si es True, solo devuelve tramos con porcentaje
            (equivale a `tramo_para_cantidad`, pero como una sola consulta).

    No calcula precios.
    """
    if not cantidad or cantidad < 1:
        return None
    consulta = tramos_configurados() if solo_configurados else tramos_de_referencia()
    for tramo in consulta:
        if tramo.cantidad_maxima is None:
            if cantidad >= tramo.cantidad_minima:
                return tramo
        elif tramo.cantidad_minima <= cantidad <= tramo.cantidad_maxima:
            return tramo
    return None


def primer_tramo_definido():
    """El tramo de menor cantidad mínima, tenga o no porcentaje.

    De aquí sale el «mínimo del primer tramo» que la pantalla muestra cuando la cantidad pedida no alcanza ninguno. Se lee de la configuración a propósito: escribir «10» en una plantilla sería una segunda fuente de verdad que se desincroniza en cuanto se cambie el tramo.
    """
    return tramos_de_referencia().first()


def condicion_comercial_de(cliente):
    """Condición comercial particular del `ClienteMayorista`, o None."""
    if cliente is None or not getattr(cliente, "pk", None):
        return None
    return (
        CondicionComercialMayorista.objects.select_related("cliente", "actualizado_por")
        .filter(cliente=cliente)
        .first()
    )


def condicion_comercial_vigente_de(cliente, fecha=None):
    """Devuelve la condición individual solo si el cliente y la condición están vigentes."""
    if cliente is None or not getattr(cliente, "esta_activo", False):
        return None
    condicion = condicion_comercial_de(cliente)
    if condicion is None or not condicion.es_vigente(fecha=fecha):
        return None
    return condicion

# ═══════════════════════════════════════════════════════════════════════
# VM-03 (JODS-97) · Catálogo mayorista
# ═══════════════════════════════════════════════════════════════════════
#
# DEC-01: disponible ≡ al menos UNA variante ACTIVA con stock > 0. Los
# productos sin disponibilidad se EXCLUYEN del catálogo B2B. No se dice
# «en fabricación» ni se promete nada que no esté en stock.
#
# Q-01 (precio): `VarianteProducto.precio_final` es una @property
# (`producto.precio + precio_adicional`), así que NO se puede agregar en SQL.
# Se reproduce la misma suma con `Min("producto__precio") + Min(
# "precio_adicional")` sobre las variantes disponibles. Es la misma fórmula,
# escrita de forma que la base de datos pueda calcularla; no se añade ningún
# recargo ni se altera el cálculo comercial.
#
# `core` NO se modifica: este selector solo lee.

def _variantes_disponibles():
    """Variantes que cuentan para «disponible»: activas y con stock."""
    from core.models import VarianteProducto

    return VarianteProducto.objects.filter(activa=True, stock__gt=0)


def catalogo_mayorista(busqueda=""):
    """Productos con al menos una variante disponible, con su precio «Desde».

    Args:
        busqueda: texto libre sobre nombre, detalle o colección.

    Returns:
        QuerySet de `core.Producto` visibles públicamente, con al menos una
        variante disponible, anotado con:
          - ``variantes_disponibles``: cuántas variantes activas con stock hay.
          - ``precio_desde``: el menor `precio_final` entre ellas (Decimal).

        Se ordena por `precio_desde` ascendente y luego por nombre, para que el catálogo sea estable entre cargas.
    """
    from django.db.models import Count, F, Min, Q

    from core.models import Producto

    productos = (
        Producto.objects.publicos()
        .filter(variantes__activa=True, variantes__stock__gt=0)
        .annotate(
            variantes_disponibles=Count(
                "variantes",
                filter=Q(variantes__activa=True, variantes__stock__gt=0),
                distinct=True,
            ),
            precio_desde=Min(
                F("precio") + F("variantes__precio_adicional"),
                filter=Q(variantes__activa=True, variantes__stock__gt=0),
            ),
        )
        .select_related("coleccion")
        .distinct()
    )

    texto = (busqueda or "").strip()
    if texto:
        productos = productos.filter(
            Q(nombre__icontains=texto)
            | Q(detalle__icontains=texto)
            | Q(coleccion__nombre__icontains=texto)
        )

    return productos.order_by("precio_desde", "nombre")


def producto_mayorista(pk):
    """Producto del catálogo B2B por id, o None si no es visible/disponible.

    Se usa en la ficha y al cotizar: un producto que dejó de estar disponible
    no debe poder pedirse. Devolver None (y no lanzar) deja la decisión a la
    vista, igual que en el resto del módulo.
    """
    if not pk:
        return None
    return catalogo_mayorista().filter(pk=pk).first()


def variantes_disponibles_de(producto):
    """Variantes activas con stock de un producto, ordenadas por precio final.

    Es la lista que se ofrece al cotizar. La ordenación se hace en Python
    porque `precio_final` es una propiedad, y el número de variantes por
    producto es pequeño.
    """
    return sorted(
        _variantes_disponibles()
        .filter(producto=producto)
        .select_related("producto", "talla", "material"),
        key=lambda variante: (variante.precio_final, variante.sku),
    )

def tiene_acceso_b2b(usuario):
    """True si el usuario puede usar las funciones B2B (DEC-08).

    La regla, en un solo sitio:

    - Administración: sí. Revisa y da soporte, y no depende de una solicitud.
    - Rol MAYORISTA: sí. `aprobar_solicitud()` lo asigna al aprobar y no existe otra vía para llegar a él, así que el rol es la prueba de que la solicitud se aprobó (ver el docstring de ese servicio).
    - Cualquier otro: no. Un rol CLIENTE que tenga una solicitud PENDIENTE o RECHAZADA no entra.

    Se expone aquí y no como mixin de vista porque es una regla de negocio que también necesitan las plantillas y las pruebas, no solo el `dispatch`.
    """
    if not getattr(usuario, "is_authenticated", False):
        return False
    return usuario.rol_efectivo in ("MAYORISTA", "ADMIN")


# ═══════════════════════════════════════════════════════════════════════
# ClienteMayorista · Anclaje comercial e informe de inconsistencias
# ═══════════════════════════════════════════════════════════════════════


def cliente_mayorista_de(usuario):
    """Devuelve el `ClienteMayorista` asociado al usuario, o None si no existe."""
    if not getattr(usuario, "is_authenticated", False):
        return None
    return (
        ClienteMayorista.objects.select_related(
            "usuario", "solicitud_origen", "aprobado_por"
        )
        .filter(usuario=usuario)
        .first()
    )


def cliente_mayorista_activo_de(usuario):
    """Devuelve el `ClienteMayorista` en estado ACTIVO del usuario, o None.

    Guarda para las nuevas operaciones comerciales que exigen anclaje vigente
    (Casos B sin anclaje conservan VM-03 pero quedan protegidos aquí).
    """
    cliente = cliente_mayorista_de(usuario)
    if cliente is None or not cliente.esta_activo:
        return None
    return cliente


ESTADOS_CLIENTE_FILTRO = (
    ClienteMayorista.EstadoComercial.ACTIVO,
    ClienteMayorista.EstadoComercial.SUSPENDIDO,
)


def listar_clientes_mayoristas(estado="", busqueda=""):
    """Directorio de clientes mayoristas con filtro por estado y búsqueda."""
    consulta = ClienteMayorista.objects.select_related(
        "usuario", "solicitud_origen", "aprobado_por"
    )
    estado_norm = (estado or "").upper()
    if estado_norm in ESTADOS_CLIENTE_FILTRO:
        consulta = consulta.filter(estado_comercial=estado_norm)

    texto = (busqueda or "").strip()
    if texto:
        consulta = consulta.filter(
            Q(nombre_comercial__icontains=texto)
            | Q(nit__icontains=texto)
            | Q(representante_legal__icontains=texto)
            | Q(ciudad__icontains=texto)
            | Q(correo__icontains=texto)
            | Q(usuario__email__icontains=texto)
        )
    return consulta.order_by("nombre_comercial", "pk")


def resumen_clientes_mayoristas():
    """Conteo agregado de clientes mayoristas por estado comercial."""
    conteo = dict(
        ClienteMayorista.objects.values_list("estado_comercial")
        .annotate(total=Count("pk"))
        .values_list("estado_comercial", "total")
    )
    resumen = {clave: conteo.get(clave, 0) for clave in ESTADOS_CLIENTE_FILTRO}
    resumen["TODOS"] = sum(resumen.values())
    return resumen


def cliente_para_ficha(pk):
    """Un `ClienteMayorista` con sus relaciones precargadas para la ficha 360°, o None."""
    return (
        ClienteMayorista.objects.select_related(
            "usuario", "solicitud_origen", "aprobado_por"
        )
        .filter(pk=pk)
        .first()
    )


def informe_inconsistencias_mayoristas():
    """Genera un informe de solo lectura sobre Casos A, B y C sin exponer PII.

    Solo devuelve cantidades e identificadores técnicos (`usuario_id`,
    `solicitud_id`, `cliente_id`, estados/tipos) necesarios para auditoría y
    resolución administrativa manual.
    """
    Usuario = get_user_model()
    informe = {
        "caso_a_pendientes_anclaje": [],
        "caso_a_con_anclaje": [],
        "caso_b_mayoristas_sin_solicitud": [],
        "caso_c_contradictorios": [],
    }

    clientes_por_usuario = {
        c.usuario_id: c for c in ClienteMayorista.objects.all().order_by("pk")
    }
    nits_activos = {
        normalizar_nit(c.nit): c.usuario_id
        for c in clientes_por_usuario.values()
        if c.estado_comercial == ClienteMayorista.EstadoComercial.ACTIVO
    }

    aprobadas_por_usuario = {}
    for solicitud in SolicitudMayorista.objects.filter(
        estado=SolicitudMayorista.Estado.APROBADA
    ).order_by("pk"):
        aprobadas_por_usuario.setdefault(solicitud.usuario_id, []).append(solicitud)

    usuarios_aprobados = {
        u.pk: u for u in Usuario.objects.filter(pk__in=aprobadas_por_usuario.keys())
    }

    for usuario_id, solicitudes in aprobadas_por_usuario.items():
        usuario = usuarios_aprobados.get(usuario_id)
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
                informe["caso_a_con_anclaje"].append(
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

        if usuario.rol != "MAYORISTA" and not usuario.es_administrador:
            informe["caso_c_contradictorios"].append(
                {
                    "tipo": "solicitud_aprobada_con_rol_incoherente",
                    "usuario_id": usuario_id,
                    "solicitud_ids": [solicitud.pk],
                    "rol_actual": usuario.rol,
                }
            )
            continue

        nit_limpio = normalizar_nit(solicitud.nit)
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

        informe["caso_a_pendientes_anclaje"].append(
            {
                "usuario_id": usuario_id,
                "solicitud_id": solicitud.pk,
            }
        )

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

    usuarios_clientes = {
        u.pk: u for u in Usuario.objects.filter(pk__in=clientes_por_usuario.keys())
    }
    for usuario_id, cliente in clientes_por_usuario.items():
        usuario = usuarios_clientes.get(usuario_id)
        if usuario is not None and usuario.rol == "CLIENTE" and not usuario.is_superuser:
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
        "caso_a_pendientes_anclaje": len(informe["caso_a_pendientes_anclaje"]),
        "caso_a_con_anclaje": len(informe["caso_a_con_anclaje"]),
        "caso_b_mayoristas_sin_solicitud": len(
            informe["caso_b_mayoristas_sin_solicitud"]
        ),
        "caso_c_contradictorios": len(informe["caso_c_contradictorios"]),
    }
    return informe


# ═══════════════════════════════════════════════════════════════════════
# VM-18 (JODS-112) · Observaciones comerciales internas (solo lectura)
# ═══════════════════════════════════════════════════════════════════════


def observaciones_de_cliente(cliente):
    """Devuelve las observaciones internas de un `ClienteMayorista`, recientes primero."""
    if cliente is None or not getattr(cliente, "pk", None):
        return ObservacionComercial.objects.none()
    return (
        ObservacionComercial.objects.filter(cliente=cliente)
        .select_related("autor", "cotizacion")
        .order_by("-creado_en", "-pk")
    )


def observaciones_de_cotizacion(cotizacion):
    """Observaciones internas vinculadas a una solicitud de cotización concreta."""
    if cotizacion is None or not getattr(cotizacion, "pk", None):
        return ObservacionComercial.objects.none()
    return (
        ObservacionComercial.objects.filter(cotizacion=cotizacion)
        .select_related("autor")
        .order_by("-creado_en", "-pk")
    )


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-98) · Solicitudes de cotización personalizada (solo lectura)
# ═══════════════════════════════════════════════════════════════════════

ESTADOS_COTIZACION_FILTRO = (
    SolicitudCotizacion.Estado.PENDIENTE,
    SolicitudCotizacion.Estado.EN_REVISION,
    SolicitudCotizacion.Estado.ATENDIDA,
    SolicitudCotizacion.Estado.CERRADA,
)


def variantes_mayoristas_disponibles():
    """Variantes activas con stock de productos activos (mismo criterio que VM-03)."""
    from core.models import VarianteProducto

    return (
        VarianteProducto.objects.filter(
            activa=True,
            stock__gt=0,
            producto__activo=True,
        )
        .select_related("producto", "talla", "material")
        .order_by("producto__nombre", "sku")
    )


def cotizaciones_de_cliente(cliente):
    """Solicitudes de cotización de un `ClienteMayorista`, recientes primero."""
    if cliente is None or not getattr(cliente, "pk", None):
        return SolicitudCotizacion.objects.none()
    return (
        SolicitudCotizacion.objects.filter(cliente=cliente)
        .select_related("cliente", "atendido_por")
        .prefetch_related(
            "items__variante__producto",
            "items__variante__talla",
            "items__variante__material",
        )
        .order_by("-creado_en", "-pk")
    )


def cotizacion_de_usuario(usuario, pk):
    """Devuelve la cotización `pk` SOLO si pertenece al usuario autenticado."""
    if not getattr(usuario, "is_authenticated", False):
        return None
    return (
        SolicitudCotizacion.objects.filter(pk=pk, cliente__usuario=usuario)
        .select_related("cliente", "atendido_por")
        .prefetch_related(
            "items__variante__producto",
            "items__variante__talla",
            "items__variante__material",
        )
        .first()
    )


def listar_cotizaciones_bandeja(estado="", busqueda=""):
    """Listado filtrable de solicitudes de cotización para el panel comercial."""
    consulta = (
        SolicitudCotizacion.objects.select_related(
            "cliente", "cliente__usuario", "atendido_por"
        )
        .prefetch_related("items")
        .order_by("-creado_en", "-pk")
    )
    estado_norm = (estado or "").upper()
    if estado_norm in ESTADOS_COTIZACION_FILTRO:
        consulta = consulta.filter(estado=estado_norm)

    texto = (busqueda or "").strip()
    if texto:
        filtro = (
            Q(cliente__nombre_comercial__icontains=texto)
            | Q(cliente__nit__icontains=texto)
            | Q(cliente__correo__icontains=texto)
            | Q(notas_cliente__icontains=texto)
        )
        if texto.isdigit():
            filtro = filtro | Q(pk=int(texto))
        consulta = consulta.filter(filtro)
    return consulta


def resumen_cotizaciones_bandeja():
    """Conteo de solicitudes de cotización por estado para tarjetas de resumen."""
    conteo = dict(
        SolicitudCotizacion.objects.values_list("estado")
        .annotate(total=Count("pk"))
        .values_list("estado", "total")
    )
    resumen = {clave: conteo.get(clave, 0) for clave in ESTADOS_COTIZACION_FILTRO}
    resumen["TODOS"] = sum(resumen.values())
    return resumen


def cotizacion_para_panel(pk):
    """Detalle completo de una `SolicitudCotizacion` para el equipo comercial."""
    return (
        SolicitudCotizacion.objects.select_related(
            "cliente", "cliente__usuario", "atendido_por"
        )
        .prefetch_related(
            "items__variante__producto",
            "items__variante__talla",
            "items__variante__material",
        )
        .filter(pk=pk)
        .first()
    )