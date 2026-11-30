from decimal import Decimal

from django.conf import settings
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models
from django.db import transaction
from django.db.models import (
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Prefetch,
    Q,
    Sum,
)
from django.utils import timezone

from . import portadas
from .upload_paths import (
    ruta_derivado_coleccion,
    ruta_derivado_producto,
    ruta_imagen_coleccion,
    ruta_imagen_producto,
)

PREFIJO_CODIGO = "AN-"

# Donde `ProductoQuerySet.con_fotografia_principal()` deja la principal precargada.
ATRIBUTO_PRINCIPAL_PRECARGADA = "principal_precargada"

MENSAJE_SIN_IMAGEN = (
    "La imagen es obligatoria para publicar. "
    "Márcalo como borrador si aún no la tienes: las fotografías se suben "
    "después de guardar el producto."
)
MENSAJE_SIN_FOTOGRAFIA_PRINCIPAL = (
    "Para publicar el producto, su galería necesita una fotografía principal. "
    "Sube al menos una fotografía o guárdalo como borrador."
)
MENSAJE_PORTADA_DOBLE = (
    "Una colección usa una sola portada: un archivo o una dirección (URL), "
    "nunca los dos. Quita uno de los dos antes de guardar."
)


class Coleccion(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)
    temporada = models.CharField(max_length=30, blank=True)
    imagen_url = models.URLField(blank=True)
    # Portada propia (Paso 04). Convive con imagen_url por compatibilidad, pero
    # una colección usa archivo O URL, nunca ambos: lo exigen `clean()` y
    # `ColeccionForm`. Son dos archivos, como en `ProductoImagen`: `imagen` es
    # el ORIGINAL limpio (su formato, sus medidas, su perfil de color) e
    # `imagen_detalle` la versión optimizada (WebP) que enseña la tienda.
    # Llegan ya validados por `core.portadas`; quien los cuida en el disco y
    # mantiene `imagen_detalle` al día es `save()`.
    imagen = models.ImageField(upload_to=ruta_imagen_coleccion, blank=True)
    imagen_detalle = models.ImageField(
        upload_to=ruta_derivado_coleccion, blank=True, editable=False
    )
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ("nombre",)
        verbose_name = "colección"
        verbose_name_plural = "colecciones"

    def __str__(self):
        return self.nombre

    @property
    def imagen_catalogo(self):
        """Dirección de la portada que enseña la tienda; cadena vacía si no tiene.

        Con archivo propio, su versión optimizada; si esa portada no la tiene
        (se guardó antes de la migración 0010 o sin pasar por el formulario),
        el propio archivo. Sin archivo, `imagen_url`. No consulta la base de
        datos.
        """
        if self.imagen:
            return (self.imagen_detalle or self.imagen).url
        return (self.imagen_url or "").strip()

    def clean(self):
        """Como mucho una portada: un archivo o una dirección, nunca los dos.

        Es la última barrera para cualquier formulario, también el del admin de
        Django; `ColeccionForm` avisa antes, junto al campo que hay que corregir.
        OJO: `save()` NO llama a `clean()`.
        """
        super().clean()
        self.imagen_url = (self.imagen_url or "").strip()
        if self.imagen and self.imagen_url:
            raise ValidationError(MENSAJE_PORTADA_DOBLE, code="portada_doble")

    def save(self, *args, **kwargs):
        """Guarda sin dejar archivos de portada sueltos (ver `core/portadas.py`).

        Vale para cualquier vía —formularios, panel, admin o consola—: si el
        guardado falla, los archivos recién escritos se borran; si la portada
        cambia, los anteriores se borran al confirmarse la transacción; y
        `imagen_detalle` queda siempre acorde con `imagen`.
        """
        campos = kwargs.get("update_fields")
        if campos is not None and portadas.CAMPO in campos:
            # El original y su versión optimizada se guardan siempre juntos.
            campos = kwargs["update_fields"] = {*campos, portadas.CAMPO_DETALLE}
        with portadas.cuidar_archivos(self, campos):
            super().save(*args, **kwargs)


