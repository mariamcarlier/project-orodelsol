# 0004 · Integración controlada de la épica Gestión Mayorista

**Estado:** implementado en rama `mayoristas-epica` (decisiones comerciales pendientes señaladas explícitamente)
**Fecha:** 2026-12-02
**Épica:** Gestión Mayorista (`JODS-95`, `JODS-96`, `JODS-110`, `JODS-97`, `JODS-113`, `JODS-112`, `JODS-98`)

## Resumen arquitectónico

La integración de las siete historias oficiales se ejecutó extendiendo el panel
administrativo propio (`/panel-admin/`) y el módulo `mayoristas`, sin crear un
segundo panel, sin duplicar modelos ni introducir dependencias circulares:

- **Dirección de dependencias preservada:** `mayoristas → core` y
  `mayoristas → usuarios`. Ni `core` ni `usuarios` importan modelos, vistas ni
  servicios de `mayoristas`.
- **Evolución de DEC-04 (panel propio):** `core/dashboard.py` fue extendido de
  forma genérica con registro idempotente (`registrar_grupo_menu`,
  `registrar_recurso`) y soporte de recursos `tipo="vista"` (resueltos por
  `url_name`) además de `tipo="crud"`. `mayoristas/apps.py` registra el grupo
  «Gestión mayorista» y sus seis recursos sin acoplar `core`.
- **Política de acceso a `/panel-admin/` y DEC-15:** se mantiene vigente DEC-15
  (no existe rol `ASESOR` ni se modifica `Usuario.ROL_CHOICES`). El acceso a
  `/panel-admin/` exige usuario autenticado y activo con al menos un permiso de
  negocio visible (o superusuario), permitiendo operar al equipo comercial vía
  Grupos y Permisos nativos de Django sin requerir `is_staff`, y manteniendo
  intacta la política de `/admin/`. Cada vista valida su permiso específico.
- **Evolución de DEC-05 («Mi cuenta»):** `usuarios/secciones.py` admite
  `url_name` como cadena de texto opcional para conectar las tarjetas de
  `MAYORISTA` (`empresa`, `solicitud`, `cotizaciones`) a vistas reales de
  `mayoristas` manteniendo `usuarios` completamente desacoplada.
- **Anclaje comercial (`ClienteMayorista`):** creado atómicamente en
  `aprobar_solicitud()` y respaldado por migración de datos reversible (`0007`)
  que trata Casos A, B y C sin alterar roles ni exponer PII.

## Mapa oficial de trazabilidad

| Jira | Historia | Implementación principal |
|---|---|---|
| `JODS-95` | VM-01 · Registrar solicitud | `SolicitudMayorista`, `registrar_solicitud()`, `solicitar_acceso`, `mi_solicitud` |
| `JODS-96` | VM-02 · Verificar y aprobar acceso | `ClienteMayorista`, `aprobar_solicitud()`, `rechazar_solicitud()`, bandeja y ficha 360° |
| `JODS-110` | VM-16 · Configurar condiciones comerciales | `TramoPrecioReferencia` (global), `CondicionComercialMayorista` (individual), `resolver_precio_referencia()` sin acumulación |
| `JODS-97` | VM-03 · Consultar catálogo mayorista | `CatalogoMayoristaView`, `DetalleProductoMayoristaView`, `desglose_precio_referencia()` (DEC-03 / DEC-18) |
| `JODS-113` | VM-19 · Adjuntar documentación | `TipoDocumento`, `DocumentoSolicitud`, almacén privado (DEC-10), autorización estricta por permiso y titularidad |
| `JODS-112` | VM-18 · Registrar observaciones comerciales | `ObservacionComercial`, `registrar_observacion()`, bloque interno en Ficha 360° y cotizaciones (oculto a `MAYORISTA`) |
| `JODS-98` | VM-04 · Solicitar cotización personalizada | `SolicitudCotizacion`, `ItemSolicitudCotizacion`, recálculo en servidor sin afectar stock, «Mis Cotizaciones» y bandeja comercial |

## Decisiones comerciales que permanecen pendientes (no activadas)

1. **Precedencia de descuentos en VM-16 (`JODS-110`):** el valor por defecto de
   `MAYORISTAS_POLITICA_PRECEDENCIA` es `PENDIENTE_APROBACION`, conservando el
   comportamiento de tramos globales hasta que negocio apruebe oficialmente
   `MEJOR_BENEFICIO` o `INDIVIDUAL_PREVALECE`. Nunca se acumulan porcentajes.
2. **Porcentajes globales en `TramoPrecioReferencia` (DEC-18):** continúan en
   `NULL` hasta definición comercial.
3. **Máquina de estados definitiva y caducidad en VM-04 (`JODS-98`):** se
   implementó el flujo mínimo (`PENDIENTE`, `EN_REVISION`, `ATENDIDA`, `CERRADA`)
   sin vencimiento automático ni conversión a pedido.
4. **Canal externo de contacto (`CONTACTO_MAYORISTAS_URL`):** permanece vacío
   hasta confirmación del canal oficial.
