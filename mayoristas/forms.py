"""Formularios del canal B2B.

`SolicitudMayoristaForm` (VM-01, JODS-95) es el registro extendido del
mayorista. El NIT se normaliza y valida en el modelo; aquí se replica la
misma comprobación en `clean_nit` para que el mensaje aparezca junto al campo
del formulario y no como error general.
"""

from django import forms

from core.models import VarianteProducto
from .models import (
    MAX_LONGITUD_OBSERVACION,
    MENSAJE_NIT,
    PATRON_NIT,
    ClienteMayorista,
    CondicionComercialMayorista,
    DiaNoHabil,
    ObservacionComercial,
    SolicitudCotizacion,
    SolicitudMayorista,
    TipoDocumento,
    TramoPrecioReferencia,
    normalizar_nit,
)


class SolicitudMayoristaForm(forms.ModelForm):
    """Registro de una joyería o distribuidor que pide acceso al catálogo B2B."""

    class Meta:
        model = SolicitudMayorista
        fields = (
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
        labels = {
            "tipo_persona": "Tipo de persona",
            "nit": "NIT o cédula",
            "nombre_comercial": "Nombre comercial",
            "representante_legal": "Representante legal",
            "ciudad": "Ciudad",
            "telefono": "Teléfono",
            "correo": "Correo de contacto",
            "canal_venta": "¿Dónde vende?",
            "referido": "¿Quién te refirió?",
        }
        help_texts = {
            "tipo_persona": "Elige «Empresa» si compras con NIT y «Persona natural» si es con cédula.",
            "nit": "Solo números. Si tiene dígito de verificación, escríbelo con guion. Los puntos no hacen falta.",
            "representante_legal": "Nombre completo de quien representa a la empresa.",
            "correo": "Aquí recibirás el resultado de tu solicitud.",
            "canal_venta": "Opcional. Tienda física, redes sociales, ferias…",
            "referido": "Opcional. Persona o negocio que te recomendó.",
        }
        widgets = {
            "nit": forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
            "telefono": forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"}),
            "correo": forms.EmailInput(attrs={"autocomplete": "email"}),
            "nombre_comercial": forms.TextInput(attrs={"autocomplete": "organization"}),
            "ciudad": forms.TextInput(attrs={"autocomplete": "address-level2"}),
        }

    def clean_nit(self):
        """Devuelve el NIT en su forma canónica ("900123456-7").

        Se acepta escrito con puntos y espacios; lo que se guarda y lo que se
        compara contra la restricción de unicidad es siempre el valor limpio.
        """
        valor = normalizar_nit(self.cleaned_data.get("nit"))
        if not PATRON_NIT.match(valor):
            raise forms.ValidationError(MENSAJE_NIT, code="nit_invalido")
        return valor


# ═══════════════════════════════════════════════════════════════════════
# VM-02 (JODS-96) · Rechazo con motivo
# ═══════════════════════════════════════════════════════════════════════

class RechazoSolicitudForm(forms.Form):
    """Motivo del rechazo, obligatorio.

    Es un `forms.Form` y no un `ModelForm` a propósito: el rechazo no «edita»
    la solicitud, la decide. Que el formulario no conozca el modelo impide que
    alguien envíe campos extra y termine cambiando otra cosa que no sea el
    motivo (el estado y el revisor los pone el servicio).
    """

    motivo = forms.CharField(
        label="Motivo del rechazo",
        max_length=500,
        # Mensaje propio: «Este campo es obligatorio» no explica que el texto
        # lo va a leer el cliente y por eso se exige.
        error_messages={
            "required": (
                "Escribe el motivo del rechazo: el cliente lo verá y podrá "
                "corregir lo que haga falta."
            )
        },
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "maxlength": 500,
                "placeholder": (
                    "Explica qué debe corregir la persona para volver a solicitar. "
                    "Este texto le llega por correo."
                ),
            }
        ),
        help_text=(
            "Lo que escribas aquí lo va a leer quien solicitó. Sé concreto: "
            "qué falta o qué debe corregir."
        ),
    )

    def clean_motivo(self):
        """El motivo no puede ser solo espacios en blanco."""
        valor = (self.cleaned_data.get("motivo") or "").strip()
        if not valor:
            raise forms.ValidationError(
                "Escribe el motivo del rechazo: el cliente lo verá.",
                code="motivo_vacio",
            )
        return valor