class Categoria(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ("nombre",)
        verbose_name = "categoría"
        verbose_name_plural = "categorías"

    def __str__(self):
        return self.nombre


def _sin_ceros(valor):
    """Muestra 7.0 como '7' y 6.5 como '6.5' (sin tocar enteros como 10)."""
    texto = format(Decimal(str(valor)), "f")
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return texto


class Talla(models.Model):
    """Talla de anillo.

    La referencia comercial principal es la talla US. El diámetro interior en
    milímetros es la referencia física: son datos relacionados pero NO
    intercambiables, por eso el diámetro solo se considera confiable cuando
    `diametro_verificado` es verdadero (medido y validado, no calculado).
    """

    talla_us = models.DecimalField(max_digits=4, decimal_places=1, unique=True)
    diametro_interno_mm = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    talla_nacional = models.CharField(max_length=10, null=True, blank=True)
    diametro_verificado = models.BooleanField(default=False)

    class Meta:
        ordering = ("talla_us",)
        verbose_name = "talla"
        verbose_name_plural = "tallas"
        constraints = [
            models.CheckConstraint(
                condition=Q(talla_us__gt=0),
                name="talla_us_positiva",
            ),
            models.CheckConstraint(
                condition=Q(diametro_interno_mm__isnull=True)
                | Q(diametro_interno_mm__gt=0),
                name="talla_diametro_positivo",
            ),
            models.CheckConstraint(
                condition=Q(diametro_verificado=False)
                | Q(diametro_interno_mm__isnull=False),
                name="talla_verificada_con_diametro",
            ),
        ]

    def __str__(self):
        texto = f"US {_sin_ceros(self.talla_us)}"
        if self.diametro_verificado and self.diametro_interno_mm is not None:
            texto += f" ({_sin_ceros(self.diametro_interno_mm)} mm)"
        return texto


class Material(models.Model):
    nombre = models.CharField(max_length=60, unique=True)

    class Meta:
        ordering = ("nombre",)
        verbose_name = "material"
        verbose_name_plural = "materiales"

    def __str__(self):
        return self.nombre


class Piedra(models.Model):
    """Catálogo maestro de piedras, según la tabla de referencias de colores.

    `ref` es la letra comercial (A–I) que usa la empresa; `nombre` es el color.
    El maestro es único para toda la tienda. Qué piedras acepta cada producto
    se decide con la M2M `Producto.piedras` (asignada = disponible).
    """

    ref = models.CharField(max_length=3, unique=True)
    nombre = models.CharField(max_length=40, unique=True)
    imagen = models.CharField(
        max_length=120,
        blank=True,
        help_text="Ruta relativa dentro de static/, por ejemplo img/piedras/A-Cristal.webp",
    )
    orden = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ("orden", "ref")
        verbose_name = "piedra"
        verbose_name_plural = "piedras"
        constraints = [
            models.CheckConstraint(
                condition=~Q(ref=""),
                name="piedra_ref_no_vacia",
            ),
        ]

    def __str__(self):
        return f"{self.ref} - {self.nombre}"


class ProductoQuerySet(models.QuerySet):
    def publicos(self):
        """Visibilidad pública = activo, publicado y dentro de colección activa."""
        return self.filter(activo=True, es_borrador=False, coleccion__activa=True)

    def con_imagen(self):
        """Productos que tienen imagen para la tienda.

        Es la misma regla que `Producto.tiene_imagen`, escrita como consulta:
        con galería gestionada cuenta la fotografía principal; mientras no lo
        esté, cuenta `imagen_url`.
        """
        principal = ProductoImagen.objects.filter(
            producto=OuterRef("pk"), es_principal=True
        )
        return self.filter(
            (Q(galeria_gestionada=True) & Exists(principal))
            | (Q(galeria_gestionada=False) & ~Q(imagen_url=""))
        )

    def completos(self):
        """Productos que cumplen los requisitos para publicarse."""
        return (
            self.exclude(nombre="")
            .exclude(codigo="")
            .filter(precio__gt=0)
            .con_imagen()
        )

    def incompletos(self):
        return self.exclude(pk__in=self.completos().values("pk"))

    def con_fotografia_principal(self):
        """Precarga la fotografía principal de cada producto (una consulta en total).

        Para listados: así `fotografia_principal` e `imagen_catalogo` no
        consultan la base de datos producto por producto.
        """
        return self.prefetch_related(
            Prefetch(
                "imagenes",
                queryset=ProductoImagen.objects.filter(es_principal=True),
                to_attr=ATRIBUTO_PRINCIPAL_PRECARGADA,
            )
        )


class Producto(models.Model):
    """Lo que el anillo ES. Lo que SE VENDE (talla, material, stock) vive en
    VarianteProducto."""

    coleccion = models.ForeignKey(
        Coleccion,
        on_delete=models.PROTECT,
        related_name="productos",
    )
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.SET_NULL,
        related_name="productos",
        null=True,
        blank=True,
    )
    codigo = models.CharField(max_length=30, unique=True, blank=True)
    nombre = models.CharField(max_length=120)
    detalle = models.CharField(max_length=180, blank=True)
    descripcion = models.TextField(blank=True)
    precio = models.DecimalField(max_digits=12, decimal_places=2)
    imagen_url = models.URLField(blank=True)
    destacado = models.BooleanField(default=False)
    activo = models.BooleanField(default=True)
    es_borrador = models.BooleanField(default=False)
    # True = la galería (ProductoImagen) ya es la fuente de verdad de las
    # imágenes de este producto. Mientras sea False, imagen_url sigue
    # sirviendo como respaldo de lectura. Lo gestionan el servicio de galería
    # y la migración de datos; por eso no es editable en formularios.
    # Las reglas que dependen de él están en `tiene_imagen` y `con_imagen()`.
    galeria_gestionada = models.BooleanField(default=False, editable=False)
    tallas = models.ManyToManyField(
        Talla,
        blank=True,
        related_name="productos",
        verbose_name="tallas permitidas",
    )
    materiales = models.ManyToManyField(
        Material,
        blank=True,
        related_name="productos",
        verbose_name="materiales permitidos",
    )
    piedras = models.ManyToManyField(
        Piedra,
        blank=True,
        related_name="productos",
        verbose_name="piedras disponibles",
    )
    personalizable = models.BooleanField(
        default=False,
        help_text=(
            "Si está marcado, el cliente elige la piedra y el producto debe "
            "tener al menos una piedra disponible."
        ),
    )

    objects = ProductoQuerySet.as_manager()

    class Meta:
        ordering = ("-destacado", "nombre")
        constraints = [
            # 0 solo se permite mientras el producto es borrador; un precio
            # negativo nunca es válido, ni siquiera en borrador.
            models.CheckConstraint(
                condition=Q(precio__gte=0),
                name="producto_precio_no_negativo",
            ),
        ]

    def __str__(self):
        # El código es el identificador estable del producto: se muestra
        # junto al nombre para distinguir piezas en admin y listados.
        return f"{self.codigo} - {self.nombre}" if self.codigo else self.nombre

    @property
    def es_publico(self):
        return self.activo and not self.es_borrador

    @property
    def fotografia_principal(self):
        """La fotografía principal de la galería, o None si no tiene.

        No guarda el resultado: siempre refleja lo que hay en la base de datos,
        salvo que el listado la haya precargado con `con_fotografia_principal()`.
        """
        precargada = getattr(self, ATRIBUTO_PRINCIPAL_PRECARGADA, None)
        if precargada is not None:
            return precargada[0] if precargada else None
        if self.pk is None:
            return None
        return self.imagenes.filter(es_principal=True).first()

    @property
    def tiene_imagen(self):
        """¿Hay una imagen que mostrar en la tienda? (Paso 03d)

        Con galería gestionada manda la galería: hace falta su fotografía
        principal y `imagen_url` ya no cuenta. Mientras no lo esté, vale
        `imagen_url`. Es la misma regla que `ProductoQuerySet.con_imagen()`.
        """
        if self.galeria_gestionada:
            return self.fotografia_principal is not None
        return bool((self.imagen_url or "").strip())

    @property
    def imagen_catalogo(self):
        """Dirección de la imagen que representa al producto en la tienda ('' si no hay).

        De la galería se usa la versión de detalle: las tarjetas del catálogo
        son grandes y la miniatura se vería borrosa en pantallas de alta densidad.
        """
        if self.galeria_gestionada:
            principal = self.fotografia_principal
            return principal.src_detalle if principal else ""
        return (self.imagen_url or "").strip()

    @property
    def fotografias_tienda(self):
        """Fotografías de la galería en el orden en que las enseña la tienda.

        Regla aprobada: primero la principal y después las demás, según su
        posición. Elegir la principal no obliga a moverla al primer lugar de la
        galería. La primera de esta lista es la de `imagen_catalogo`.

        Lista vacía si el producto todavía no usa la galería (la tienda muestra
        entonces `imagen_url`) o si su galería se quedó vacía.
        """
        if self.pk is None or not self.galeria_gestionada:
            return []
        # `imagenes` ya viene por posición y `sorted` es estable: las que no
        # son la principal conservan ese orden entre sí.
        return sorted(self.imagenes.all(), key=lambda imagen: not imagen.es_principal)

    @classmethod
    def siguiente_codigo(cls):
        """Siguiente AN-NNNN: arranca desde el mayor número ya usado."""
        mayor = 0
        existentes = cls.objects.filter(codigo__startswith=PREFIJO_CODIGO)
        for codigo in existentes.values_list("codigo", flat=True):
            sufijo = codigo[len(PREFIJO_CODIGO):]
            if sufijo.isdigit():
                mayor = max(mayor, int(sufijo))
        return f"{PREFIJO_CODIGO}{mayor + 1:04d}"

    def asegurar_codigo(self):
        self.codigo = (self.codigo or "").strip().upper()
        if not self.codigo:
            self.codigo = self.siguiente_codigo()

    def piedras_disponibles(self):
        """Piedras que el cliente puede elegir: las asignadas al producto."""
        return self.piedras.all()

    def clean(self):
        self.asegurar_codigo()
        # Un precio negativo nunca es válido; el 0 sí, mientras sea borrador.
        if self.precio is not None and self.precio < 0:
            raise ValidationError(
                {"precio": "El precio no puede ser un valor negativo."}
            )
        if not self.es_publico:
            return
        faltantes = {}
        if not (self.nombre or "").strip():
            faltantes["nombre"] = "El nombre es obligatorio para publicar."
        if self.precio is None or self.precio <= 0:
            faltantes["precio"] = "El precio debe ser mayor a cero para publicar."
        if not self.tiene_imagen:
            if self.galeria_gestionada:
                # La galería no es un campo del formulario: el aviso es general.
                faltantes[NON_FIELD_ERRORS] = MENSAJE_SIN_FOTOGRAFIA_PRINCIPAL
            else:
                faltantes["imagen_url"] = MENSAJE_SIN_IMAGEN
        # Sin pk no se puede consultar la M2M: lo valida ProductoForm.
        if self.personalizable and self.pk and not self.piedras.exists():
            faltantes["personalizable"] = (
                "Un producto personalizable necesita al menos una piedra "
                "disponible."
            )
        if faltantes:
            raise ValidationError(faltantes)

    def save(self, *args, **kwargs):
        self.asegurar_codigo()
        super().save(*args, **kwargs)


