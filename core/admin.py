from django.contrib import admin, messages

from .models import (
    Categoria,
    Coleccion,
    DetallePedido,
    Gasto,
    Material,
    MetaVentas,
    Pedido,
    Piedra,
    Producto,
    Talla,
    VarianteProducto,
)


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activa")
    list_filter = ("activa",)
    search_fields = ("nombre", "descripcion")


@admin.register(Coleccion)
class ColeccionAdmin(admin.ModelAdmin):
    list_display = ("nombre", "temporada", "activa")
    list_filter = ("activa", "temporada")
    search_fields = ("nombre", "descripcion")
    # La portada por archivo (`imagen`) se sube desde el panel y desde el
    # formulario de colecciones, que la validan y la optimizan (`ColeccionForm`,
    # Paso 04). Este admin genera su propio formulario, sin esa validación: sin
    # esta línea mostraría un campo de subida abierto que acepta cualquier
    # imagen, sin límite de peso. (`imagen_detalle` no hace falta excluirlo: no
    # es editable y ningún formulario lo ofrece.)
    exclude = ("imagen",)
    actions = ("activar_colecciones", "desactivar_colecciones")

    @admin.action(description="Activar colecciones seleccionadas")
    def activar_colecciones(self, request, queryset):
        queryset.update(activa=True)

    @admin.action(description="Desactivar colecciones seleccionadas")
    def desactivar_colecciones(self, request, queryset):
        queryset.update(activa=False)


class VarianteProductoInline(admin.TabularInline):
    model = VarianteProducto
    extra = 0


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = (
        "codigo",
        "nombre",
        "coleccion",
        "categoria",
        "precio",
        "personalizable",
        "destacado",
        "activo",
        "es_borrador",
    )
    list_filter = (
        "coleccion",
        "categoria",
        "personalizable",
        "destacado",
        "activo",
        "es_borrador",
    )
    search_fields = ("codigo", "nombre", "detalle", "descripcion", "categoria__nombre")
    filter_horizontal = ("tallas", "materiales", "piedras")
    inlines = (VarianteProductoInline,)
    actions = ("activar_productos", "desactivar_productos")

    @admin.action(description="Activar productos seleccionados")
    def activar_productos(self, request, queryset):
        omitidos = queryset.incompletos().count()
        # Publicar un borrador completo también lo saca de borrador.
        queryset.completos().update(activo=True, es_borrador=False)
        if omitidos:
            self.message_user(
                request,
                f"{omitidos} producto(s) no se activaron: les falta nombre, "
                "código, imagen o un precio mayor a cero.",
                level=messages.WARNING,
            )

    @admin.action(description="Desactivar productos seleccionados")
    def desactivar_productos(self, request, queryset):
        queryset.update(activo=False)


@admin.register(Talla)
class TallaAdmin(admin.ModelAdmin):
    list_display = ("talla_us", "talla_nacional", "diametro_interno_mm", "diametro_verificado")
    list_filter = ("diametro_verificado",)


@admin.register(Material)
class MaterialAdmin(admin.ModelAdmin):
    list_display = ("nombre",)
    search_fields = ("nombre",)


@admin.register(Piedra)
class PiedraAdmin(admin.ModelAdmin):
    list_display = ("ref", "nombre", "imagen", "orden")
    list_editable = ("nombre", "orden")
    search_fields = ("ref", "nombre")


@admin.register(VarianteProducto)
class VarianteProductoAdmin(admin.ModelAdmin):
    list_display = ("sku", "producto", "talla", "material", "stock", "precio_adicional", "activa")
    list_filter = ("activa", "material", "talla")
    search_fields = ("sku", "producto__nombre", "producto__codigo")


class DetallePedidoInline(admin.TabularInline):
    model = DetallePedido
    extra = 0
    readonly_fields = ("subtotal",)
    autocomplete_fields = ("variante",)


@admin.register(Pedido)
class PedidoAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "cliente",
        "estado",
        "total",
        "metodo_pago",
        "fecha_creacion",
        "es_demo",
    )
    list_filter = ("estado", "fecha_creacion", "es_demo")
    search_fields = (
        "cliente__username",
        "cliente__email",
        "cliente__first_name",
        "cliente__last_name",
        "direccion_envio",
    )
    date_hierarchy = "fecha_creacion"
    readonly_fields = ("fecha_creacion", "fecha_actualizacion", "total", "es_demo")
    inlines = (DetallePedidoInline,)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("cliente")

    def save_model(self, request, obj, form, change):
        estado_solicitado = form.cleaned_data["estado"]
        if change:
            estado_anterior = Pedido.objects.only("estado").get(pk=obj.pk).estado
            if estado_anterior != estado_solicitado:
                request._pedido_estado_final = estado_solicitado
                obj.estado = estado_anterior
        elif estado_solicitado != Pedido.Estado.PENDIENTE:
            request._pedido_estado_final = estado_solicitado
            obj.estado = Pedido.Estado.PENDIENTE
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        estado_final = getattr(request, "_pedido_estado_final", None)
        if estado_final and form.instance.estado != estado_final:
            form.instance.estado = estado_final
            form.instance.save()

    def delete_model(self, request, obj):
        obj.delete()

    def delete_queryset(self, request, queryset):
        for pedido in queryset.iterator():
            pedido.delete()


@admin.register(DetallePedido)
class DetallePedidoAdmin(admin.ModelAdmin):
    list_display = ("pedido", "variante", "cantidad", "precio_unitario", "subtotal")
    list_filter = ("pedido__estado",)
    search_fields = (
        "pedido__id",
        "pedido__cliente__username",
        "variante__sku",
        "variante__producto__nombre",
    )
    autocomplete_fields = ("pedido", "variante")


@admin.register(Gasto)
class GastoAdmin(admin.ModelAdmin):
    list_display = ("concepto", "monto", "fecha", "categoria", "es_demo")
    list_filter = ("categoria", "fecha", "es_demo")
    search_fields = ("concepto",)
    date_hierarchy = "fecha"


@admin.register(MetaVentas)
class MetaVentasAdmin(admin.ModelAdmin):
    list_display = ("tipo", "monto", "fecha_inicio", "fecha_fin", "es_demo")
    list_filter = ("tipo", "fecha_inicio", "es_demo")
    date_hierarchy = "fecha_inicio"
