"""Modelos del canal B2B (épica Gestión de Mayoristas, JODS-6).

`SolicitudMayorista` guarda el registro extendido de una joyería o
distribuidor que pide acceso al catálogo mayorista (VM-01, JODS-95).

Reglas que este archivo hace cumplir, y dónde:

- **El estado inicial es siempre PENDIENTE.** Es el `default` del campo y el
  servicio de registro ignora lo que llegue de fuera.
- **Unicidad condicional, no global.** El NIT es único *solo* entre
  solicitudes activas (PENDIENTE o APROBADA). Una solicitud RECHAZADA no
  bloquea: es justo lo que permite volver a solicitar tras un rechazo.
- **El NIT se guarda normalizado.** Se acepta escrito con puntos y espacios
  ("900.123.456-7") pero se persiste canónico ("900123456-7"). Sin esto, el
  mismo NIT escrito de dos formas pasaría la restricción de unicidad dos
  veces. La normalización vive en el MODELO, no solo en el servicio, porque
  el ORM (`objects.create`) y el panel de Django no pasan por el servicio.
"""

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .storage import almacenamiento_privado

ESTADOS_ACTIVOS = ("PENDIENTE", "APROBADA")

PATRON_NIT = re.compile(r"^\d{5,12}(-\d)?$")
MENSAJE_NIT = (
    "Escribe solo números; si tienes dígito de verificación, escríbelo con guion."
)


def normalizar_nit(valor):
    """Deja el NIT en su forma canónica: sin puntos ni espacios.

    "900.123.456-7" -> "900123456-7". El guion del dígito de verificación se
    conserva porque forma parte del número.
    """
    return re.sub(r"[\s.]", "", (valor or ""))


def validar_nit(valor):
    """Comprueba el formato del NIT YA normalizado.

    Se valida aparte del campo (y no con un `RegexValidator` del campo) para
    que la comprobación ocurra DESPUÉS de normalizar. Un validador de campo
    rechaza "900.123.456-7" antes de que se pueda limpiar.
    """
    if not PATRON_NIT.match(valor or ""):
        raise ValidationError({"nit": MENSAJE_NIT})


class SolicitudQuerySet(models.QuerySet):
    def activas(self):
        """Solicitudes que ocupan el NIT y el usuario: pendientes o aprobadas."""
        return self.filter(estado__in=ESTADOS_ACTIVOS)


