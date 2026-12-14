"""Vistas del canal B2B.

VM-01 (JODS-95): registro de la solicitud de acceso mayorista y consulta de su estado.

Decisión DEC-05 (evolución en ADR 0004): originalmente la consulta vivía aislada en `/mayoristas/solicitud/` para no acoplar `usuarios`. Posteriormente `usuarios/secciones.py` incorporó `url_name` como cadena de texto opcional, conectando las tarjetas de «Mi cuenta» (`empresa`, `solicitud`, `cotizaciones`) hacia `mayoristas` sin que `usuarios` importe este módulo.

VM-02 (JODS-96): bandeja de verificación, ficha de revisión y decisión (aprobar / rechazar).

DEC-04 (evolución en ADR 0004): las vistas operativas siguen viviendo en `mayoristas` y se integran en `/panel-admin/` mediante el registro extensible `tipo="vista"` de `core/dashboard.py` (`mayoristas/apps.py`), manteniendo intacta la independencia de `core`.

DEC-06: los cambios de estado son POST. Un GET sobre las rutas de decisión devuelve 405 aunque quien lo pida tenga permiso, para que ni un enlace, ni una precarga del navegador, ni un rastreador aprueben nada por accidente.

DEC-07: los permisos son propios del módulo (`ver_bandeja_solicitudesmayoristas` y `gestionar_solicitudesmayoristas`). No se exige `is_staff` ni se conceden permisos administrativos generales: una cuenta de revisión puede ser una cuenta normal que solo tenga esos dos. La decisión nunca toca `is_staff` ni `is_superuser`.
"""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django.views.generic import DetailView, TemplateView, View

from core.dashboard import contexto_panel, tiene_acceso_panel

from . import selectors, servicios
from .forms import (
    CalculoPrecioMayoristaForm,
    ClienteMayoristaForm,
    CondicionComercialMayoristaForm,
    GestionCotizacionForm,
    ItemCotizacionFormSet,
    ObservacionComercialForm,
    RechazoSolicitudForm,
    SolicitudCotizacionForm,
    SolicitudMayoristaForm,
)
from .models import ClienteMayorista, SolicitudCotizacion, SolicitudMayorista
from .servicios import (
    actualizar_cliente_mayorista,
    aprobar_solicitud,
    crear_solicitud_cotizacion,
    gestionar_solicitud_cotizacion,
    guardar_condicion_comercial,
    rechazar_solicitud,
    registrar_observacion,
    registrar_solicitud,
)


def _migas(*ultimas):
    """Migas de pan: Inicio › [página actual]."""
    migas = [("Inicio", reverse("core:inicio"))]
    for texto in ultimas:
        migas.append((texto, None))
    return migas


@login_required
@require_http_methods(["GET", "POST"])
def solicitar_acceso(request):
    """Formulario de registro del mayorista.

    Quien ya tiene una solicitud activa no vuelve a verlo: se le manda a la
    página de estado, que le explica en qué punto está. Un administrador
    tampoco registra solicitudes.
    """
    usuario = request.user

    if usuario.es_administrador:
        messages.info(
            request,
            "Tu cuenta es de administración: no necesita solicitud de acceso mayorista.",
        )
        return redirect("usuarios:perfil")

    decision = selectors.puede_solicitar(usuario)
    if not decision["puede"]:
        messages.info(request, decision["motivo"])
        return redirect("mayoristas:mi_solicitud")

    if request.method == "POST":
        form = SolicitudMayoristaForm(request.POST)
        if form.is_valid():
            try:
                registrar_solicitud(usuario, form.cleaned_data)
            except ValidationError as exc:
                # El servicio devuelve mensajes ya redactados para la pantalla.
                form.add_error(None, exc.messages if hasattr(exc, "messages") else exc)
            else:
                messages.success(
                    request,
                    "Recibimos tu solicitud. Te avisaremos por correo cuando la revisemos.",
                )
                return redirect("mayoristas:mi_solicitud")
    else:
        form = SolicitudMayoristaForm()

    return render(
        request,
        "mayoristas/solicitar.html",
        {
            "form": form,
            "breadcrumbs": _migas("Solicitud de acceso"),
        },
    )


@login_required
def mi_solicitud(request):
    """Estado de la solicitud del usuario autenticado (nunca la de otro).

    No recibe identificador por URL: la búsqueda se hace siempre con
    `request.user`. Así no existe forma de pedir la solicitud de otra persona
    cambiando un número (acceso horizontal).
    """
    solicitud = selectors.ultima_solicitud_de(request.user)
    return render(
        request,
        "mayoristas/mi_solicitud.html",
        {
            "solicitud": solicitud,
            "puede_volver_a_solicitar": (
                solicitud is not None and solicitud.estado == "RECHAZADA"
            ),
            "plazo": servicios.plazo_de(solicitud),
            "breadcrumbs": _migas("Estado de mi solicitud"),
        },
    )


# ═══════════════════════════════════════════════════════════════════════
# VM-02 (JODS-96) · Bandeja de verificación y decisión
# ═══════════════════════════════════════════════════════════════════════

PERMISO_VER = "mayoristas.ver_bandeja_solicitudesmayoristas"
PERMISO_GESTIONAR = "mayoristas.gestionar_solicitudesmayoristas"
PERMISO_VER_DOCUMENTOS = "mayoristas.view_documentosolicitud"
PERMISO_SUBIR_DOCUMENTOS = "mayoristas.add_documentosolicitud"
PERMISO_VER_CLIENTES = "mayoristas.view_clientemayorista"
PERMISO_EDITAR_CLIENTES = "mayoristas.change_clientemayorista"
PERMISO_VER_CONDICION = "mayoristas.view_condicioncomercialmayorista"
PERMISO_CREAR_CONDICION = "mayoristas.add_condicioncomercialmayorista"
PERMISO_EDITAR_CONDICION = "mayoristas.change_condicioncomercialmayorista"
PERMISO_VER_OBSERVACIONES = "mayoristas.view_observacioncomercial"
PERMISO_CREAR_OBSERVACIONES = "mayoristas.add_observacioncomercial"
PERMISO_VER_COTIZACIONES = "mayoristas.view_solicitudcotizacion"
PERMISO_GESTIONAR_COTIZACIONES = "mayoristas.gestionar_solicitudescotizacion"


def _puede_gestionar_condicion(usuario, condicion=None):
    """Permiso explícito para configurar condiciones comerciales individuales (VM-16).

    `view_clientemayorista` y `view_condicioncomercialmayorista` nunca conceden
    escritura. Si ya existe una condición, actualizarla exige
    `change_condicioncomercialmayorista`.
    """
    if not getattr(usuario, "is_authenticated", False):
        return False
    if condicion is None:
        return usuario.has_perm(PERMISO_CREAR_CONDICION) or usuario.has_perm(
            PERMISO_EDITAR_CONDICION
        )
    return usuario.has_perm(PERMISO_EDITAR_CONDICION)


