"""Consultas de solo lectura para el catálogo público de la tienda.

Centraliza la búsqueda (JODS-40), el filtro por categoría (JODS-41),
la ficha de detalle del producto (JODS-38), las variantes seleccionables
(JODS-45) y el cálculo de disponibilidad por variante (JODS-44),
evitando sobrecargar `core/views.py`.
"""

from django.conf import settings
from django.db.models import Q
from django.urls import reverse

from .models import Categoria, Coleccion, Producto, VarianteProducto
from .templatetags.dashboard_formatos import cop

ORDENES_CATALOGO = (
    ("destacados", "Destacados"),
    ("precio_asc", "Menor precio"),
    ("precio_desc", "Mayor precio"),
    ("nombre", "Nombre A–Z"),
)

_MAPA_ORDENES = {
    "destacados": ("-destacado", "nombre"),
    "precio_asc": ("precio", "nombre"),
    "precio_desc": ("-precio", "nombre"),
    "nombre": ("nombre",),
}


def listar_categorias_activas():
    """Devuelve las categorías activas ordenadas alfabéticamente."""
    return Categoria.objects.filter(activa=True).order_by("nombre")


def listar_colecciones_activas():
    """Devuelve las colecciones activas públicas ordenadas alfabéticamente."""
    return (
        Coleccion.objects.filter(activa=True)
        .exclude(nombre__startswith="[DEMO]")
        .order_by("nombre")
    )


def buscar_productos_catalogo(
    *, busqueda="", categoria_id=None, coleccion_id=None, orden="destacados"
):
    """Filtra y ordena productos públicos por texto, código, categoría y colección."""
    productos = (
        Producto.objects.publicos()
        .select_related("coleccion", "categoria")
        .prefetch_related("piedras")
        .con_fotografia_principal()
    )
    if busqueda:
        productos = productos.filter(
            Q(nombre__icontains=busqueda)
            | Q(codigo__icontains=busqueda)
            | Q(detalle__icontains=busqueda)
            | Q(descripcion__icontains=busqueda)
            | Q(coleccion__nombre__icontains=busqueda)
            | Q(categoria__nombre__icontains=busqueda)
        )
    if categoria_id is not None:
        productos = productos.filter(categoria_id=categoria_id)
    if coleccion_id is not None:
        productos = productos.filter(coleccion_id=coleccion_id)

    criterio = _MAPA_ORDENES.get(orden, _MAPA_ORDENES["destacados"])
    return productos.order_by(*criterio)


def obtener_producto_publico(pk):
    """Obtiene un producto público con todas las relaciones para su ficha."""
    return (
        Producto.objects.publicos()
        .select_related("coleccion", "categoria")
        .prefetch_related("piedras", "tallas", "materiales", "imagenes")
        .filter(pk=pk)
        .first()
    )


def obtener_galeria_publica(producto):
    """Construye la lista ordenada de imágenes de la ficha de detalle."""
    ordenadas = sorted(
        producto.imagenes.all(),
        key=lambda img: (not img.es_principal, img.orden, img.pk),
    )
    imagenes = []
    for indice, imagen in enumerate(ordenadas, start=1):
        src = imagen.src_detalle
        if not src:
            continue
        imagenes.append(
            {
                "src": src,
                "miniatura": imagen.src_miniatura or src,
                "alt": (
                    producto.nombre
                    if imagen.es_principal
                    else f"{producto.nombre} — vista {indice}"
                ),
                "es_principal": imagen.es_principal,
            }
        )

    if not imagenes and producto.imagen_catalogo:
        imagenes.append(
            {
                "src": producto.imagen_catalogo,
                "miniatura": producto.imagen_catalogo,
                "alt": producto.nombre,
                "es_principal": True,
            }
        )
    return imagenes


def estado_disponibilidad(stock):
    """Traduce el stock de una variante a un código de estado y texto legible."""
    umbral = getattr(settings, "STOCK_MINIMO", 5)
    if stock <= 0:
        return ("agotado", "Agotado temporalmente")
    if stock <= umbral:
        sufijo = "unidad disponible" if stock == 1 else "unidades disponibles"
        return ("pocas_unidades", f"Últimas {stock} {sufijo}")
    return ("disponible", f"Disponible ({stock} unidades)")