class SolicitudMayorista(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de aprobación"
        APROBADA = "APROBADA", "Aprobada"
        RECHAZADA = "RECHAZADA", "Rechazada"

    class TipoPersona(models.TextChoices):
        NATURAL = "NATURAL", "Persona natural"
        EMPRESA = "EMPRESA", "Empresa"

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="solicitudes_mayorista",
        verbose_name="usuario",
    )
    tipo_persona = models.CharField(
        max_length=10,
        choices=TipoPersona.choices,
        default=TipoPersona.EMPRESA,
        verbose_name="tipo de persona",
    )
    # Sin `RegexValidator` en el campo a propósito: se valida en
    # `clean_fields()`, después de normalizar (ver `validar_nit`).
    nit = models.CharField(
        "NIT o cédula",
        max_length=20,
        help_text="Solo números; si tiene dígito de verificación, con guion.",
    )
    nombre_comercial = models.CharField("nombre comercial", max_length=200)
    representante_legal = models.CharField("representante legal", max_length=200)
    ciudad = models.CharField("ciudad", max_length=100)
    telefono = models.CharField("teléfono", max_length=20)
    correo = models.EmailField("correo de contacto")
    canal_venta = models.CharField(
        "dónde vende", max_length=100, blank=True,
        help_text="Tienda física, redes sociales, ferias…",
    )
    referido = models.CharField(
        "referido por", max_length=200, blank=True,
        help_text="Persona o negocio que la recomendó, si aplica.",
    )

    estado = models.CharField(
        max_length=10, choices=Estado.choices, default=Estado.PENDIENTE,
    )
    motivo_rechazo = models.TextField("motivo del rechazo", blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="solicitudes_revisadas",
        verbose_name="revisado por",
    )
    revisado_en = models.DateTimeField("revisado en", null=True, blank=True)
    creado_en = models.DateTimeField("creada en", auto_now_add=True)

    objects = SolicitudQuerySet.as_manager()

    class Meta:
        ordering = ("-creado_en",)
        verbose_name = "solicitud de mayorista"
        verbose_name_plural = "solicitudes de mayoristas"
        # Permisos propios (Q-03). NO se reutilizan los permisos automáticos
        # `change_solicitudmayorista`, porque tendrían el mismo efecto que
        # editar cualquier campo a mano y no distinguen «mirar» de «decidir».
        # Se asignan por grupo de Django: no se crea un rol nuevo (DEC-15) ni
        # se toca `is_staff` (DEC-07), así que quien revisa puede ser una
        # cuenta normal con este permiso y nada más.
        permissions = [
            (
                "ver_bandeja_solicitudesmayoristas",
                "Puede ver la bandeja de solicitudes de mayoristas",
            ),
            (
                "gestionar_solicitudesmayoristas",
                "Puede aprobar y rechazar solicitudes de mayoristas",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario"], condition=Q(estado__in=ESTADOS_ACTIVOS),
                name="mayoristas_una_activa_por_usuario",
            ),
            models.UniqueConstraint(
                fields=["nit"], condition=Q(estado__in=ESTADOS_ACTIVOS),
                name="mayoristas_nit_unico_en_activas",
            ),
        ]

    def clean_fields(self, exclude=None):
        """Normaliza el NIT antes de validar los campos.

        Django valida los campos (validadores) y después llama a `clean()`.
        Por eso la limpieza va aquí y no en `clean()`: cuando `clean()` se
        ejecuta, el error del validador ya se registró.

        Los errores se acumulan en lugar de cortarse en el primero, para que
        un formulario muestre de una vez todo lo que falta (por ejemplo, el
        NIT mal escrito *y* la ciudad vacía).
        """
        self.nit = normalizar_nit(self.nit)
        errores = {}
        try:
            validar_nit(self.nit)
        except ValidationError as exc:
            errores.update(exc.message_dict)
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as exc:
            # Los del NIT ya calculados tienen prioridad sobre los del campo.
            errores = {**exc.message_dict, **errores}
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        """Persiste siempre el NIT canónico, venga de donde venga el guardado.

        `objects.create()`, el panel de Django y las migraciones de datos no
        pasan por `clean_fields()`; sin esta línea, el NIT con puntos entraría
        a la base de datos y el `UniqueConstraint` no lo vería como duplicado.
        """
        self.nit = normalizar_nit(self.nit)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nombre_comercial} ({self.get_estado_display()})"


# ═══════════════════════════════════════════════════════════════════════
# Relación comercial activa · ClienteMayorista (anclaje común B2B)
# ═══════════════════════════════════════════════════════════════════════
#
# Separa tres responsabilidades distintas:
#   - Usuario            → identidad y autenticación.
#   - SolicitudMayorista → expediente histórico e inmutable de admisión (DEC-08).
#   - ClienteMayorista   → relación comercial vigente del negocio aprobado.
#
# Los datos comerciales se inicializan desde la solicitud aprobada al aprobar,
# pero pueden actualizarse después sin alterar el expediente histórico.
# Los documentos (DocumentoSolicitud) permanecen en SolicitudMayorista (VM-19).