class BandejaPermissionMixin(LoginRequiredMixin, PermissionRequiredMixin):
    """Exige sesión iniciada y el permiso del módulo, en ese orden.

    El orden importa: un visitante anónimo debe acabar en el login (302) y no
    en un 403, porque un 403 le confirmaría que la página existe. Quien ya
    entró pero no tiene permiso recibe 403, nunca una redirección silenciosa
    que parezca un error de la aplicación.

    La distinción se deja EN MANOS DE DJANGO (`AccessMixin.handle_no_permission`)
    en lugar de fijar `raise_exception = True`: con esa bandera activa,
    `LoginRequiredMixin` también lanzaba 403 al anónimo. Django ya hace lo que
    queremos: si no hay sesión, redirige al login con `?next=`; si hay sesión
    pero falta el permiso, lanza `PermissionDenied` (403).

    El permiso se exige tanto para VER como para DECIDIR; decidir además
    requiere `gestionar`, que se comprueba en cada vista de acción.
    """

    permission_required = PERMISO_VER


def _migas_bandeja(*ultimas):
    """Migas: Inicio › Solicitudes de mayoristas › [página actual]."""
    migas = [
        ("Inicio", reverse("core:inicio")),
        ("Solicitudes de mayoristas", reverse("mayoristas:bandeja")),
    ]
    for texto in ultimas:
        migas.append((texto, None))
    return migas


class BandejaSolicitudesView(BandejaPermissionMixin, TemplateView):
    """Listado de solicitudes con filtro por estado y búsqueda libre.

    Las tres cifras se muestran siempre, incluso filtrando: quien revisa
    necesita saber cuántas quedan pendientes sin tener que volver a «todas».
    """

    template_name = "mayoristas/bandeja.html"
    permission_required = PERMISO_VER

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        estado_filtro = (self.request.GET.get("estado") or "").upper()
        busqueda = self.request.GET.get("q") or ""

        # VM-04: el plazo se adjunta a cada solicitud (no a un dict aparte)
        # para que la plantilla no necesite un filtro de búsqueda por clave.
        solicitudes = list(selectors.bandeja_solicitudes(estado_filtro, busqueda))
        for solicitud in solicitudes:
            solicitud.plazo = servicios.plazo_de(solicitud)

        contexto.update(
            {
                **contexto_panel(self.request, "solicitudes_mayoristas"),
                "solicitudes": solicitudes,
                "resumen": selectors.resumen_bandeja(),
                "estado_filtro": (
                    estado_filtro if estado_filtro in selectors.ESTADOS_FILTRO else ""
                ),
                "busqueda": busqueda,
                "estados": SolicitudMayorista.Estado.choices,
                "puede_gestionar": self.request.user.has_perm(PERMISO_GESTIONAR),
                "breadcrumbs": _migas_bandeja(),
            }
        )
        return contexto


class DetalleSolicitudView(BandejaPermissionMixin, DetailView):
    """Ficha completa de una solicitud y sus acciones de decisión.

    Solo las PENDIENTES muestran botones: ofrecer una acción que el servicio
    va a rechazar por DEC-08 sería un botón que siempre falla.
    """

    template_name = "mayoristas/revision.html"
    permission_required = PERMISO_VER
    context_object_name = "solicitud"

    def get_object(self, queryset=None):
        solicitud = selectors.solicitud_para_revision(self.kwargs["pk"])
        if solicitud is None:
            raise Http404("La solicitud no existe.")
        return solicitud

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        solicitud = contexto["solicitud"]
        puede_gestionar = self.request.user.has_perm(PERMISO_GESTIONAR)
        contexto.update(
            {
                **contexto_panel(
                    self.request,
                    "solicitudes_mayoristas",
                    migas_extra=[solicitud.nombre_comercial],
                ),
                "puede_gestionar": puede_gestionar,
                "puede_decidir": (
                    puede_gestionar
                    and solicitud.estado == SolicitudMayorista.Estado.PENDIENTE
                ),
                "puede_ver_documentos": _tiene_permiso_lectura_documentos(
                    self.request.user
                ),
                "documentos_count": solicitud.documentos.count(),
                "form_rechazo": RechazoSolicitudForm(),
                "plazo": servicios.plazo_de(solicitud),
                # La cola, corta: tras decidir se sigue con la siguiente sin
                # volver a la bandeja (el POST redirige aquí mismo).
                "solicitudes": self._cola(solicitud),
                "estado_filtro": "",
                "busqueda": "",
                "breadcrumbs": _migas_bandeja(solicitud.nombre_comercial),
            }
        )
        return contexto

    @staticmethod
    def _cola(solicitud, limite=8):
        """Las demás solicitudes pendientes, la más antigua primero."""
        return (
            SolicitudMayorista.objects.filter(
                estado=SolicitudMayorista.Estado.PENDIENTE
            )
            .exclude(pk=solicitud.pk)
            .select_related("usuario")
            .order_by("creado_en")[:limite]
        )


def _ficha_con_error(request, solicitud, formulario, estado_http=400):
    """Vuelve a pintar la ficha con el error del rechazo junto al campo."""
    return render(
        request,
        "mayoristas/revision.html",
        {
            **contexto_panel(
                request,
                "solicitudes_mayoristas",
                migas_extra=[solicitud.nombre_comercial],
            ),
            "solicitud": solicitud,
            "puede_gestionar": True,
            "puede_decidir": solicitud.estado == SolicitudMayorista.Estado.PENDIENTE,
            "puede_ver_documentos": _tiene_permiso_lectura_documentos(request.user),
            "documentos_count": solicitud.documentos.count(),
            "form_rechazo": formulario,
            "solicitudes": DetalleSolicitudView._cola(solicitud),
            "estado_filtro": "",
            "busqueda": "",
            "breadcrumbs": _migas_bandeja(solicitud.nombre_comercial),
        },
        status=estado_http,
    )


class AprobarSolicitudView(BandejaPermissionMixin, View):
    """POST que aprueba una solicitud. Cualquier otro método: 405 (DEC-06)."""

    permission_required = PERMISO_GESTIONAR
    http_method_names = ["post"]

    def post(self, request, pk):
        solicitud = selectors.solicitud_para_revision(pk)
        if solicitud is None:
            raise Http404("La solicitud no existe.")
        try:
            aprobar_solicitud(solicitud, revisor=request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request,
                f"Aprobaste la solicitud de {solicitud.nombre_comercial}. "
                "Le enviamos el aviso a su correo.",
            )
        return redirect("mayoristas:revision", pk=pk)