class VarianteProducto(models.Model):
    """Lo que SE VENDE: un producto en una talla y un material concretos.

    Precio final = producto.precio + precio_adicional (no hay tabla de precios).
    """

    producto = models.ForeignKey(
        Producto,
        on_delete=models.CASCADE,
        related_name="variantes",
    )
    talla = models.ForeignKey(
        Talla,
        on_delete=models.PROTECT,
        related_name="variantes",
    )
    material = models.ForeignKey(
        Material,
        on_delete=models.PROTECT,
        related_name="variantes",
    )
    sku = models.CharField(max_length=40, unique=True)
    peso_gramos = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    precio_adicional = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    stock = models.PositiveIntegerField(default=0)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ("producto", "talla")
        verbose_name = "variante de producto"
        verbose_name_plural = "variantes de producto"
        constraints = [
            models.UniqueConstraint(
                fields=("producto", "talla", "material"),
                name="variante_unica",
            ),
            models.CheckConstraint(
                condition=Q(peso_gramos__isnull=True) | Q(peso_gramos__gt=0),
                name="variante_peso_positivo",
            ),
            models.CheckConstraint(
                condition=Q(precio_adicional__gte=0),
                name="variante_precio_adicional_no_negativo",
            ),
        ]

    def __str__(self):
        return self.sku

    @property
    def precio_final(self):
        return self.producto.precio + self.precio_adicional

    def clean(self):
        if not (self.producto_id and self.talla_id and self.material_id):
            return
        errores = {}
        if not self.producto.tallas.filter(pk=self.talla_id).exists():
            errores["talla"] = "Esta talla no está permitida para el producto."
        if not self.producto.materiales.filter(pk=self.material_id).exists():
            errores["material"] = "Este material no está permitido para el producto."
        # La restricción variante_unica vive en BD, pero en formularios
        # inline el campo `producto` no se envía y Django no la valida:
        # sin esta revisión, duplicar una variante daría un error 500
        # (IntegrityError) en vez de un mensaje legible.
        duplicada = VarianteProducto.objects.filter(
            producto_id=self.producto_id,
            talla_id=self.talla_id,
            material_id=self.material_id,
        )
        if self.pk:
            duplicada = duplicada.exclude(pk=self.pk)
        if duplicada.exists():
            errores["talla"] = (
                "Ya existe una variante con esta talla y material "
                "para el producto."
            )
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        self.sku = (self.sku or "").strip().upper()
        super().save(*args, **kwargs)