class ClienteMayorista(models.Model):
    class EstadoComercial(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        SUSPENDIDO = "SUSPENDIDO", "Suspendido"

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cliente_mayorista",
        verbose_name="usuario",
    )
    solicitud_origen = models.OneToOneField(
        SolicitudMayorista,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cliente_mayorista",
        verbose_name="solicitud de origen",
    )
    tipo_persona = models.CharField(
        max_length=10,
        choices=SolicitudMayorista.TipoPersona.choices,
        default=SolicitudMayorista.TipoPersona.EMPRESA,
        verbose_name="tipo de persona",
    )
    nit = models.CharField(
        "NIT o cédula",
        max_length=20,
        help_text="Solo números; si tiene dígito de verificación, con guion.",
    )
    nombre_comercial = models.CharField("nombre comercial", max_length=200)
    representante_legal = models.CharField("representante legal", max_length=200)
    ciudad = models.CharField("ciudad", max_length=100)
    telefono = models.CharField("teléfono", max_length=20)
    correo = models.EmailField("correo comercial")
    canal_venta = models.CharField(
        "dónde vende",
        max_length=100,
        blank=True,
        help_text="Tienda física, redes sociales, ferias…",
    )
    referido = models.CharField(
        "referido por",
        max_length=200,
        blank=True,
        help_text="Persona o negocio que la recomendó, si aplica.",
    )
    estado_comercial = models.CharField(
        "estado comercial",
        max_length=15,
        choices=EstadoComercial.choices,
        default=EstadoComercial.ACTIVO,
    )
    aprobado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="clientes_mayoristas_aprobados",
        verbose_name="aprobado por",
    )
    aprobado_en = models.DateTimeField("aprobado en", null=True, blank=True)
    creado_en = models.DateTimeField("creado en", auto_now_add=True)
    actualizado_en = models.DateTimeField("actualizado en", auto_now=True)

    class Meta:
        ordering = ("nombre_comercial", "pk")
        verbose_name = "cliente mayorista"
        verbose_name_plural = "clientes mayoristas"
        constraints = [
            models.UniqueConstraint(
                fields=["nit"],
                condition=Q(estado_comercial="ACTIVO"),
                name="mayoristas_cliente_nit_unico_activo",
            ),
        ]

    @property
    def esta_activo(self):
        return self.estado_comercial == self.EstadoComercial.ACTIVO

    def clean_fields(self, exclude=None):
        self.nit = normalizar_nit(self.nit)
        errores = {}
        try:
            validar_nit(self.nit)
        except ValidationError as exc:
            errores.update(exc.message_dict)
        try:
            super().clean_fields(exclude=exclude)
        except ValidationError as exc:
            errores = {**exc.message_dict, **errores}
        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        self.nit = normalizar_nit(self.nit)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nombre_comercial} ({self.nit})"


# ═══════════════════════════════════════════════════════════════════════
# VM-16 (JODS-110) · Tramos de precio de referencia
# ═══════════════════════════════════════════════════════════════════════
#
# DEC-02: los tramos (10–29, 30–59, 60+) SON CONFIGURABLES y viven en la base
# de datos. NO se siembra ningún porcentaje: el campo arranca en NULL y un
# administrador lo define desde el panel. Mientras no haya porcentaje, el
# sistema NO calcula nada y la pantalla lo dice (DEC-18).
#
# Por qué el porcentaje es NULL y no 0:
#   ``0`` es un valor comercial válido («sin descuento»). Si se usara 0 para
#   «no configurado», no habría forma de distinguir «este tramo no tiene
#   descuento» de «este tramo está sin definir», y el catálogo mostraría un
#   precio como si estuviera configurado cuando en realidad nadie lo decidió.


