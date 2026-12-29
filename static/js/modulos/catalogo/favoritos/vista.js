/* Renderiza el apartado /favoritos/ leyendo localStorage ('orodelsol:favorites')
 * y los metadatos públicos del catálogo embebidos con json_script (sin innerHTML).
 */
(() => {
  const FAVORITES_KEY = "orodelsol:favorites";
  const grid = document.getElementById("favoritosGrid");
  const countEl = document.getElementById("favoritosConteo");
  const emptyEl = document.getElementById("favoritosVacio");
  const dataNode = document.getElementById("favoritos-catalogo-data");
  if (!grid || !dataNode) return;

  const fallbackImage = grid.dataset.fallbackImage || "";

  let catalogo = [];
  try {
    catalogo = JSON.parse(dataNode.textContent || "[]");
  } catch {
    catalogo = [];
  }
  const porId = new Map(catalogo.map((item) => [String(item.id), item]));

  function leerIdsGuardados() {
    try {
      const raw = JSON.parse(localStorage.getItem(FAVORITES_KEY) || "[]");
      return Array.isArray(raw) ? raw.map(String) : [];
    } catch {
      return [];
    }
  }

  function guardarIds(ids) {
    try {
      localStorage.setItem(FAVORITES_KEY, JSON.stringify(ids));
    } catch {
      // Sin almacenamiento disponible
    }
  }

  function crearTarjeta(producto) {
    const article = document.createElement("article");
    article.className = "product-card";
    article.dataset.productId = producto.id;

    // Imagen enlazada al detalle
    const media = document.createElement("div");
    media.className = "product-card__media";
    const mediaLink = document.createElement("a");
    mediaLink.className = "product-card__media-link";
    mediaLink.href = producto.url;
    mediaLink.setAttribute("aria-label", `Ver detalle de ${producto.nombre}`);
    const img = document.createElement("img");
    img.src = producto.imagen || fallbackImage;
    img.alt = producto.nombre;
    img.loading = "lazy";
    img.addEventListener("error", () => {
      if (fallbackImage && img.src !== fallbackImage) {
        img.src = fallbackImage;
      }
    });
    mediaLink.appendChild(img);
    media.appendChild(mediaLink);

    // Info de la pieza
    const info = document.createElement("div");
    info.className = "product-card__info";

    const label = document.createElement("span");
    label.className = "product-card__label";
    label.textContent = producto.coleccion;

    const title = document.createElement("h2");
    title.className = "product-card__name";
    const titleLink = document.createElement("a");
    titleLink.className = "product-card__link";
    titleLink.href = producto.url;
    titleLink.textContent = producto.nombre;
    title.appendChild(titleLink);

    const price = document.createElement("p");
    price.className = "product-card__price";
    const priceStrong = document.createElement("strong");
    priceStrong.textContent = producto.precio_cop;
    price.appendChild(priceStrong);

    const actions = document.createElement("div");
    actions.className = "favorite-card__actions";

    const verBtn = document.createElement("a");
    verBtn.className = "favorite-card__btn";
    verBtn.href = producto.url;
    verBtn.textContent = "Ver pieza";

    const quitarBtn = document.createElement("button");
    quitarBtn.type = "button";
    quitarBtn.className = "favorite-card__btn favorite-card__btn--ghost";
    quitarBtn.textContent = "Quitar";
    quitarBtn.setAttribute("aria-label", `Quitar ${producto.nombre} de favoritos`);
    quitarBtn.addEventListener("click", () => {
      const restantes = leerIdsGuardados().filter((itemId) => itemId !== producto.id);
      guardarIds(restantes);
      render();
    });

    actions.appendChild(verBtn);
    actions.appendChild(quitarBtn);

    info.appendChild(label);
    info.appendChild(title);
    info.appendChild(price);
    info.appendChild(actions);

    article.appendChild(media);
    article.appendChild(info);
    return article;
  }

  function render() {
    const idsGuardados = leerIdsGuardados();
    const validos = idsGuardados.filter((id) => porId.has(id));
    if (validos.length !== idsGuardados.length) {
      guardarIds(validos);
    }

    grid.innerHTML = "";
    validos.forEach((id) => {
      grid.appendChild(crearTarjeta(porId.get(id)));
    });

    if (countEl) {
      if (validos.length === 0) {
        countEl.textContent = "0 joyas guardadas";
      } else if (validos.length === 1) {
        countEl.textContent = "1 joya guardada";
      } else {
        countEl.textContent = `${validos.length} joyas guardadas`;
      }
    }

    if (emptyEl) {
      emptyEl.hidden = validos.length > 0;
    }
    grid.hidden = validos.length === 0;
  }

  render();
})();