class Pedido(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "pendiente", "Pendiente"
        PAGADO = "pagado", "Pagado"
        EN_ENVIO = "en_envio", "En envío"
        ENTREGADO = "entregado", "Entregado"
        CANCELADO = "cancelado", "Cancelado"

    ESTADOS_CON_STOCK = (Estado.PAGADO, Estado.EN_ENVIO, Estado.ENTREGADO)

    cliente = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pedidos",
        limit_choices_to={"rol": "CLIENTE"},
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)
    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )
    total = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )
    metodo_pago = models.CharField(max_length=80)
    direccion_envio = models.TextField()
    es_demo = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ("-fecha_creacion",)
        verbose_name = "pedido"
        verbose_name_plural = "pedidos"
        constraints = [
            models.CheckConstraint(
                condition=Q(total__gte=0),
                name="pedido_total_no_negativo",
            ),
        ]

    def __str__(self):
        referencia = self.pk or "nuevo"
        return f"Pedido #{referencia} · {self.get_estado_display()}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.estado not in self.Estado.values:
            raise ValidationError({"estado": "El estado del pedido no es válido."})

        if self._state.adding:
            if self.cliente.rol != "CLIENTE":
                raise ValidationError(
                    {"cliente": "El pedido debe pertenecer a un usuario Cliente."}
                )
            if self.estado != self.Estado.PENDIENTE:
                raise ValidationError(
                    {"estado": "Crea el pedido pendiente y luego confirma el pago."}
                )
            self.total = Decimal("0.00")
            return super().save(*args, **kwargs)

        anterior = type(self).objects.select_for_update().get(pk=self.pk)
        tenia_stock_descontado = anterior.estado in self.ESTADOS_CON_STOCK
        debe_descontar_stock = self.estado in self.ESTADOS_CON_STOCK

        if tenia_stock_descontado and self.estado == self.Estado.PENDIENTE:
            raise ValidationError(
                {"estado": "Un pedido confirmado no puede volver a pendiente; cancélalo."}
            )
        if not tenia_stock_descontado and debe_descontar_stock:
            self._descontar_stock()
        elif (
            tenia_stock_descontado
            and self.estado == self.Estado.CANCELADO
        ):
            self._devolver_stock()

        return super().save(*args, **kwargs)

    def _detalles_por_variante(self):
        return (
            self.detalles.values("variante_id", "variante__sku")
            .annotate(cantidad_total=Sum("cantidad"))
            .order_by("variante_id")
        )

    def _descontar_stock(self):
        detalles = list(self._detalles_por_variante())
        if not detalles:
            raise ValidationError(
                {"estado": "Agrega al menos un detalle antes de confirmar el pedido."}
            )

        for detalle in detalles:
            actualizado = VarianteProducto.objects.filter(
                pk=detalle["variante_id"],
                activa=True,
                stock__gte=detalle["cantidad_total"],
            ).update(stock=F("stock") - detalle["cantidad_total"])
            if not actualizado:
                raise ValidationError(
                    {
                        "estado": (
                            "Stock insuficiente o variante inactiva: "
                            f"{detalle['variante__sku']}."
                        )
                    }
                )

    def _devolver_stock(self):
        for detalle in self._detalles_por_variante():
            VarianteProducto.objects.filter(pk=detalle["variante_id"]).update(
                stock=F("stock") + detalle["cantidad_total"]
            )

    def actualizar_total(self):
        expresion_subtotal = ExpressionWrapper(
            F("cantidad") * F("precio_unitario"),
            output_field=models.DecimalField(max_digits=14, decimal_places=2),
        )
        total = self.detalles.aggregate(total=Sum(expresion_subtotal))["total"]
        self.total = total or Decimal("0.00")
        type(self).objects.filter(pk=self.pk).update(total=self.total)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        pedido = type(self).objects.select_for_update().get(pk=self.pk)
        if pedido.estado in self.ESTADOS_CON_STOCK:
            pedido._devolver_stock()
        return super(Pedido, pedido).delete(*args, **kwargs)