class TramoPrecioReferencia(models.Model):
    """Un rango de cantidad con su porcentaje de referencia (VM-16, JODS-110).

    El porcentaje es opcional a propósito: mientras esté en NULL, el tramo
    existe pero NO se aplica. Es la forma de que la estructura (los tres
    rangos que acordó el negocio) exista sin inventar cifras comerciales.
    """

    class Alcance(models.TextChoices):
        MAYORISTA = "MAYORISTA", "Mayorista"

    nombre = models.CharField(
        "nombre del tramo", max_length=60,
        help_text="Cómo lo verá el equipo en el panel, por ejemplo «Medio mayorista».",
    )
    cantidad_minima = models.PositiveIntegerField(
        "cantidad mínima",
        help_text="Desde cuántas unidades aplica el tramo.",
    )
    cantidad_maxima = models.PositiveIntegerField(
        "cantidad máxima", null=True, blank=True,
        help_text=(
            "Hasta cuántas unidades aplica. Déjalo vacío para «sin límite» "
            "(el tramo de 60 o más)."
        ),
    )
    porcentaje = models.DecimalField(
        "porcentaje de referencia",
        max_digits=5, decimal_places=2,
        null=True, blank=True,
        help_text=(
            "Porcentaje que se muestra como referencia sobre el precio. "
            "Déjalo vacío mientras no esté definido: sin porcentaje no se "
            "calcula nada y no se inventa ninguna cifra."
        ),
    )
    activo = models.BooleanField("activo", default=True)
    creado_en = models.DateTimeField("creado en", auto_now_add=True)

    class Meta:
        ordering = ("cantidad_minima",)
        verbose_name = "tramo de precio de referencia"
        verbose_name_plural = "tramos de precio de referencia"
        constraints = [
            models.CheckConstraint(
                condition=Q(cantidad_minima__gte=1),
                name="tramo_cantidad_minima_positiva",
            ),
            models.CheckConstraint(
                condition=Q(cantidad_maxima__isnull=True)
                | Q(cantidad_maxima__gte=models.F("cantidad_minima")),
                name="tramo_rango_coherente",
            ),
            models.CheckConstraint(
                condition=Q(porcentaje__isnull=True)
                | (Q(porcentaje__gte=0) & Q(porcentaje__lte=100)),
                name="tramo_porcentaje_valido",
            ),
        ]

    def __str__(self):
        rango = (
            f"{self.cantidad_minima}+"
            if self.cantidad_maxima is None
            else f"{self.cantidad_minima}–{self.cantidad_maxima}"
        )
        if self.porcentaje is None:
            return f"{self.nombre} ({rango}, sin porcentaje)"
        return f"{self.nombre} ({rango}, {self.porcentaje}%)"

    @property
    def configurado(self):
        """True si el tramo tiene un porcentaje definido y puede aplicarse."""
        return self.porcentaje is not None

    @property
    def rango_display(self):
        """Texto del rango para pantalla: «10 – 29» o «60 o más»."""
        if self.cantidad_maxima is None:
            return f"{self.cantidad_minima} o más"
        return f"{self.cantidad_minima} – {self.cantidad_maxima}"

    def clean(self):
        """Mensajes legibles; las restricciones de BD siguen detrás."""
        errores = {}
        if (
            self.cantidad_maxima is not None
            and self.cantidad_minima is not None
            and self.cantidad_maxima < self.cantidad_minima
        ):
            errores["cantidad_maxima"] = (
                "La cantidad máxima no puede ser menor que la mínima."
            )
        if self.porcentaje is not None and not (0 <= self.porcentaje <= 100):
            errores["porcentaje"] = "El porcentaje debe estar entre 0 y 100."
        if errores:
            raise ValidationError(errores)