# ═══════════════════════════════════════════════════════════════════════
# VM-03 (JODS-97) · Cálculo orientativo de precio de referencia
# ═══════════════════════════════════════════════════════════════════════
# El formulario NO calcula nada: valida que lo que llega del navegador sea utilizable y entrega la variante y la cantidad. El precio lo pone el servicio, siempre a partir de la variante leída de la base de datos.
#
# A propósito no existe un campo «precio»: si el navegador manda uno, se ignora por construcción, no porque alguien lo descarte a mano.


class CalculoPrecioMayoristaForm(forms.Form):
    """Variante + cantidad. El producto viene de la URL, no del POST.

    Fijar el producto en la vista evita el ataque obvio: enviar el id de un producto barato con la cantidad de uno caro, o el de un producto de otra colección que no esté en el catálogo B2B. """

    variante = forms.ModelChoiceField(
        queryset=VarianteProducto.objects.none(),
        label="Variante",
        empty_label=None,
        error_messages={
            "required": "Elige una variante.",
            "invalid_choice": "Esa variante no está disponible para este producto.",
        },
    )
    cantidad = forms.IntegerField(
        label="Cantidad",
        min_value=1,
        max_value=100000,
        error_messages={
            "required": "Indica cuántas unidades quieres calcular.",
            "invalid": "La cantidad debe ser un número entero.",
            "min_value": "La cantidad debe ser al menos 1.",
            "max_value": "La cantidad no puede superar las 100.000 unidades.",
        },
    )

    def __init__(self, *args, variantes=None, **kwargs):
        """`variantes` debe ser el resultado de `selectors.variantes_disponibles_de(producto)`.

        Se pasa desde la vista y no se consulta aquí porque el selector ya conoce las reglas de «disponible» (activa + stock > 0) y no conviene tener dos definiciones.

        Si no hay variantes, el desplegable queda vacío y el formulario no es válido: no se ofrece un control que no puede funcionar.
        """
        super().__init__(*args, **kwargs)
        variantes = list(variantes or [])
        self.fields["variante"].queryset = VarianteProducto.objects.filter(
            pk__in=[v.pk for v in variantes]
        ).select_related("talla", "material").order_by("precio_adicional", "sku")

        if variantes:
            # Solo se preselecciona cuando hay una única opción: elegir por el usuario cuando hay varias supondría decidirle el precio.
            if len(variantes) == 1:
                self.fields["variante"].initial = variantes[0].pk
        else:
            self.fields["variante"].disabled = True
            self.fields["variante"].help_text = (
                "Este producto no tiene variantes disponibles ahora mismo."
            )


# ═══════════════════════════════════════════════════════════════════════
# Gestión mayorista en el panel · Formularios administrativos
# ═══════════════════════════════════════════════════════════════════════


class ClienteMayoristaForm(forms.ModelForm):
    """Edición de los datos comerciales vigentes de un `ClienteMayorista`.

    No toca `usuario`, `solicitud_origen`, `aprobado_por` ni `aprobado_en`, preservando intacto el expediente histórico aprobado (DEC-08).
    """

    class Meta:
        model = ClienteMayorista
        fields = (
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
        widgets = {
            "nit": forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
            "telefono": forms.TextInput(attrs={"inputmode": "tel"}),
            "correo": forms.EmailInput(attrs={"autocomplete": "email"}),
        }

    def clean_nit(self):
        valor = normalizar_nit(self.cleaned_data.get("nit"))
        if not PATRON_NIT.match(valor):
            raise forms.ValidationError(MENSAJE_NIT, code="nit_invalido")
        return valor


class TramoPrecioReferenciaForm(forms.ModelForm):
    class Meta:
        model = TramoPrecioReferencia
        fields = ("nombre", "cantidad_minima", "cantidad_maxima", "porcentaje", "activo")
        widgets = {
            "porcentaje": forms.NumberInput(attrs={"step": "0.01", "min": "0", "max": "100"}),
        }


class TipoDocumentoForm(forms.ModelForm):
    class Meta:
        model = TipoDocumento
        fields = ("nombre", "descripcion", "obligatorio", "activo")
        widgets = {
            "descripcion": forms.Textarea(attrs={"rows": 3}),
        }


class DiaNoHabilForm(forms.ModelForm):
    class Meta:
        model = DiaNoHabil
        fields = ("fecha", "nombre")
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date"}),
        }