class RechazarSolicitudView(BandejaPermissionMixin, View):
    """POST que rechaza una solicitud con motivo. Cualquier otro método: 405."""

    permission_required = PERMISO_GESTIONAR
    http_method_names = ["post"]

    def post(self, request, pk):
        solicitud = selectors.solicitud_para_revision(pk)
        if solicitud is None:
            raise Http404("La solicitud no existe.")

        formulario = RechazoSolicitudForm(request.POST)
        if not formulario.is_valid():
            return _ficha_con_error(request, solicitud, formulario)

        try:
            rechazar_solicitud(
                solicitud,
                revisor=request.user,
                motivo=formulario.cleaned_data["motivo"],
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request,
                f"Rechazaste la solicitud de {solicitud.nombre_comercial}. "
                "Le enviamos el motivo a su correo.",
            )
        return redirect("mayoristas:revision", pk=pk)


# ═══════════════════════════════════════════════════════════════════════
# VM-03 (JODS-97) · Catálogo mayorista
# ═══════════════════════════════════════════════════════════════════════
#
# Solo entra quien tiene acceso B2B: rol MAYORISTA aprobado o administración.
# Un CLIENTE no ve precios de referencia ni la existencia del catálogo: recibe 403, no un catálogo vacío, para que no parezca que la tienda está sin producto.
#
# DEC-03: CADA precio que se enseña va acompañado de «Precio de referencia — sujeto a cotización». No es un detalle de diseño: es la regla de negocio.

class AccesoMayoristaMixin(LoginRequiredMixin):
    """Exige sesión y acceso B2B aprobado (DEC-08).

    La regla vive en `selectors.tiene_acceso_b2b()`, no aquí: es una regla de negocio que también consultan las plantillas. Este mixin solo la aplica."""

    raise_exception = False
    permission_denied_message = (
        "Esta sección es solo para cuentas mayoristas aprobadas."
    )

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not selectors.tiene_acceso_b2b(request.user):
            raise PermissionDenied(self.permission_denied_message)
        return super().dispatch(request, *args, **kwargs)


class CatalogoMayoristaView(AccesoMayoristaMixin, TemplateView):
    """Listado de productos disponibles para mayoristas (DEC-01).

    El aviso de «Tramos pendientes de configuración» (DEC-18) se resuelve aquí y no en la plantilla: la plantilla no debe saber si hay tramos, solo pintar lo que recibe.
    """

    template_name = "mayoristas/catalogo.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        busqueda = self.request.GET.get("q", "").strip()
        productos = selectors.catalogo_mayorista(busqueda)
        from mayoristas import selectors as _selectors

        contexto.update(
            {
                "productos": productos,
                "busqueda": busqueda,
                "total": productos.count(),
                "tramos": _selectors.tramos_de_referencia(),
                "hay_tramos": _selectors.hay_tramos_configurados(),
                "breadcrumbs": _migas_bandeja("Catálogo mayorista"),
            }
        )
        return contexto


# ═══════════════════════════════════════════════════════════════════════
# VM-19 (JODS-113) · Documentos de la solicitud
# ═══════════════════════════════════════════════════════════════════════
#
# Tres vistas, tres permisos distintos:
#
#   SubirDocumentoView    → solo ADMINISTRACIÓN (DEC-09).
#   DocumentosSolicitudView → el dueño de la solicitud o administración.
#   DescargarDocumentoView → el dueño de la solicitud o administración.
#
# DEC-10: NINGUNA de ellas construye una URL de archivo. La descarga lee del
# almacén privado y devuelve el contenido con `FileResponse`, así que el
# navegador nunca recibe una ruta que pueda reutilizar sin permiso.


def _tiene_permiso_lectura_documentos(usuario):
    """Permiso de personal para consultar/descargar documentos de solicitudes.

    Nunca sustituye permisos Django por `rol_efectivo == "ADMIN"`. Un empleado
    comercial en un Grupo con `view_documentosolicitud` o
    `ver_bandeja_solicitudesmayoristas` queda autorizado; un usuario sin esos
    permisos recibe 403 aunque tenga `rol="ADMIN"`.
    """
    return bool(
        usuario.is_authenticated
        and (
            usuario.has_perm(PERMISO_VER_DOCUMENTOS)
            or usuario.has_perm(PERMISO_VER)
        )
    )


def _puede_subir_documentos(usuario):
    """Permiso de escritura para adjuntar documentos (DEC-09).

    Exige `add_documentosolicitud` o `gestionar_solicitudesmayoristas`. Un
    permiso de lectura (`ver_bandeja_solicitudesmayoristas` o
    `view_documentosolicitud`) NUNCA concede subida.
    """
    return bool(
        usuario.is_authenticated
        and (
            usuario.has_perm(PERMISO_SUBIR_DOCUMENTOS)
            or usuario.has_perm(PERMISO_GESTIONAR)
        )
    )


def _puede_ver_solicitud(usuario, solicitud):
    """El titular de la solicitud o personal con permiso de lectura."""
    if not getattr(usuario, "is_authenticated", False) or solicitud is None:
        return False
    if solicitud.usuario_id == usuario.pk:
        return True
    return _tiene_permiso_lectura_documentos(usuario)


class DocumentosSolicitudView(LoginRequiredMixin, TemplateView):
    """Lista los documentos de una solicitud con enlaces de descarga."""

    template_name = "mayoristas/documentos.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        usuario = self.request.user
        tiene_permiso_general = _tiene_permiso_lectura_documentos(usuario)
        solicitud = (
            SolicitudMayorista.objects.select_related("usuario")
            .filter(pk=self.kwargs["pk"])
            .first()
        )
        # Evita enumeración de IDs: quien no tiene permiso general recibe 403
        # uniforme tanto si la solicitud es ajena como si el ID no existe.
        if not tiene_permiso_general:
            if solicitud is None or solicitud.usuario_id != usuario.pk:
                raise PermissionDenied("No tiene acceso a esta solicitud.")
        elif solicitud is None:
            raise Http404("La solicitud no existe.")

        from .models import TipoDocumento

        puede_subir = _puede_subir_documentos(usuario)
        volver_a_revision = (
            usuario.has_perm(PERMISO_VER) and solicitud.usuario_id != usuario.pk
        )
        en_panel_admin = (
            solicitud.usuario_id != usuario.pk and tiene_acceso_panel(usuario)
        )
        plantilla_base = (
            "admin_custom/base_dashboard.html" if en_panel_admin else "base.html"
        )
        if en_panel_admin:
            contexto.update(
                contexto_panel(
                    self.request,
                    "solicitudes_mayoristas",
                    migas_extra=[solicitud.nombre_comercial, "Documentos"],
                )
            )
        contexto.update(
            {
                "plantilla_base": plantilla_base,
                "en_panel_admin": en_panel_admin,
                "solicitud": solicitud,
                "documentos": solicitud.documentos.select_related("tipo", "subido_por"),
                "tipos": TipoDocumento.objects.filter(activo=True),
                "puede_subir": puede_subir,
                "volver_a_revision": volver_a_revision,
                "breadcrumbs": _migas_bandeja("Documentos"),
            }
        )
        return contexto