class CondicionComercialMayorista(models.Model):
    """Condición comercial particular de un `ClienteMayorista` (VM-16, JODS-110).

    Complementa —sin modificar ni duplicar— los tramos globales de
    `TramoPrecioReferencia` ni `configuracion.PoliticaComercial`.

    - `porcentaje_descuento` admite NULL (DEC-18): NULL significa «sin definir»,
      mientras que 0.00 es un porcentaje comercial explícito.
    - `cantidad_minima` es opcional: NULL significa que la condición aplica
      desde 1 unidad; con un valor entero ≥ 1 exige alcanzar esa cantidad.
    - `vigente_desde` / `vigente_hasta` son opcionales para acotar vigencia.
    - La política de precedencia frente a tramos globales se resuelve en
      `servicios.resolver_precio_referencia()`, nunca acumulando porcentajes.
    """

    cliente = models.OneToOneField(
        ClienteMayorista,
        on_delete=models.CASCADE,
        related_name="condicion_comercial",
        verbose_name="cliente mayorista",
    )
    porcentaje_descuento = models.DecimalField(
        "porcentaje de descuento (%)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Porcentaje individual de referencia (0 a 100). Déjalo vacío "
            "mientras no esté definido (DEC-18)."
        ),
    )
    cantidad_minima = models.PositiveIntegerField(
        "cantidad mínima",
        null=True,
        blank=True,
        help_text=(
            "Unidades mínimas para aplicar esta condición. Déjalo vacío "
            "si aplica desde 1 unidad."
        ),
    )
    vigente_desde = models.DateField(
        "vigente desde",
        null=True,
        blank=True,
        help_text="Fecha de inicio de vigencia (opcional).",
    )
    vigente_hasta = models.DateField(
        "vigente hasta",
        null=True,
        blank=True,
        help_text="Fecha de fin de vigencia (opcional).",
    )
    notas = models.TextField(
        "notas comerciales",
        blank=True,
        help_text="Contexto interno de la condición acordada (no visible al cliente).",
    )
    activa = models.BooleanField("activa", default=True)
    actualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="condiciones_mayoristas_actualizadas",
        verbose_name="actualizado por",
    )
    creado_en = models.DateTimeField("creada en", auto_now_add=True)
    actualizado_en = models.DateTimeField("actualizada en", auto_now=True)

    class Meta:
        ordering = ("cliente__nombre_comercial", "pk")
        verbose_name = "condición comercial mayorista"
        verbose_name_plural = "condiciones comerciales mayoristas"
        constraints = [
            models.CheckConstraint(
                condition=Q(porcentaje_descuento__isnull=True)
                | (Q(porcentaje_descuento__gte=0) & Q(porcentaje_descuento__lte=100)),
                name="condicion_porcentaje_valido",
            ),
            models.CheckConstraint(
                condition=Q(cantidad_minima__isnull=True) | Q(cantidad_minima__gte=1),
                name="condicion_cantidad_minima_positiva",
            ),
            models.CheckConstraint(
                condition=Q(vigente_desde__isnull=True)
                | Q(vigente_hasta__isnull=True)
                | Q(vigente_hasta__gte=models.F("vigente_desde")),
                name="condicion_vigencia_coherente",
            ),
        ]

    @property
    def configurada(self):
        """True si tiene un porcentaje explícito definido (0 % cuenta; NULL no)."""
        return self.porcentaje_descuento is not None

    def es_vigente(self, fecha=None):
        """True si la condición está activa y dentro del rango de vigencia."""
        if not self.activa:
            return False
        if fecha is None:
            from django.utils import timezone

            fecha = timezone.localdate()
        if self.vigente_desde and fecha < self.vigente_desde:
            return False
        if self.vigente_hasta and fecha > self.vigente_hasta:
            return False
        return True

    def aplica_a_cantidad(self, cantidad):
        """True si `cantidad` (≥ 1) alcanza el mínimo configurado (o 1 si es NULL)."""
        if not cantidad or cantidad < 1:
            return False
        minimo = self.cantidad_minima or 1
        return cantidad >= minimo

    def clean(self):
        errores = {}
        if self.porcentaje_descuento is not None and not (
            0 <= self.porcentaje_descuento <= 100
        ):
            errores["porcentaje_descuento"] = (
                "El porcentaje debe estar entre 0 y 100."
            )
        if self.cantidad_minima is not None and self.cantidad_minima < 1:
            errores["cantidad_minima"] = "La cantidad mínima debe ser al menos 1."
        if (
            self.vigente_desde is not None
            and self.vigente_hasta is not None
            and self.vigente_hasta < self.vigente_desde
        ):
            errores["vigente_hasta"] = (
                "La fecha de fin de vigencia no puede ser anterior al inicio."
            )
        if errores:
            raise ValidationError(errores)

    def __str__(self):
        pct = (
            f"{self.porcentaje_descuento}%"
            if self.porcentaje_descuento is not None
            else "sin porcentaje"
        )
        return f"Condición de {self.cliente.nombre_comercial} ({pct})"


# ═══════════════════════════════════════════════════════════════════════
# VM-18 (JODS-112) · Observaciones comerciales internas
# ═══════════════════════════════════════════════════════════════════════

MAX_LONGITUD_OBSERVACION = 2000


class ObservacionComercial(models.Model):
    """Registro interno de observaciones comerciales por cliente mayorista (VM-18 · JODS-112).

    Es un historial estrictamente interno (solo personal con permiso explícito):
    nunca se muestra al rol `MAYORISTA`. El `autor` siempre lo asigna el backend
    a partir del usuario autenticado y el panel no expone borrado ordinario.
    """

    cliente = models.ForeignKey(
        ClienteMayorista,
        on_delete=models.CASCADE,
        related_name="observaciones",
        verbose_name="cliente mayorista",
    )
    cotizacion = models.ForeignKey(
        "SolicitudCotizacion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="observaciones",
        verbose_name="solicitud de cotización",
        help_text="Vínculo opcional con una solicitud de cotización del mismo cliente.",
    )
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="observaciones_mayoristas_creadas",
        verbose_name="autor",
    )
    contenido = models.TextField(
        "observación comercial",
        help_text=(
            f"Nota interna de seguimiento comercial (máximo {MAX_LONGITUD_OBSERVACION} "
            f"caracteres). Nunca visible para el cliente mayorista."
        ),
    )
    creado_en = models.DateTimeField("registrada el", auto_now_add=True)

    class Meta:
        ordering = ("-creado_en", "-pk")
        verbose_name = "observación comercial"
        verbose_name_plural = "observaciones comerciales"
        constraints = [
            models.CheckConstraint(
                condition=~Q(contenido=""),
                name="observacion_contenido_no_vacio",
            ),
        ]

    def clean(self):
        texto = (self.contenido or "").strip()
        if not texto:
            raise ValidationError(
                {"contenido": "Escribe una observación comercial antes de guardar."}
            )
        if len(texto) > MAX_LONGITUD_OBSERVACION:
            raise ValidationError(
                {
                    "contenido": (
                        f"La observación no puede superar "
                        f"{MAX_LONGITUD_OBSERVACION} caracteres."
                    )
                }
            )
        if (
            self.cotizacion_id
            and self.cliente_id
            and self.cotizacion.cliente_id != self.cliente_id
        ):
            raise ValidationError(
                {
                    "cotizacion": (
                        "La solicitud de cotización seleccionada no pertenece "
                        "a este cliente mayorista."
                    )
                }
            )
        self.contenido = texto

    def __str__(self):
        extracto = (self.contenido or "")[:50]
        return f"{self.cliente.nombre_comercial} · {extracto}"


