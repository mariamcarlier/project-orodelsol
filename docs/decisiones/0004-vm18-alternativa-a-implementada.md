# 0004 · VM-18: alternativa A implementada (cálculo en pantalla)

**Estado:** implementada · alternativa A
**Fecha:** 2026-11-19
**Historia:** VM-18
**Sustituye en parte a:** [0003](0003-vm18-cotizacion-pendiente.md), que
queda como registro de las alternativas B y C, todavía sin aprobar.

---

## Qué se implementó

La **alternativa A** de la decisión 0003: una ficha de producto para
mayoristas donde se calcula el precio de referencia según la cantidad.

- **Ruta:** `/mayoristas/catalogo/<pk>/`
- **Vista:** `DetalleProductoMayoristaView` (`mayoristas/views.py`)
- **Formulario:** `CalculoPrecioMayoristaForm` (`mayoristas/forms.py`)
- **Servicio:** `desglose_precio_referencia()` (`mayoristas/servicios.py`)
- **Plantilla:** `templates/mayoristas/producto.html`

**No hay persistencia.** No se crean modelos, migraciones, cotizaciones,
pedidos ni carritos. La consulta es GET, idempotente y no escribe en base de
datos: una prueba lo verifica capturando el SQL ejecutado.

---

## Qué NO se implementó y sigue pendiente de tu aprobación

| Tema | Estado |
|---|---|
| **B · Cotización guardada** | No implementada. Requiere decidir qué es el documento, quién lo crea y si caduca. |
| **C · Pedido formal** | No implementado. Requiere numeración, ciclo de vida, pagos y la integración con grabado de `docs/estrategia-negocio.md` §4. |
| **Política de volumen acumulado** | No implementada. Hoy el tramo se aplica por línea; si el negocio quiere que se aplique sobre el total de unidades cotizadas, es un cambio de alcance, no un ajuste. |
| **Vigencia de precios** | Sin definir. No hay caducidad de tramos ni de cifras. |
| **Canal de contacto con el asesor** | **Pendiente de configurar.** Ver más abajo. |
| **Porcentajes de los tramos** | Sin definir. Siguen en NULL (DEC-18). No se inventó ninguno. |

---

## Sobre el canal de contacto

`settings.CONTACTO_MAYORISTAS_URL` está **vacío** a propósito. Se buscó un
canal oficial en el proyecto y no hay ninguno utilizable: el pie del sitio
(`templates/partials/footer.html`) declara los enlaces de Instagram,
Facebook, TikTok y WhatsApp con `data-social-url=""` y el texto «enlace
oficial por configurar». No había nada que reutilizar y no se inventó un
número.

Mientras esté vacío, la pantalla muestra un aviso neutro («el canal de
contacto comercial está pendiente de configurar») en lugar de un botón que
no lleva a ninguna parte. Cuando se confirme el canal:

```bash
CONTACTO_MAYORISTAS_URL="https://wa.me/57XXXXXXXXXX"   # o mailto: / tel:
```

El botón es un enlace externo (`<a href>`), **no** un formulario: no crea
pedidos ni registros comerciales. Una prueba comprueba que no cuelga de un
`<form>`.

---

## Sobre la aplicación del tramo por línea

**Esto es una recomendación funcional vigente, no una decisión aprobada por
la propietaria.**

El cálculo aplica el tramo a la cantidad de la línea que se está
consultando (un producto + una variante + una cantidad). Si se cotizaran
varias líneas, cada una iría por su cuenta.

Se eligió así porque es la política que ya aplicaba VM-16 en
`precio_con_tramo(precio_base, cantidad)`, que recibe una cantidad y no un
conjunto de líneas. Ampliarla a volumen acumulado exigiría cambiar la firma
del servicio y definir antes qué cuenta como acumulación (misma variante,
mismo producto, todo el pedido) y si el descuento se aplica hacia atrás a
las líneas ya calculadas.

Queda anotado como pendiente de confirmación.

---

## Hallazgo de la auditoría: DEC-08 y cómo se prueba «aprobado»

`DEC-08` exige que solo un MAYORISTA aprobado acceda a las funciones B2B.
El proyecto no guarda una marca de «aprobado» en el usuario: lo que hace
`aprobar_solicitud()` es cambiar el rol de `CLIENTE` a `MAYORISTA`. El rol
**es** la prueba de la aprobación, y no existe otra vía para llegar a él.

Por eso `selectors.tiene_acceso_b2b()` comprueba el rol, y no vuelve a
consultar la solicitud. Hacerlo sería redundante y, peor, crearía una
segunda fuente de verdad que podría contradecir al rol.

El corolario práctica: **no existe un «mayorista pendiente» con rol
MAYORISTA**, salvo que administración cambie el rol a mano desde el panel.
En ese caso la persona entra, porque el sistema no distingue esa situación
de una aprobación legítima. Cerrar ese hueco requeriría una marca explícita
en el usuario, que es un cambio de modelo y queda fuera de esta historia.

---

## Compatibilidad futura con B y C (descripción, sin código)

Si se aprueba la **alternativa B** (cotización guardada), lo que ya existe
sirve tal cual:

- `desglose_precio_referencia(variante, cantidad)` se reutilizaría para
  calcular cada línea; un `LineaCotizacion` solo tendría que guardar
  variante, cantidad y el resultado.
- El punto delicado es **el snapshot**: `docs/estrategia-negocio.md` §4 pide
  que un pedido copie el precio y el código para que un cambio posterior no
  reescriba un pedido anterior. Una cotización guardada que solo apunte a la
  variante heredaría ese problema. Habría que decidir si copia el precio.
- El permiso ya está resuelto: `tiene_acceso_b2b()` decide quién puede
  consultar.

Si se aprueba la **alternativa C** (pedido), además de lo anterior:

- Los tramos tendrían que congelarse por pedido, porque cambiar un
  porcentaje en el panel no debe alterar pedidos ya cerrados.
- El registro por asesor autorizado es hoy una regla escrita y no tiene
  reflejo en el modelo: no hay entidad «asesor» ni vínculo con la
  solicitud. Es el hueco más grande entre lo que dice la regla y lo que
  hace el código.
- La integración con inventario no existe: el catálogo solo **lee** el
  stock. Reservar unidades al crear un pedido es trabajo nuevo, con
  concurrencia propia.

Nada de esto se implementó.

---

## Riesgos

| Riesgo | Impacto | Estado |
|---|---|---|
| El rol MAYORISTA es la única prueba de aprobación | una edición manual del rol da acceso | documentado arriba; cerrar requiere cambio de modelo |
| `CONTACTO_MAYORISTAS_URL` vacío | no hay botón, sí aviso | es el comportamiento correcto, no un fallo |
| Un cambio de tramo altera lo que muestra una ficha ya compartida | el enlace calcula con los tramos vigentes | aceptable: es una consulta, no un documento |
| Tramo por línea sin confirmar | puede no ser la política que quiere el negocio | anotado como recomendación, no como decisión |