class DetallePedido(models.Model):
    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.CASCADE,
        related_name="detalles",
    )
    variante = models.ForeignKey(
        VarianteProducto,
        on_delete=models.PROTECT,
        related_name="detalles_pedido",
    )
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ("pk",)
        verbose_name = "detalle de pedido"
        verbose_name_plural = "detalles de pedido"
        constraints = [
            models.UniqueConstraint(
                fields=("pedido", "variante"),
                name="detalle_pedido_variante_unico",
            ),
            models.CheckConstraint(
                condition=Q(cantidad__gt=0),
                name="detalle_pedido_cantidad_positiva",
            ),
            models.CheckConstraint(
                condition=Q(precio_unitario__gte=0),
                name="detalle_pedido_precio_no_negativo",
            ),
        ]

    def __str__(self):
        return f"{self.variante.sku} × {self.cantidad}"

    @property
    def subtotal(self):
        return self.cantidad * self.precio_unitario

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.pedido_id:
                pedido = Pedido.objects.select_for_update().get(pk=self.pedido_id)
                if pedido.estado != Pedido.Estado.PENDIENTE:
                    raise ValidationError(
                        "Los detalles solo se pueden cambiar en pedidos pendientes."
                    )

            if self.pk:
                original = type(self).objects.get(pk=self.pk)
                if original.pedido_id != self.pedido_id:
                    raise ValidationError("No se puede mover un detalle a otro pedido.")

            super().save(*args, **kwargs)
            self.pedido.actualizar_total()

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            pedido = Pedido.objects.select_for_update().get(pk=self.pedido_id)
            if pedido.estado != Pedido.Estado.PENDIENTE:
                raise ValidationError(
                    "Los detalles solo se pueden borrar de pedidos pendientes."
                )
            resultado = super().delete(*args, **kwargs)
            pedido.actualizar_total()
            return resultado