# ═══════════════════════════════════════════════════════════════════════
# VM-04 (JODS-98) · Solicitudes de cotización personalizada
# ═══════════════════════════════════════════════════════════════════════


class SolicitudCotizacion(models.Model):
    """Solicitud de cotización personalizada enviada por un mayorista activo (VM-04 · JODS-98).

    Reglas comerciales y de integridad:
      - No genera pedidos, ventas ni reservas de inventario.
      - Todos los importes almacenados en sus ítems son exclusivamente de
        referencia (DEC-03), calculados en el servidor a partir de la variante
        y las condiciones vigentes en el momento de la solicitud.
      - Los estados (`PENDIENTE`, `EN_REVISION`, `ATENDIDA`, `CERRADA`) y la
        ausencia de vencimiento automático representan el flujo mínimo de
        atención mientras negocio confirma la máquina de estados definitiva y
        las reglas de caducidad comercial.
    """

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        EN_REVISION = "EN_REVISION", "En revisión"
        ATENDIDA = "ATENDIDA", "Atendida"
        CERRADA = "CERRADA", "Cerrada"

    cliente = models.ForeignKey(
        ClienteMayorista,
        on_delete=models.PROTECT,
        related_name="solicitudes_cotizacion",
        verbose_name="cliente mayorista",
    )
    estado = models.CharField(
        "estado",
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
        db_index=True,
    )
    notas_cliente = models.TextField(
        "comentarios del cliente",
        blank=True,
        help_text="Especificaciones adicionales, plazos deseados o comentarios del mayorista.",
    )
    respuesta_comercial = models.TextField(
        "respuesta comercial",
        blank=True,
        help_text="Seguimiento o respuesta visible para el mayorista registrada por el equipo comercial.",
    )
    atendido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cotizaciones_mayoristas_atendidas",
        verbose_name="atendido por",
    )
    creado_en = models.DateTimeField("solicitada el", auto_now_add=True)
    actualizado_en = models.DateTimeField("actualizada el", auto_now=True)

    class Meta:
        ordering = ("-creado_en", "-pk")
        verbose_name = "solicitud de cotización"
        verbose_name_plural = "solicitudes de cotización"
        permissions = [
            (
                "gestionar_solicitudescotizacion",
                "Puede gestionar solicitudes de cotización mayoristas",
            ),
        ]

    @property
    def esta_abierta(self):
        return self.estado in (self.Estado.PENDIENTE, self.Estado.EN_REVISION)

    @property
    def total_orientativo(self):
        from decimal import Decimal

        return sum(
            (item.subtotal_referencia for item in self.items.all()),
            Decimal("0.00"),
        )

    @property
    def cantidad_total(self):
        return sum(item.cantidad for item in self.items.all())

    def __str__(self):
        return f"Cotización #{self.pk or 'nueva'} · {self.cliente.nombre_comercial} ({self.get_estado_display()})"