class DescargarDocumentoView(LoginRequiredMixin, View):
    """Entrega un documento **solo** a quien puede ver su solicitud (DEC-10).

    `FileResponse` sirve el archivo desde el almacén privado: el cliente recibe el contenido, nunca una ruta pública ni una URL firmada que pueda
    reenviar. `as_attachment=True` fuerza la descarga en vez de abrirlo en el
    navegador, para que un PDF con scripts no se ejecute en el dominio.
    """

    def get(self, request, pk):
        from .models import DocumentoSolicitud

        usuario = request.user
        tiene_permiso_general = _tiene_permiso_lectura_documentos(usuario)
        documento = (
            DocumentoSolicitud.objects.select_related("solicitud")
            .filter(pk=pk)
            .first()
        )
        # Evita enumeración de IDs y valida pertenencia documento → solicitud.
        if not tiene_permiso_general:
            if (
                documento is None
                or documento.solicitud_id is None
                or documento.solicitud.usuario_id != usuario.pk
            ):
                raise PermissionDenied("No tiene acceso a este documento.")
        elif documento is None or documento.solicitud_id is None:
            raise Http404("El documento no existe.")

        if not documento.archivo:
            raise Http404("El documento no tiene archivo.")

        try:
            archivo = documento.archivo.open("rb")
        except FileNotFoundError as exc:
            # El registro existe pero el archivo no: pasa si se restauró la
            # base de datos sin el volumen privado. Se dice tal cual en vez de
            # devolver un 500 opaco.
            raise Http404(
                "El archivo no está disponible en el almacenamiento."
            ) from exc

        nombre = documento.nombre_original or documento.archivo.name.rsplit("/", 1)[-1]
        respuesta = FileResponse(archivo, as_attachment=True, filename=nombre)
        return respuesta


class SubirDocumentoView(LoginRequiredMixin, View):
    """Subida de un documento. Exige permiso explícito de escritura (DEC-09).

    Requiere `mayoristas.add_documentosolicitud` o
    `mayoristas.gestionar_solicitudesmayoristas`. Un permiso de lectura jamás
    concede subida. Se comprueba antes de buscar la solicitud para evitar
    enumeración de IDs.

    GET no existe: se devuelve 405 porque la subida solo tiene sentido como
    POST con CSRF.
    """

    http_method_names = ["post"]

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not _puede_subir_documentos(request.user):
            raise PermissionDenied("No tienes permiso para adjuntar documentos.")
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, pk):
        from .models import TipoDocumento

        solicitud = get_object_or_404(SolicitudMayorista, pk=pk)
        archivo = request.FILES.get("archivo")
        tipo_id = request.POST.get("tipo") or None
        descripcion = request.POST.get("descripcion", "")

        tipo = None
        if tipo_id:
            tipo = TipoDocumento.objects.filter(pk=tipo_id, activo=True).first()

        documento, errores = servicios.adjuntar_documento(
            solicitud,
            archivo,
            tipo=tipo,
            descripcion=descripcion,
            usuario=request.user,
        )
        if errores:
            messages.error(request, " ".join(errores))
        else:
            messages.success(
                request, f"Documento «{documento.nombre_original}» adjuntado."
            )
        return redirect("mayoristas:documentos", pk=solicitud.pk)

# ═══════════════════════════════════════════════════════════════════════
# VM-03 (JODS-97) · Detalle de producto con cálculo de precio de referencia
# ═══════════════════════════════════════════════════════════════════════
# Alternativa A de la decisión 0003: se calcula en pantalla y NO se guarda nada. La vista es GET y no escribe en base de datos.
#
# La vista no decide precios: reúne datos (selectores), pide el cálculo al servicio y lo pasa a la plantilla. No hay ninguna multiplicación ni condicional comercial aquí ni en el HTML.


class DetalleProductoMayoristaView(AccesoMayoristaMixin, TemplateView):
    """Ficha B2B con el desglose de precio de referencia por cantidad.

    El producto se resuelve con `selectors.producto_mayorista()`, el mismo que usa el catálogo: si un producto dejó de estar disponible, su ficha deja de existir con un 404 y no con una página que promete un precio.

    El cálculo se hace con GET (`?variante=…&cantidad=…`) porque es una consulta idempotente: no crea nada y se puede guardar en favoritos o compartir sin efectos. Un POST obligaría a un CSRF para algo que solo lee. """

    template_name = "mayoristas/producto.html"

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        producto = selectors.producto_mayorista(self.kwargs["pk"])
        if producto is None:
            raise Http404("El producto no está disponible para mayoristas.")

        variantes = selectors.variantes_disponibles_de(producto)
        con_datos = any(
            clave in self.request.GET for clave in ("variante", "cantidad")
        )

        formulario = CalculoPrecioMayoristaForm(
            self.request.GET if con_datos else None, variantes=variantes
        )
        cliente_activo = selectors.cliente_mayorista_activo_de(self.request.user)
        desglose = None
        if con_datos and formulario.is_valid():
            variante = formulario.cleaned_data["variante"]
            cantidad = formulario.cleaned_data["cantidad"]
            # El precio sale de la variante recargada de la base de datos, no
            # del objeto del formulario ni de la petición.
            desglose = servicios.desglose_precio_referencia(
                variante, cantidad, cliente=cliente_activo
            )

        contexto.update(
            {
                "producto": producto,
                "variantes": variantes,
                "formulario": formulario,
                "desglose": desglose,
                "consultado": con_datos,
                "puede_solicitar_cotizacion": cliente_activo is not None,
                "tramos": selectors.tramos_de_referencia(),
                "hay_tramos": selectors.hay_tramos_configurados(),
                "contacto_url": getattr(settings, "CONTACTO_MAYORISTAS_URL", ""),
                "breadcrumbs": _migas_bandeja("Catálogo mayorista", producto.nombre),
            }
        )
        return contexto


# ═══════════════════════════════════════════════════════════════════════
# Directorio y ficha 360° de ClienteMayorista (panel administrativo)
# ═══════════════════════════════════════════════════════════════════════