class Gasto(models.Model):
    class Categoria(models.TextChoices):
        COMPRA_MATERIAL = "compra_material", "Compra de material"
        ENVIO = "envio", "Envío"
        MARKETING = "marketing", "Marketing"
        OTROS = "otros", "Otros"

    concepto = models.CharField(max_length=160)
    monto = models.DecimalField(max_digits=14, decimal_places=2)
    fecha = models.DateField(default=timezone.localdate)
    categoria = models.CharField(max_length=20, choices=Categoria.choices)
    es_demo = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ("-fecha", "-pk")
        verbose_name = "gasto"
        verbose_name_plural = "gastos"
        constraints = [
            models.CheckConstraint(
                condition=Q(monto__gte=0),
                name="gasto_monto_no_negativo",
            ),
        ]

    def __str__(self):
        return f"{self.concepto} · {self.monto}"


class MetaVentas(models.Model):
    class Tipo(models.TextChoices):
        DIARIA = "diaria", "Diaria"
        MENSUAL = "mensual", "Mensual"

    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    monto = models.DecimalField(max_digits=14, decimal_places=2)
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField()
    es_demo = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ("-fecha_inicio", "tipo")
        verbose_name = "meta de ventas"
        verbose_name_plural = "metas de ventas"
        constraints = [
            models.CheckConstraint(
                condition=Q(monto__gte=0),
                name="meta_ventas_monto_no_negativo",
            ),
            models.CheckConstraint(
                condition=Q(fecha_fin__gte=F("fecha_inicio")),
                name="meta_ventas_rango_fechas_valido",
            ),
        ]

    def __str__(self):
        return f"Meta {self.get_tipo_display()} · {self.fecha_inicio}"