class ItemSolicitudCotizacion(models.Model):
    """Línea de una solicitud de cotización con instantánea orientativa calculada en servidor."""

    solicitud = models.ForeignKey(
        SolicitudCotizacion,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="solicitud de cotización",
    )
    variante = models.ForeignKey(
        "core.VarianteProducto",
        on_delete=models.PROTECT,
        related_name="items_cotizacion_mayorista",
        verbose_name="variante de producto",
    )
    cantidad = models.PositiveIntegerField("cantidad")
    precio_base_referencia = models.DecimalField(
        "precio base de referencia",
        max_digits=12,
        decimal_places=2,
    )
    porcentaje_referencia = models.DecimalField(
        "descuento de referencia (%)",
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )
    precio_unitario_referencia = models.DecimalField(
        "precio unitario de referencia",
        max_digits=12,
        decimal_places=2,
    )
    subtotal_referencia = models.DecimalField(
        "subtotal orientativo",
        max_digits=14,
        decimal_places=2,
    )
    origen_descuento = models.CharField(
        "origen del descuento",
        max_length=20,
        blank=True,
        default="",
    )

    class Meta:
        ordering = ("pk",)
        verbose_name = "ítem de solicitud de cotización"
        verbose_name_plural = "ítems de solicitud de cotización"
        constraints = [
            models.CheckConstraint(
                condition=Q(cantidad__gte=1),
                name="item_cotizacion_cantidad_positiva",
            ),
            models.CheckConstraint(
                condition=(
                    Q(precio_base_referencia__gte=0)
                    & Q(precio_unitario_referencia__gte=0)
                    & Q(subtotal_referencia__gte=0)
                ),
                name="item_cotizacion_precios_no_negativos",
            ),
            models.CheckConstraint(
                condition=Q(porcentaje_referencia__isnull=True)
                | (
                    Q(porcentaje_referencia__gte=0)
                    & Q(porcentaje_referencia__lte=100)
                ),
                name="item_cotizacion_porcentaje_valido",
            ),
        ]

    def __str__(self):
        return f"{self.variante} × {self.cantidad}"


# ═══════════════════════════════════════════════════════════════════════
# Días hábiles (RN-VM-06) · Calendario de festivos
# ═══════════════════════════════════════════════════════════════════════
#
# RN-VM-06 pide responder una cotización en 24–48 HORAS HÁBILES. «Hábil» no es
# «día de semana»: en Colombia hay festivos que caen en lunes y días que no
# cambian de fecha (Semana Santa). Por eso el cálculo necesita un calendario.
#
# Los festivos NO se escriben en el código: se guardan en la base de datos,
# porque cambian cada año y quien debe poder corregirlos es el administrador,
# no un programador. La tabla arranca VACÍA y el cálculo, sin festivos
# cargados, solo descuenta fines de semana: es el comportamiento correcto
# para un año sin calendario, y la pantalla lo indica.


class DiaNoHabil(models.Model):
    """Un día que no cuenta como hábil (festivo o cierre) (RN-VM-06).

    Solo los días que NO son sábado ni domingo necesitan estar aquí: el
    cálculo ya descuenta los fines de semana por su cuenta.
    """

    fecha = models.DateField("fecha", unique=True)
    nombre = models.CharField(
        "nombre", max_length=120,
        help_text="Por ejemplo «Día de la Independencia» o «Cierre por inventario».",
    )

    class Meta:
        ordering = ("fecha",)
        verbose_name = "día no hábil"
        verbose_name_plural = "días no hábiles"

    def __str__(self):
        return f"{self.fecha:%d/%m/%Y} · {self.nombre}"

    def clean(self):
        """Un sábado o domingo no necesita registrarse: ya no es hábil."""
        if self.fecha and self.fecha.weekday() >= 5:
            raise ValidationError(
                {
                    "fecha": (
                        "Los sábados y domingos ya no cuentan como hábiles. "
                        "No hace falta registrarlos."
                    )
                }
            )


# ═══════════════════════════════════════════════════════════════════════
# VM-19 (JODS-113) · Documentación del cliente mayorista
# ═══════════════════════════════════════════════════════════════════════
#
# DEC-10: los documentos son sensibles y viven en almacenamiento PRIVADO. La
# descarga pasa siempre por una vista con permisos; nunca hay una URL pública.
# DEC-11: no se borran automáticamente. Si una persona vuelve a solicitar, sus
# documentos anteriores siguen ahí como historial de lo que se revisó.
# DEC-16: los tipos documentales son configurables y NO hay requisitos
# obligatorios hasta que comercial los confirme. Por eso `TipoDocumento` no
# trae datos sembrados y nada en el sistema exige tener documentos.
# DEC-09: los carga el Administrador. El mayorista los consulta y descarga.