class ClientesMayoristasListView(
    LoginRequiredMixin, PermissionRequiredMixin, TemplateView
):
    """Directorio de clientes mayoristas integrados en el panel propio.

    Exige `mayoristas.view_clientemayorista`. La visibilidad del menú nunca
    sustituye la comprobación real de permisos en esta vista.
    """

    template_name = "mayoristas/clientes_listar.html"
    permission_required = PERMISO_VER_CLIENTES

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        estado_filtro = (self.request.GET.get("estado") or "").upper()
        busqueda = self.request.GET.get("q") or ""
        inconsistencias = selectors.informe_inconsistencias_mayoristas()["totales"]

        contexto.update(
            {
                **contexto_panel(self.request, "clientes_mayoristas"),
                "clientes": selectors.listar_clientes_mayoristas(
                    estado=estado_filtro, busqueda=busqueda
                ),
                "resumen": selectors.resumen_clientes_mayoristas(),
                "estado_filtro": (
                    estado_filtro
                    if estado_filtro in selectors.ESTADOS_CLIENTE_FILTRO
                    else ""
                ),
                "busqueda": busqueda,
                "estados": ClienteMayorista.EstadoComercial.choices,
                "inconsistencias": inconsistencias,
            }
        )
        return contexto


def _contexto_ficha_cliente(
    request,
    cliente,
    form_cliente=None,
    abrir_edicion=False,
    form_condicion=None,
    abrir_condicion=False,
    form_observacion=None,
    abrir_observacion=False,
):
    usuario = request.user
    puede_editar = usuario.has_perm(PERMISO_EDITAR_CLIENTES)
    puede_ver_solicitud = usuario.has_perm(PERMISO_VER)
    puede_ver_documentos = _tiene_permiso_lectura_documentos(usuario)
    puede_subir_documentos = _puede_subir_documentos(usuario)

    condicion_comercial = selectors.condicion_comercial_de(cliente)
    puede_gestionar_condicion = _puede_gestionar_condicion(usuario, condicion_comercial)
    puede_ver_condicion = (
        usuario.has_perm(PERMISO_VER_CONDICION) or puede_gestionar_condicion
    )

    puede_registrar_observacion = usuario.has_perm(PERMISO_CREAR_OBSERVACIONES)
    puede_ver_observaciones = (
        usuario.has_perm(PERMISO_VER_OBSERVACIONES) or puede_registrar_observacion
    )
    observaciones = (
        selectors.observaciones_de_cliente(cliente)
        if puede_ver_observaciones
        else None
    )

    puede_ver_cotizaciones = usuario.has_perm(PERMISO_VER_COTIZACIONES)
    cotizaciones = (
        selectors.cotizaciones_de_cliente(cliente)
        if puede_ver_cotizaciones
        else None
    )

    documentos = None
    if puede_ver_documentos and cliente.solicitud_origen_id:
        documentos = cliente.solicitud_origen.documentos.select_related(
            "tipo", "subido_por"
        )

    if puede_editar and form_cliente is None:
        form_cliente = ClienteMayoristaForm(instance=cliente)

    if puede_gestionar_condicion and form_condicion is None:
        form_condicion = CondicionComercialMayoristaForm(instance=condicion_comercial)

    if puede_registrar_observacion and form_observacion is None:
        form_observacion = ObservacionComercialForm()

    politica_precedencia = servicios.obtener_politica_precedencia()

    return {
        **contexto_panel(
            request,
            "clientes_mayoristas",
            migas_extra=[cliente.nombre_comercial],
        ),
        "cliente": cliente,
        "puede_editar": puede_editar,
        "form_cliente": form_cliente if puede_editar else None,
        "abrir_edicion": abrir_edicion,
        "puede_ver_solicitud": puede_ver_solicitud,
        "puede_ver_documentos": puede_ver_documentos,
        "puede_subir_documentos": puede_subir_documentos,
        "documentos": documentos,
        "puede_ver_condicion": puede_ver_condicion,
        "puede_gestionar_condicion": puede_gestionar_condicion,
        "condicion_comercial": condicion_comercial if puede_ver_condicion else None,
        "form_condicion": form_condicion if puede_gestionar_condicion else None,
        "abrir_condicion": abrir_condicion,
        "politica_precedencia": politica_precedencia,
        "precedencia_pendiente_aprobacion": (
            politica_precedencia == servicios.POLITICA_PRECEDENCIA_PENDIENTE
        ),
        "puede_ver_observaciones": puede_ver_observaciones,
        "puede_registrar_observacion": puede_registrar_observacion,
        "observaciones": observaciones,
        "form_observacion": form_observacion if puede_registrar_observacion else None,
        "abrir_observacion": abrir_observacion,
        "puede_ver_cotizaciones": puede_ver_cotizaciones,
        "cotizaciones": cotizaciones,
    }


class ClienteMayoristaDetalleView(
    LoginRequiredMixin, PermissionRequiredMixin, DetailView
):
    """Ficha 360° de `ClienteMayorista` (solo lectura en GET).

    Consulta los modelos existentes sin duplicar datos. Cada sub-bloque valida
    su propio permiso (`change_clientemayorista`, `ver_bandeja_*`,
    `view_documentosolicitud` / `add_documentosolicitud`).
    """

    template_name = "mayoristas/cliente_ficha.html"
    permission_required = PERMISO_VER_CLIENTES
    context_object_name = "cliente"

    def get_object(self, queryset=None):
        cliente = selectors.cliente_para_ficha(self.kwargs["pk"])
        if cliente is None:
            raise Http404("El cliente mayorista no existe.")
        return cliente

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(_contexto_ficha_cliente(self.request, contexto["cliente"]))
        return contexto


class ActualizarClienteMayoristaView(
    LoginRequiredMixin, PermissionRequiredMixin, View
):
    """POST para actualizar datos comerciales vigentes del `ClienteMayorista`.

    Exige `mayoristas.change_clientemayorista` explícitamente (`view_clientemayorista`
    nunca concede escritura). Cualquier método distinto de POST devuelve 405.
    """

    permission_required = PERMISO_EDITAR_CLIENTES
    http_method_names = ["post"]

    def post(self, request, pk):
        cliente = selectors.cliente_para_ficha(pk)
        if cliente is None:
            raise Http404("El cliente mayorista no existe.")

        formulario = ClienteMayoristaForm(request.POST, instance=cliente)
        if not formulario.is_valid():
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request, cliente, form_cliente=formulario, abrir_edicion=True
                ),
                status=400,
            )

        try:
            actualizar_cliente_mayorista(cliente, formulario.cleaned_data)
        except ValidationError as exc:
            formulario.add_error(
                None, exc.messages if hasattr(exc, "messages") else exc
            )
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request, cliente, form_cliente=formulario, abrir_edicion=True
                ),
                status=400,
            )

        messages.success(
            request,
            f"Datos comerciales de {cliente.nombre_comercial} actualizados correctamente.",
        )
        return redirect("mayoristas:cliente_detalle", pk=cliente.pk)


