/* Interacciones de la ficha pública de producto estilo Pandora:
 * - Cambio de imagen principal al pulsar una miniatura.
 * - Selección combinada de Material + Talla (JODS-45) actualizando
 *   precio, SKU, peso, disponibilidad (JODS-44) y botón de carrito.
 */
(() => {
  const mainImg = document.getElementById("detalleImagenPrincipal");
  const thumbs = Array.from(document.querySelectorAll("[data-gallery-thumb]"));

  thumbs.forEach((thumb) => {
    thumb.addEventListener("click", () => {
      if (!mainImg) return;
      const src = thumb.dataset.imageSrc;
      const alt = thumb.dataset.imageAlt || "";
      if (src) mainImg.src = src;
      mainImg.alt = alt;
      thumbs.forEach((item) => {
        const active = item === thumb;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-pressed", active ? "true" : "false");
      });
    });
  });

  const dataNode = document.getElementById("variantes-data");
  if (!dataNode) return;

  let variantes = [];
  try {
    variantes = JSON.parse(dataNode.textContent || "[]");
  } catch {
    return;
  }
  if (!Array.isArray(variantes) || variantes.length === 0) return;

  const botonesMaterial = Array.from(document.querySelectorAll("[data-material-id]"));
  const botonesTalla = Array.from(document.querySelectorAll("[data-talla-id]"));
  const precioEl = document.getElementById("detallePrecio");
  const stockEl = document.getElementById("detalleStock");
  const skuEl = document.getElementById("detalleSku");
  const pesoEl = document.getElementById("detallePeso");
  const pesoRowEl = document.getElementById("detallePesoRow");
  const resumenEl = document.getElementById("detalleVarianteResumen");
  const ctaEl = document.getElementById("detalleAddCart");
  const baseName = ctaEl ? ctaEl.dataset.productBaseName || "" : "";

  const inicial = variantes.find((v) => v.disponible) || variantes[0];
  let materialActivo = String(inicial.material_id);
  let tallaActiva = String(inicial.talla_id);

  function buscarVariante(matId, tallaId) {
    return (
      variantes.find(
        (v) => String(v.material_id) === matId && String(v.talla_id) === tallaId
      ) || null
    );
  }

  function actualizarEstadosVisuales() {
    botonesMaterial.forEach((btn) => {
      const selected = btn.dataset.materialId === materialActivo;
      btn.classList.toggle("is-selected", selected);
      btn.setAttribute("aria-pressed", selected ? "true" : "false");
    });

    botonesTalla.forEach((btn) => {
      const tallaId = btn.dataset.tallaId;
      const variante = buscarVariante(materialActivo, tallaId);
      const selected = tallaId === tallaActiva;
      btn.classList.toggle("is-selected", selected);
      btn.classList.toggle("is-unavailable", !variante);
      btn.classList.toggle("is-soldout", Boolean(variante && !variante.disponible));
      btn.setAttribute("aria-pressed", selected ? "true" : "false");
    });
  }

  function aplicarVariante(variante) {
    if (!variante) return;
    materialActivo = String(variante.material_id);
    tallaActiva = String(variante.talla_id);
    actualizarEstadosVisuales();

    if (precioEl) precioEl.textContent = variante.precio_final_cop;
    if (skuEl) skuEl.textContent = variante.sku;

    if (pesoRowEl && pesoEl) {
      if (variante.peso_gramos) {
        pesoEl.textContent = `${variante.peso_gramos} g`;
        pesoRowEl.hidden = false;
      } else {
        pesoEl.textContent = "";
        pesoRowEl.hidden = true;
      }
    }

    if (resumenEl) {
      resumenEl.innerHTML = "";
      const etiqueta = document.createTextNode("Selección actual: ");
      const fuerte = document.createElement("strong");
      fuerte.textContent = `${variante.talla_label} · ${variante.material_nombre}`;
      resumenEl.appendChild(etiqueta);
      resumenEl.appendChild(fuerte);
    }

    if (stockEl) {
      stockEl.textContent = variante.estado_texto;
      stockEl.classList.remove(
        "product-detail__stock--disponible",
        "product-detail__stock--pocas_unidades",
        "product-detail__stock--agotado"
      );
      stockEl.classList.add(`product-detail__stock--${variante.estado_codigo}`);
    }

    if (ctaEl) {
      ctaEl.dataset.variantId = String(variante.id);
      ctaEl.dataset.productPrice = String(variante.precio_final);
      ctaEl.dataset.productName = `${baseName} (${variante.talla_label} · ${variante.material_nombre})`;
      ctaEl.disabled = !variante.disponible;
      ctaEl.textContent = variante.disponible ? "Añadir al carrito" : "Agotado";
    }
  }

  botonesMaterial.forEach((btn) => {
    btn.addEventListener("click", () => {
      const matId = btn.dataset.materialId;
      const exacta = buscarVariante(matId, tallaActiva);
      const respaldo =
        exacta ||
        variantes.find((v) => String(v.material_id) === matId && v.disponible) ||
        variantes.find((v) => String(v.material_id) === matId);
      aplicarVariante(respaldo);
    });
  });

  botonesTalla.forEach((btn) => {
    btn.addEventListener("click", () => {
      const tallaId = btn.dataset.tallaId;
      const exacta = buscarVariante(materialActivo, tallaId);
      const respaldo =
        exacta ||
        variantes.find((v) => String(v.talla_id) === tallaId && v.disponible) ||
        variantes.find((v) => String(v.talla_id) === tallaId);
      aplicarVariante(respaldo);
    });
  });

  actualizarEstadosVisuales();
})();