def obtener_variantes_publicas(producto):
    """Devuelve `(variantes_list, variantes_json)` de variantes activas."""
    variantes = list(
        VarianteProducto.objects.filter(producto=producto, activa=True)
        .select_related("talla", "material")
        .order_by("talla__talla_us", "material__nombre")
    )
    datos_json = []
    for variante in variantes:
        estado_codigo, estado_texto = estado_disponibilidad(variante.stock)
        datos_json.append(
            {
                "id": variante.pk,
                "sku": variante.sku,
                "talla_id": variante.talla_id,
                "talla_label": str(variante.talla),
                "material_id": variante.material_id,
                "material_nombre": variante.material.nombre,
                "peso_gramos": (
                    str(variante.peso_gramos)
                    if variante.peso_gramos is not None
                    else ""
                ),
                "precio_final": int(variante.precio_final),
                "precio_final_cop": cop(variante.precio_final),
                "stock": variante.stock,
                "disponible": variante.stock > 0,
                "estado_codigo": estado_codigo,
                "estado_texto": estado_texto,
            }
        )
    return variantes, datos_json


def agrupar_opciones_variantes(variantes_json):
    """Extrae listas únicas de materiales y tallas para los selectores de la ficha."""
    materiales = []
    materiales_vistos = set()
    tallas = []
    tallas_vistas = set()

    for variante in variantes_json:
        mat_id = variante["material_id"]
        if mat_id not in materiales_vistos:
            materiales_vistos.add(mat_id)
            materiales.append({"id": mat_id, "nombre": variante["material_nombre"]})

        talla_id = variante["talla_id"]
        if talla_id not in tallas_vistas:
            tallas_vistas.add(talla_id)
            tallas.append({"id": talla_id, "label": variante["talla_label"]})

    return materiales, tallas


def obtener_relacionados(producto, limite=4):
    """Obtiene productos relacionados priorizando la misma colección."""
    base = (
        Producto.objects.publicos()
        .exclude(pk=producto.pk)
        .select_related("coleccion")
        .prefetch_related("piedras")
        .con_fotografia_principal()
    )
    relacionados = list(base.filter(coleccion_id=producto.coleccion_id)[:limite])
    if len(relacionados) < limite and producto.categoria_id:
        excluidos = [producto.pk, *(item.pk for item in relacionados)]
        faltan = limite - len(relacionados)
        relacionados.extend(
            base.exclude(pk__in=excluidos).filter(
                categoria_id=producto.categoria_id
            )[:faltan]
        )
    return relacionados


def obtener_productos_destacados_inicio(limite=4):
    """Devuelve `(productos, solo_destacados)` para la vitrina de portada.

    Si hay productos marcados como `destacado=True`, muestra únicamente esos
    para no mezclar todo el catálogo en la página principal. Si ninguno está
    marcado todavía, muestra hasta `limite` productos públicos como respaldo.
    """
    base = (
        Producto.objects.publicos()
        .select_related("coleccion")
        .prefetch_related("piedras")
        .con_fotografia_principal()
    )
    destacados = list(base.filter(destacado=True)[:limite])
    if destacados:
        return destacados, True
    return list(base[:limite]), False


def serializar_productos_para_favoritos():
    """Serializa el catálogo público para renderizar `/favoritos/` desde el navegador."""
    productos = buscar_productos_catalogo()
    return [
        {
            "id": str(producto.pk),
            "nombre": producto.nombre.replace("[DEMO] ", ""),
            "coleccion": producto.coleccion.nombre.replace("[DEMO] ", ""),
            "codigo": producto.codigo or "",
            "precio": int(producto.precio),
            "precio_cop": cop(producto.precio),
            "imagen": producto.imagen_catalogo or "",
            "url": reverse("core:catalogo_detalle", args=[producto.pk]),
        }
        for producto in productos
    ]