class TipoDocumento(models.Model):
    """Catálogo de tipos documentales (DEC-16), configurable en el panel.

    Nace vacío: qué documentos se piden es una decisión comercial pendiente.
    `obligatorio` existe para cuando se decida, pero **no está aplicado** en
    ninguna validación todavía; dejarlo puesto con valor `False` y sin uso es
    preferible a inventar una lista de requisitos.
    """

    nombre = models.CharField("nombre", max_length=80, unique=True)
    descripcion = models.TextField("descripción", blank=True)
    obligatorio = models.BooleanField(
        "obligatorio",
        default=False,
        help_text=(
            "Reservado para cuando comercial confirme qué documentos son "
            "imprescindibles. Hoy no se exige ninguno."
        ),
    )
    activo = models.BooleanField("activo", default=True)

    class Meta:
        ordering = ("nombre",)
        verbose_name = "tipo de documento"
        verbose_name_plural = "tipos de documento"

    def __str__(self):
        return self.nombre


def ruta_documento_mayorista(instancia, nombre_original):
    """`upload_to`: delega en el almacén privado (ver `mayoristas/storage.py`)."""
    from .storage import ruta_documento

    return ruta_documento(instancia, nombre_original)


class DocumentoSolicitud(models.Model):
    """Un archivo adjunto a una solicitud mayorista (VM-19, JODS-113).

    Decisión de diseño: el documento se enlaza a la SOLICITUD, no al usuario.
    Así, cuando alguien vuelve a solicitar tras un rechazo (DEC-08), los
    documentos de la solicitud anterior quedan asociados a esa solicitud y no
    se mezclan con los de la nueva. Es el historial que un revisor necesita.

    El archivo NO tiene URL pública (DEC-10): `archivo.url` no es utilizable y
    la descarga se hace por `mayoristas:descargar_documento`, que comprueba
    permisos. No hay `on_delete=CASCADE` desde el tipo documental: borrar un
    tipo no puede borrar documentos ya recibidos (DEC-11); se usa PROTECT.
    """

    solicitud = models.ForeignKey(
        SolicitudMayorista,
        on_delete=models.CASCADE,
        related_name="documentos",
        verbose_name="solicitud",
    )
    tipo = models.ForeignKey(
        TipoDocumento,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="tipo de documento",
        null=True,
        blank=True,
        help_text="Opcional mientras no haya tipos configurados (DEC-16).",
    )
    archivo = models.FileField(
        "archivo",
        upload_to=ruta_documento_mayorista,
        storage=almacenamiento_privado,
        max_length=255,
    )
    nombre_original = models.CharField("nombre original", max_length=255, blank=True)
    descripcion = models.CharField("descripción", max_length=200, blank=True)
    subido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="documentos_subidos",
        verbose_name="subido por",
    )
    subido_en = models.DateTimeField("subido en", auto_now_add=True)

    class Meta:
        ordering = ("-subido_en",)
        verbose_name = "documento de solicitud"
        verbose_name_plural = "documentos de solicitud"

    def __str__(self):
        return f"{self.nombre_original or 'documento'} · {self.solicitud_id}"

    def save(self, *args, **kwargs):
        """Guarda el nombre original la primera vez, para poder mostrarlo."""
        if not self.nombre_original and self.archivo:
            self.nombre_original = self.archivo.name.rsplit("/", 1)[-1][:255]
        super().save(*args, **kwargs)

    @property
    def extension(self):
        """Extensión en minúsculas, para el icono de la lista."""
        nombre = self.nombre_original or (self.archivo.name if self.archivo else "")
        return nombre.rsplit(".", 1)[-1].lower() if "." in nombre else ""

    @property
    def tamano_legible(self):
        """Tamaño en KB o MB, para mostrarlo sin números largos."""
        try:
            bytes_archivo = self.archivo.size
        except (OSError, ValueError):
            return "—"
        if bytes_archivo >= 1024 * 1024:
            return f"{bytes_archivo / (1024 * 1024):.1f} MB"
        return f"{max(bytes_archivo // 1024, 1)} KB"