class GuardarCondicionComercialView(LoginRequiredMixin, View):
    """POST para crear o actualizar la condición comercial individual (VM-16).

    Permisos explícitos:
      - `mayoristas.view_clientemayorista` y
        `mayoristas.view_condicioncomercialmayorista` nunca conceden escritura.
      - Crear una condición nueva requiere `add_condicioncomercialmayorista` o
        `change_condicioncomercialmayorista`.
      - Modificar una condición existente requiere
        `change_condicioncomercialmayorista`.
      - Cualquier método distinto de POST devuelve 405.
    """

    http_method_names = ["post"]

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not (
            request.user.has_perm(PERMISO_CREAR_CONDICION)
            or request.user.has_perm(PERMISO_EDITAR_CONDICION)
        ):
            raise PermissionDenied(
                "No tienes permiso para configurar condiciones comerciales."
            )
        return super().dispatch(request, *args, **kwargs)

    def post(self, request, pk):
        cliente = selectors.cliente_para_ficha(pk)
        if cliente is None:
            raise Http404("El cliente mayorista no existe.")

        condicion = selectors.condicion_comercial_de(cliente)
        if not _puede_gestionar_condicion(request.user, condicion):
            raise PermissionDenied(
                "No tienes permiso para modificar condiciones comerciales existentes."
            )

        formulario = CondicionComercialMayoristaForm(request.POST, instance=condicion)
        if not formulario.is_valid():
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request,
                    cliente,
                    form_condicion=formulario,
                    abrir_condicion=True,
                ),
                status=400,
            )

        try:
            guardar_condicion_comercial(
                cliente, formulario.cleaned_data, responsable=request.user
            )
        except ValidationError as exc:
            formulario.add_error(
                None, exc.messages if hasattr(exc, "messages") else exc
            )
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request,
                    cliente,
                    form_condicion=formulario,
                    abrir_condicion=True,
                ),
                status=400,
            )

        messages.success(
            request,
            f"Condición comercial individual de {cliente.nombre_comercial} guardada correctamente.",
        )
        return redirect("mayoristas:cliente_detalle", pk=cliente.pk)


class RegistrarObservacionComercialView(
    LoginRequiredMixin, PermissionRequiredMixin, View
):
    """POST para registrar una observación comercial interna (VM-18 · JODS-112).

    Reglas:
      - Exige `mayoristas.add_observacioncomercial` explícitamente
        (`view_clientemayorista` y `view_observacioncomercial` nunca conceden escritura).
      - El autor siempre se asigna en backend (`request.user`).
      - Cualquier método distinto de POST devuelve 405.
      - No existe borrado ni edición ordinaria desde el panel.
    """

    permission_required = PERMISO_CREAR_OBSERVACIONES
    http_method_names = ["post"]

    def post(self, request, pk):
        cliente = selectors.cliente_para_ficha(pk)
        if cliente is None:
            raise Http404("El cliente mayorista no existe.")

        cotizacion = None
        cotizacion_id = request.POST.get("cotizacion_id")
        if cotizacion_id:
            if not str(cotizacion_id).isdigit():
                raise Http404("La solicitud de cotización no existe.")
            cotizacion = SolicitudCotizacion.objects.filter(
                pk=int(cotizacion_id), cliente=cliente
            ).first()
            if cotizacion is None:
                raise PermissionDenied(
                    "La solicitud de cotización no pertenece a este cliente."
                )

        formulario = ObservacionComercialForm(request.POST)
        if not formulario.is_valid():
            if cotizacion is not None:
                return render(
                    request,
                    "mayoristas/cotizacion_detalle_panel.html",
                    _contexto_detalle_cotizacion_panel(
                        request,
                        cotizacion,
                        form_observacion=formulario,
                    ),
                    status=400,
                )
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request,
                    cliente,
                    form_observacion=formulario,
                    abrir_observacion=True,
                ),
                status=400,
            )

        try:
            registrar_observacion(
                cliente,
                formulario.cleaned_data["contenido"],
                autor=request.user,
                cotizacion=cotizacion,
            )
        except ValidationError as exc:
            formulario.add_error(
                None, exc.messages if hasattr(exc, "messages") else exc
            )
            if cotizacion is not None:
                return render(
                    request,
                    "mayoristas/cotizacion_detalle_panel.html",
                    _contexto_detalle_cotizacion_panel(
                        request,
                        cotizacion,
                        form_observacion=formulario,
                    ),
                    status=400,
                )
            return render(
                request,
                "mayoristas/cliente_ficha.html",
                _contexto_ficha_cliente(
                    request,
                    cliente,
                    form_observacion=formulario,
                    abrir_observacion=True,
                ),
                status=400,
            )

        messages.success(
            request,
            f"Observación comercial registrada para {cliente.nombre_comercial}.",
        )
        if cotizacion is not None:
            return redirect("mayoristas:cotizacion_detalle", pk=cotizacion.pk)
        return redirect("mayoristas:cliente_detalle", pk=cliente.pk)


# ═══════════════════════════════════════════════════════════════════════
# Mi cuenta (MAYORISTA) · Datos de mi Empresa
# ═══════════════════════════════════════════════════════════════════════


class MiEmpresaMayoristaView(LoginRequiredMixin, TemplateView):
    """Consulta de datos comerciales vigentes del mayorista autenticado.

    Nunca recibe identificador por URL: busca exclusivamente por `request.user`,
    haciendo imposible consultar datos de otra empresa cambiando un ID.

    Reglas:
      - CLIENTE (o cualquier cuenta distinta a MAYORISTA): 403.
      - MAYORISTA con `ClienteMayorista` activo: muestra sus datos comerciales.
      - MAYORISTA sin anclaje (Caso B): muestra aviso seguro de regularización.
    """

    template_name = "mayoristas/mi_empresa.html"

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if request.user.rol_efectivo != "MAYORISTA":
            raise PermissionDenied("Esta sección es solo para cuentas mayoristas.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        cliente = selectors.cliente_mayorista_de(self.request.user)
        cliente_activo = cliente if (cliente is not None and cliente.esta_activo) else None
        contexto.update(
            {
                "cliente": cliente,
                "cliente_activo": cliente_activo,
                "requiere_regularizacion": cliente is None,
                "mensaje_regularizacion": selectors.MENSAJE_REGULARIZACION_MAYORISTA,
                "breadcrumbs": [
                    ("Inicio", reverse("core:inicio")),
                    ("Mi cuenta", reverse("usuarios:perfil")),
                    ("Datos de mi Empresa", None),
                ],
            }
        )
        return contexto


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-98) · Solicitudes de cotización personalizada (MAYORISTA)
# ═══════════════════════════════════════════════════════════════════════


