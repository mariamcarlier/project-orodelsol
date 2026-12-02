from django.apps import AppConfig


class MayoristasConfig(AppConfig):
    """Configuración de la app `mayoristas` (canal B2B).

    `default_auto_field` va declarado a propósito: sin él, el `id` de los modelos nuevos se crea como `AutoField` en cualquier Django anterior a 6.1 y aparecería una migración espuria que cambiaría el `id` ya creado por `0001_initial` (que usa `BigAutoField`). Nunca se renumera una migración fusionada.

    VM-02 (JODS-96): la bandeja de solicitudes se enlaza desde el índice del
    admin de Django. Se hace aquí y no en `core` (DEC-04) porque es una
    pantalla más del módulo, con sus permisos, y así `core` no depende de `mayoristas`.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "mayoristas"

    def ready(self):
        """Enlaza la bandeja en Django Admin y registra Gestión mayorista en el panel propio."""
        from django.contrib import admin

        admin.site.index_template = "mayoristas/admin_index.html"
        registrar_recursos_panel()


def registrar_recursos_panel():
    """Registra el grupo «Gestión mayorista» y sus recursos en `core/dashboard.py`.

    Es idempotente y mantiene la dependencia unidireccional (`mayoristas → core`):
    `core` nunca importa modelos ni vistas de `mayoristas`. Las rutas de tipo `vista` se declaran por `url_name` y se resuelven de forma diferida en cada petición (nunca durante `ready()`).
    """
    from core.dashboard import registrar_grupo_menu, registrar_recurso

    from .forms import (
        DiaNoHabilForm,
        TipoDocumentoForm,
        TramoPrecioReferenciaForm,
    )
    from .models import DiaNoHabil, TipoDocumento, TramoPrecioReferencia

    registrar_grupo_menu(
        "mayoristas",
        title="Gestión mayorista",
        icon="bx-briefcase",
    )

    registrar_recurso(
        {
            "key": "clientes_mayoristas",
            "title": "Clientes mayoristas",
            "description": "Directorio B2B y ficha integral de clientes mayoristas aprobados.",
            "icon": "bx-buildings",
            "tipo": "vista",
            "url_name": "mayoristas:clientes_lista",
            "permiso_ver": "mayoristas.view_clientemayorista",
            "grupo": "mayoristas",
            "grupo_orden": "1",
        }
    )
    registrar_recurso(
        {
            "key": "solicitudes_mayoristas",
            "title": "Solicitudes de acceso",
            "description": "Bandeja de verificación, aprobación y rechazo de solicitudes B2B.",
            "icon": "bx-inbox",
            "tipo": "vista",
            "url_name": "mayoristas:bandeja",
            "permiso_ver": "mayoristas.ver_bandeja_solicitudesmayoristas",
            "grupo": "mayoristas",
            "grupo_orden": "2",
        }
    )
    registrar_recurso(
        {
            "key": "solicitudes_cotizacion",
            "title": "Solicitudes de cotización",
            "description": "Bandeja comercial para atender y dar seguimiento a cotizaciones mayoristas.",
            "icon": "bx-receipt",
            "tipo": "vista",
            "url_name": "mayoristas:cotizaciones_bandeja",
            "permiso_ver": "mayoristas.view_solicitudcotizacion",
            "grupo": "mayoristas",
            "grupo_orden": "3",
        }
    )
    registrar_recurso(
        {
            "key": "tramos_mayoristas",
            "title": "Tramos de precio B2B",
            "description": "Configura los rangos de cantidad y porcentajes globales de referencia.",
            "icon": "bx-purchase-tag",
            "tipo": "crud",
            "grupo": "mayoristas",
            "grupo_orden": "4",
            "model": TramoPrecioReferencia,
            "create_form": TramoPrecioReferenciaForm,
            "edit_form": TramoPrecioReferenciaForm,
            "columns": (
                ("Nombre", "nombre"),
                ("Rango", "rango_display"),
                ("Porcentaje (%)", "porcentaje"),
                ("Activo", "activo"),
            ),
            "search_fields": ("nombre__icontains",),
            "bulk_field": "activo",
        }
    )
    registrar_recurso(
        {
            "key": "tipos_documento_mayorista",
            "title": "Tipos de documento B2B",
            "description": "Catálogo configurable de documentos solicitados en el canal mayorista.",
            "icon": "bx-file",
            "tipo": "crud",
            "grupo": "mayoristas",
            "grupo_orden": "5",
            "model": TipoDocumento,
            "create_form": TipoDocumentoForm,
            "edit_form": TipoDocumentoForm,
            "columns": (
                ("Nombre", "nombre"),
                ("Obligatorio", "obligatorio"),
                ("Activo", "activo"),
            ),
            "search_fields": ("nombre__icontains", "descripcion__icontains"),
            "bulk_field": "activo",
        }
    )
    registrar_recurso(
        {
            "key": "dias_no_habiles_mayoristas",
            "title": "Días no hábiles (SLA)",
            "description": "Calendario de festivos y cierres para el plazo de 24–48 horas hábiles.",
            "icon": "bx-calendar-x",
            "tipo": "crud",
            "grupo": "mayoristas",
            "grupo_orden": "6",
            "model": DiaNoHabil,
            "create_form": DiaNoHabilForm,
            "edit_form": DiaNoHabilForm,
            "columns": (
                ("Fecha", "fecha"),
                ("Nombre", "nombre"),
            ),
            "search_fields": ("nombre__icontains",),
        }
    )
