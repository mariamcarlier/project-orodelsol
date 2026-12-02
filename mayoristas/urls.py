from django.urls import path

from . import views

app_name = "mayoristas"

urlpatterns = [
    # ── VM-01 (JODS-95): el cliente pide acceso y consulta su estado ──
    path("solicitar/", views.solicitar_acceso, name="solicitar_acceso"),
    path("solicitud/", views.mi_solicitud, name="mi_solicitud"),
    path(
        "mi-empresa/",
        views.MiEmpresaMayoristaView.as_view(),
        name="mi_empresa",
    ),
    # ── VM-02 (JODS-96): el equipo revisa y decide ──
    # La bandeja se llama «bandeja» y no «solicitudes» para no confundirla con
    # «solicitud/» (la del propio cliente).
    path("bandeja/", views.BandejaSolicitudesView.as_view(), name="bandeja"),
    path(
        "bandeja/<int:pk>/",
        views.DetalleSolicitudView.as_view(),
        name="revision",
    ),
    path(
        "bandeja/<int:pk>/aprobar/",
        views.AprobarSolicitudView.as_view(),
        name="aprobar",
    ),
    path(
        "bandeja/<int:pk>/rechazar/",
        views.RechazarSolicitudView.as_view(),
        name="rechazar",
    ),
    # ── Directorio y ficha 360° de clientes mayoristas ──
    path(
        "clientes/",
        views.ClientesMayoristasListView.as_view(),
        name="clientes_lista",
    ),
    path(
        "clientes/<int:pk>/",
        views.ClienteMayoristaDetalleView.as_view(),
        name="cliente_detalle",
    ),
    path(
        "clientes/<int:pk>/actualizar/",
        views.ActualizarClienteMayoristaView.as_view(),
        name="cliente_actualizar",
    ),
    path(
        "clientes/<int:pk>/condicion/",
        views.GuardarCondicionComercialView.as_view(),
        name="cliente_condicion_guardar",
    ),
    path(
        "clientes/<int:pk>/observaciones/",
        views.RegistrarObservacionComercialView.as_view(),
        name="cliente_observacion_crear",
    ),
    # ── VM-03 (JODS-97): catálogo mayorista y precio de referencia ──
    path(
        "catalogo/",
        views.CatalogoMayoristaView.as_view(),
        name="catalogo",
    ),
    path(
        "catalogo/<int:pk>/",
        views.DetalleProductoMayoristaView.as_view(),
        name="producto_mayorista",
    ),
    # ── VM-04 (JODS-98): solicitudes de cotización personalizada ──
    path(
        "cotizaciones/",
        views.MisCotizacionesView.as_view(),
        name="mis_cotizaciones",
    ),
    path(
        "cotizaciones/nueva/",
        views.SolicitarCotizacionView.as_view(),
        name="solicitar_cotizacion",
    ),
    path(
        "cotizaciones/<int:pk>/",
        views.MiCotizacionDetalleView.as_view(),
        name="mi_cotizacion_detalle",
    ),
    path(
        "panel/cotizaciones/",
        views.BandejaCotizacionesView.as_view(),
        name="cotizaciones_bandeja",
    ),
    path(
        "panel/cotizaciones/<int:pk>/",
        views.DetalleCotizacionAdminView.as_view(),
        name="cotizacion_detalle",
    ),
    path(
        "panel/cotizaciones/<int:pk>/gestionar/",
        views.GestionarCotizacionView.as_view(),
        name="cotizacion_gestionar",
    ),
    # ── VM-19 (JODS-113): documentos de la solicitud ──
    path(
        "bandeja/<int:pk>/documentos/",
        views.DocumentosSolicitudView.as_view(),
        name="documentos",
    ),
    path(
        "bandeja/<int:pk>/documentos/subir/",
        views.SubirDocumentoView.as_view(),
        name="subir_documento",
    ),
    path(
        "documentos/<int:pk>/descargar/",
        views.DescargarDocumentoView.as_view(),
        name="descargar_documento",
    ),
]