def _solo_mayorista_dispatch(view_obj, request, *args, **kwargs):
    if not request.user.is_authenticated:
        return view_obj.handle_no_permission()
    if request.user.rol_efectivo != "MAYORISTA":
        raise PermissionDenied("Esta sección es solo para cuentas mayoristas.")
    return None


class MisCotizacionesView(LoginRequiredMixin, TemplateView):
    """Historial de solicitudes de cotización del mayorista autenticado."""

    template_name = "mayoristas/mis_cotizaciones.html"

    def dispatch(self, request, *args, **kwargs):
        bloqueo = _solo_mayorista_dispatch(self, request, *args, **kwargs)
        if bloqueo is not None:
            return bloqueo
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        cliente = selectors.cliente_mayorista_de(self.request.user)
        cliente_activo = (
            cliente if (cliente is not None and cliente.esta_activo) else None
        )
        cotizaciones = []
        if cliente is not None:
            cotizaciones = list(selectors.cotizaciones_de_cliente(cliente))
            for cot in cotizaciones:
                cot.plazo = servicios.plazo_cotizacion_de(cot)

        contexto.update(
            {
                "cliente": cliente,
                "cliente_activo": cliente_activo,
                "requiere_regularizacion": cliente is None,
                "mensaje_regularizacion": selectors.MENSAJE_REGULARIZACION_MAYORISTA,
                "cotizaciones": cotizaciones,
                "breadcrumbs": [
                    ("Inicio", reverse("core:inicio")),
                    ("Mi cuenta", reverse("usuarios:perfil")),
                    ("Mis Cotizaciones", None),
                ],
            }
        )
        return contexto


class SolicitarCotizacionView(LoginRequiredMixin, View):
    """Creación de solicitud de cotización personalizada para mayoristas activos.

    - Bloquea cuentas sin `ClienteMayorista` activo (Caso B o suspendidos) con
      aviso claro y 403 en POST.
    - Ignora cualquier precio enviado en la petición: el servicio recalcula
      todo desde la base de datos.
    - No modifica inventario ni genera pedidos.
    """

    template_name = "mayoristas/cotizacion_nueva.html"

    def dispatch(self, request, *args, **kwargs):
        bloqueo = _solo_mayorista_dispatch(self, request, *args, **kwargs)
        if bloqueo is not None:
            return bloqueo
        return super().dispatch(request, *args, **kwargs)

    def _contexto_base(self, **extra):
        return {
            "breadcrumbs": [
                ("Inicio", reverse("core:inicio")),
                ("Mi cuenta", reverse("usuarios:perfil")),
                ("Mis Cotizaciones", reverse("mayoristas:mis_cotizaciones")),
                ("Solicitar cotización", None),
            ],
            **extra,
        }

    def get(self, request):
        cliente = selectors.cliente_mayorista_de(request.user)
        if cliente is None or not cliente.esta_activo:
            mensaje = (
                selectors.MENSAJE_REGULARIZACION_MAYORISTA
                if cliente is None
                else "Tu perfil comercial mayorista se encuentra suspendido y no puede registrar nuevas cotizaciones."
            )
            return render(
                request,
                self.template_name,
                self._contexto_base(
                    cliente=cliente,
                    bloqueado=True,
                    mensaje_bloqueo=mensaje,
                ),
                status=403,
            )

        variantes = selectors.variantes_mayoristas_disponibles()
        inicial = []
        var_param = request.GET.get("variante")
        cant_param = request.GET.get("cantidad")
        if var_param and str(var_param).isdigit():
            if variantes.filter(pk=int(var_param)).exists():
                item_inicial = {"variante": int(var_param)}
                if cant_param and str(cant_param).isdigit() and int(cant_param) >= 1:
                    item_inicial["cantidad"] = int(cant_param)
                else:
                    item_inicial["cantidad"] = 1
                inicial.append(item_inicial)

        form_solicitud = SolicitudCotizacionForm()
        formset_kwargs = {"form_kwargs": {"variantes": variantes}}
        if inicial:
            formset_kwargs["initial"] = inicial
        formset_items = ItemCotizacionFormSet(**formset_kwargs)

        return render(
            request,
            self.template_name,
            self._contexto_base(
                cliente=cliente,
                bloqueado=False,
                form_solicitud=form_solicitud,
                formset_items=formset_items,
                hay_variantes=variantes.exists(),
            ),
        )

    def post(self, request):
        cliente_activo = selectors.cliente_mayorista_activo_de(request.user)
        if cliente_activo is None:
            raise PermissionDenied(selectors.MENSAJE_REGULARIZACION_MAYORISTA)

        variantes = selectors.variantes_mayoristas_disponibles()
        form_solicitud = SolicitudCotizacionForm(request.POST)
        formset_items = ItemCotizacionFormSet(
            request.POST, form_kwargs={"variantes": variantes}
        )

        if form_solicitud.is_valid() and formset_items.is_valid():
            items_datos = [
                {
                    "variante": form.cleaned_data["variante"],
                    "cantidad": form.cleaned_data["cantidad"],
                }
                for form in formset_items
                if form.cleaned_data
                and form.cleaned_data.get("variante") is not None
                and form.cleaned_data.get("cantidad")
            ]
            if not items_datos:
                form_solicitud.add_error(
                    None,
                    "Debes seleccionar al menos un producto y una cantidad válida.",
                )
            else:
                try:
                    solicitud = crear_solicitud_cotizacion(
                        request.user,
                        items_datos,
                        notas_cliente=form_solicitud.cleaned_data.get(
                            "notas_cliente", ""
                        ),
                    )
                except ValidationError as exc:
                    form_solicitud.add_error(
                        None, exc.messages if hasattr(exc, "messages") else exc
                    )
                else:
                    messages.success(
                        request,
                        f"Recibimos tu solicitud de cotización #{solicitud.pk}. "
                        "Nuestro equipo comercial la revisará y te responderá.",
                    )
                    return redirect(
                        "mayoristas:mi_cotizacion_detalle", pk=solicitud.pk
                    )

        return render(
            request,
            self.template_name,
            self._contexto_base(
                cliente=cliente_activo,
                bloqueado=False,
                form_solicitud=form_solicitud,
                formset_items=formset_items,
                hay_variantes=variantes.exists(),
            ),
            status=400,
        )