class CondicionComercialMayoristaForm(forms.ModelForm):
    """Configuración de condición comercial particular por mayorista (VM-16)."""

    class Meta:
        model = CondicionComercialMayorista
        fields = (
            "porcentaje_descuento",
            "cantidad_minima",
            "vigente_desde",
            "vigente_hasta",
            "notas",
            "activa",
        )
        widgets = {
            "porcentaje_descuento": forms.NumberInput(
                attrs={"step": "0.01", "min": "0", "max": "100"}
            ),
            "cantidad_minima": forms.NumberInput(attrs={"min": "1"}),
            "vigente_desde": forms.DateInput(attrs={"type": "date"}),
            "vigente_hasta": forms.DateInput(attrs={"type": "date"}),
            "notas": forms.Textarea(attrs={"rows": 3}),
        }


class ObservacionComercialForm(forms.ModelForm):
    """Alta de observación comercial interna (VM-18 · JODS-112).

    Expone exclusivamente `contenido`: `cliente` y `autor` los resuelve el backend a partir de la ruta y `request.user`. """

    class Meta:
        model = ObservacionComercial
        fields = ("contenido",)
        widgets = {
            "contenido": forms.Textarea(
                attrs={
                    "rows": 3,
                    "maxlength": str(MAX_LONGITUD_OBSERVACION),
                    "placeholder": "Registra un seguimiento comercial interno…",
                }
            ),
        }

    def clean_contenido(self):
        texto = (self.cleaned_data.get("contenido") or "").strip()
        if not texto:
            raise forms.ValidationError(
                "Escribe una observación comercial antes de guardar."
            )
        if len(texto) > MAX_LONGITUD_OBSERVACION:
            raise forms.ValidationError(
                f"La observación no puede superar {MAX_LONGITUD_OBSERVACION} caracteres."
            )
        return texto


class SolicitudCotizacionForm(forms.Form):
    """Comentarios opcionales del mayorista al solicitar cotización (VM-04)."""

    notas_cliente = forms.CharField(
        label="Comentarios o requerimientos especiales (opcional)",
        required=False,
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": "2000",
                "placeholder": "Ej. fechas estimadas de entrega, tallas especiales o acabados requeridos…",
            }
        ),
    )


class ItemCotizacionForm(forms.Form):
    """Línea de producto y cantidad solicitada para cotización mayorista (VM-04).

    No acepta precios ni descuentos desde el navegador: todos los cálculos se ejecutan exclusivamente en el servicio de backend. """

    variante = forms.ModelChoiceField(
        label="Producto / variante",
        queryset=VarianteProducto.objects.none(),
        empty_label="Selecciona una variante disponible…",
    )
    cantidad = forms.IntegerField(
        label="Cantidad",
        min_value=1,
        max_value=10000,
        widget=forms.NumberInput(attrs={"min": "1", "max": "10000"}),
    )

    def __init__(self, *args, variantes=None, **kwargs):
        super().__init__(*args, **kwargs)
        if variantes is not None:
            self.fields["variante"].queryset = variantes
        self.fields["variante"].label_from_instance = self._etiqueta_variante

    @staticmethod
    def _etiqueta_variante(variante):
        partes = [variante.producto.nombre]
        if variante.talla_id:
            partes.append(f"Talla {variante.talla}")
        if variante.material_id:
            partes.append(str(variante.material))
        if variante.sku:
            partes.append(f"SKU {variante.sku}")
        return " · ".join(partes)


ItemCotizacionFormSet = forms.formset_factory(
    ItemCotizacionForm,
    extra=1,
    min_num=1,
    validate_min=True,
    max_num=20,
)


class GestionCotizacionForm(forms.Form):
    """Gestión comercial de estado y respuesta sobre una `SolicitudCotizacion`."""

    estado = forms.ChoiceField(label="Estado de la cotización")
    respuesta_comercial = forms.CharField(
        label="Respuesta o seguimiento visible para el cliente",
        required=False,
        max_length=2000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": "2000",
                "placeholder": "Mensaje de seguimiento comercial para el mayorista…",
            }
        ),
    )

    def __init__(self, *args, estados_permitidos=None, **kwargs):
        super().__init__(*args, **kwargs)
        etiquetas = dict(SolicitudCotizacion.Estado.choices)
        if estados_permitidos is not None:
            self.fields["estado"].choices = [
                (clave, etiquetas[clave])
                for clave in estados_permitidos
                if clave in etiquetas
            ]
        else:
            self.fields["estado"].choices = SolicitudCotizacion.Estado.choices