class ProductoImagen(models.Model):
    """Una fotografía de la galería de un producto.

    Cada fila tiene EXACTAMENTE una fuente: un archivo propio (`archivo`) o una
    URL externa (`url`). Una galería puede mezclar ambas.

    Garantías, por capas (ninguna sustituye a las otras):
    - Base de datos: una sola fuente por fila y, como máximo, una principal
      por producto (restricciones de `Meta.constraints`).
    - `clean()`: mensaje legible para formularios y admin. OJO: `save()` NO
      llama a `clean()`; solo lo ejecutan `full_clean()`, los ModelForm y el
      admin.
    - Servicio de galería (Paso 03b, `core/servicio_galeria.py`): cantidad
      máxima y «exactamente una principal si hay imágenes». La base de datos
      no puede exigir «al menos una principal», solo «a lo sumo una».
    - Reglas de publicación (Paso 03d): `Producto.tiene_imagen`,
      `Producto.clean()` y `ProductoQuerySet.completos()`.
    """

    producto = models.ForeignKey(
        Producto,
        on_delete=models.CASCADE,
        related_name="imagenes",
    )
    archivo = models.ImageField(upload_to=ruta_imagen_producto, blank=True)
    archivo_detalle = models.ImageField(
        upload_to=ruta_derivado_producto, blank=True, editable=False
    )
    archivo_miniatura = models.ImageField(
        upload_to=ruta_derivado_producto, blank=True, editable=False
    )
    url = models.URLField(max_length=500, blank=True)
    es_principal = models.BooleanField(default=False)
    # Sin unicidad: reordenar no debe chocar con una restricción a mitad de
    # operación. El orden se normaliza en el servicio; los empates los
    # resuelve el pk.
    orden = models.PositiveSmallIntegerField(default=0)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("orden", "pk")
        verbose_name = "imagen de producto"
        verbose_name_plural = "imágenes de producto"
        constraints = [
            models.CheckConstraint(
                condition=(Q(archivo="") & ~Q(url=""))
                | (~Q(archivo="") & Q(url="")),
                name="imagen_una_sola_fuente",
                violation_error_message=(
                    "Cada fotografía necesita exactamente una fuente: "
                    "un archivo o una URL."
                ),
            ),
            models.UniqueConstraint(
                fields=("producto",),
                condition=Q(es_principal=True),
                name="imagen_principal_unica",
                violation_error_message=(
                    "Un producto solo puede tener una fotografía principal."
                ),
            ),
        ]

    def __str__(self):
        # Solo usa campos propios: no consulta el producto (evita N+1 en listados).
        return f"Imagen {self.pk or 'nueva'} del producto {self.producto_id}"

    def clean(self):
        """Exige exactamente una fuente (archivo o URL).

        Se ejecuta aunque un ModelForm no incluya `archivo` ni `url`: Django
        omite las restricciones que tocan campos excluidos del formulario,
        pero siempre llama a `clean()`.
        """
        self.url = (self.url or "").strip()
        tiene_archivo = bool(self.archivo)
        tiene_url = bool(self.url)
        if tiene_archivo and tiene_url:
            raise ValidationError(
                "Cada fotografía debe tener una sola fuente: "
                "sube un archivo o indica una URL, no ambos."
            )
        if not tiene_archivo and not tiene_url:
            raise ValidationError(
                "Cada fotografía necesita una fuente: un archivo o una URL."
            )

    def _primera_fuente(self, *campos):
        for campo in campos:
            if campo:
                return campo.url
        return self.url

    @property
    def src(self):
        """Imagen original: archivo propio o, si no hay, la URL."""
        return self._primera_fuente(self.archivo)

    @property
    def src_miniatura(self):
        """Miniatura (~400 px) o, si no existe, original / URL."""
        return self._primera_fuente(self.archivo_miniatura, self.archivo)

    @property
    def src_detalle(self):
        """Versión de detalle (~1200 px) o, si no existe, original / URL."""
        return self._primera_fuente(self.archivo_detalle, self.archivo)