class MiCotizacionDetalleView(LoginRequiredMixin, TemplateView):
    """Detalle de una cotización propia del mayorista (nunca expone notas internas)."""

    template_name = "mayoristas/mi_cotizacion_detalle.html"

    def dispatch(self, request, *args, **kwargs):
        bloqueo = _solo_mayorista_dispatch(self, request, *args, **kwargs)
        if bloqueo is not None:
            return bloqueo
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        cotizacion = selectors.cotizacion_de_usuario(
            self.request.user, self.kwargs["pk"]
        )
        # 403 uniforme para solicitudes ajenas o inexistentes (evita enumeración).
        if cotizacion is None:
            raise PermissionDenied(
                "No tienes acceso a esta solicitud de cotización."
            )

        contexto.update(
            {
                "cotizacion": cotizacion,
                "plazo": servicios.plazo_cotizacion_de(cotizacion),
                "breadcrumbs": [
                    ("Inicio", reverse("core:inicio")),
                    ("Mi cuenta", reverse("usuarios:perfil")),
                    ("Mis Cotizaciones", reverse("mayoristas:mis_cotizaciones")),
                    (f"Cotización #{cotizacion.pk}", None),
                ],
            }
        )
        return contexto


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-98) · Bandeja comercial de cotizaciones (/panel-admin/)
# ═══════════════════════════════════════════════════════════════════════


def _contexto_detalle_cotizacion_panel(
    request,
    cotizacion,
    form_gestion=None,
    form_observacion=None,
):
    usuario = request.user
    puede_gestionar = usuario.has_perm(PERMISO_GESTIONAR_COTIZACIONES)
    puede_ver_cliente = usuario.has_perm(PERMISO_VER_CLIENTES)
    puede_registrar_obs = usuario.has_perm(PERMISO_CREAR_OBSERVACIONES)
    puede_ver_obs = (
        usuario.has_perm(PERMISO_VER_OBSERVACIONES) or puede_registrar_obs
    )

    estados_permitidos = servicios.TRANSICIONES_COTIZACION.get(
        cotizacion.estado, ()
    )
    puede_editar_estado = bool(puede_gestionar and estados_permitidos)
    if puede_editar_estado and form_gestion is None:
        form_gestion = GestionCotizacionForm(
            initial={
                "estado": cotizacion.estado,
                "respuesta_comercial": cotizacion.respuesta_comercial,
            },
            estados_permitidos=estados_permitidos,
        )

    if puede_registrar_obs and form_observacion is None:
        form_observacion = ObservacionComercialForm()

    observaciones = (
        selectors.observaciones_de_cotizacion(cotizacion)
        if puede_ver_obs
        else None
    )

    return {
        **contexto_panel(
            request,
            "solicitudes_cotizacion",
            migas_extra=[f"Cotización #{cotizacion.pk}"],
        ),
        "cotizacion": cotizacion,
        "plazo": servicios.plazo_cotizacion_de(cotizacion),
        "puede_ver_cliente": puede_ver_cliente,
        "puede_gestionar": puede_gestionar,
        "puede_editar_estado": puede_editar_estado,
        "form_gestion": form_gestion if puede_editar_estado else None,
        "puede_ver_observaciones": puede_ver_obs,
        "puede_registrar_observacion": puede_registrar_obs,
        "observaciones": observaciones,
        "form_observacion": form_observacion if puede_registrar_obs else None,
    }


class BandejaCotizacionesView(
    LoginRequiredMixin, PermissionRequiredMixin, TemplateView
):
    """Bandeja de solicitudes de cotización integrada en `/panel-admin/`."""

    template_name = "mayoristas/cotizaciones_bandeja.html"
    permission_required = PERMISO_VER_COTIZACIONES

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        estado_filtro = (self.request.GET.get("estado") or "").upper()
        busqueda = self.request.GET.get("q") or ""

        cotizaciones = list(
            selectors.listar_cotizaciones_bandeja(
                estado=estado_filtro, busqueda=busqueda
            )
        )
        for cot in cotizaciones:
            cot.plazo = servicios.plazo_cotizacion_de(cot)

        contexto.update(
            {
                **contexto_panel(self.request, "solicitudes_cotizacion"),
                "cotizaciones": cotizaciones,
                "resumen": selectors.resumen_cotizaciones_bandeja(),
                "estado_filtro": (
                    estado_filtro
                    if estado_filtro in selectors.ESTADOS_COTIZACION_FILTRO
                    else ""
                ),
                "busqueda": busqueda,
                "estados": SolicitudCotizacion.Estado.choices,
            }
        )
        return contexto


class DetalleCotizacionAdminView(
    LoginRequiredMixin, PermissionRequiredMixin, TemplateView
):
    """Detalle comercial de una `SolicitudCotizacion` en `/panel-admin/`."""

    template_name = "mayoristas/cotizacion_detalle_panel.html"
    permission_required = PERMISO_VER_COTIZACIONES

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        cotizacion = selectors.cotizacion_para_panel(self.kwargs["pk"])
        if cotizacion is None:
            raise Http404("La solicitud de cotización no existe.")
        contexto.update(_contexto_detalle_cotizacion_panel(self.request, cotizacion))
        return contexto


class GestionarCotizacionView(
    LoginRequiredMixin, PermissionRequiredMixin, View
):
    """POST para actualizar estado y seguimiento comercial de una cotización.

    Exige `mayoristas.gestionar_solicitudescotizacion` explícitamente.
    GET devuelve 405.
    """

    permission_required = PERMISO_GESTIONAR_COTIZACIONES
    http_method_names = ["post"]

    def post(self, request, pk):
        cotizacion = selectors.cotizacion_para_panel(pk)
        if cotizacion is None:
            raise Http404("La solicitud de cotización no existe.")

        estados_permitidos = servicios.TRANSICIONES_COTIZACION.get(
            cotizacion.estado, ()
        )
        formulario = GestionCotizacionForm(
            request.POST, estados_permitidos=estados_permitidos
        )
        if not formulario.is_valid():
            return render(
                request,
                "mayoristas/cotizacion_detalle_panel.html",
                _contexto_detalle_cotizacion_panel(
                    request, cotizacion, form_gestion=formulario
                ),
                status=400,
            )

        try:
            actualizada = gestionar_solicitud_cotizacion(
                cotizacion,
                formulario.cleaned_data["estado"],
                respuesta_comercial=formulario.cleaned_data.get(
                    "respuesta_comercial", ""
                ),
                responsable=request.user,
            )
        except ValidationError as exc:
            formulario.add_error(
                None, exc.messages if hasattr(exc, "messages") else exc
            )
            return render(
                request,
                "mayoristas/cotizacion_detalle_panel.html",
                _contexto_detalle_cotizacion_panel(
                    request, cotizacion, form_gestion=formulario
                ),
                status=400,
            )

        messages.success(
            request,
            f"Solicitud de cotización #{actualizada.pk} actualizada a "
            f"«{actualizada.get_estado_display()}».",
        )
        return redirect("mayoristas:cotizacion_detalle", pk=actualizada.pk)