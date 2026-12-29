"""Pruebas del catálogo público: búsqueda (JODS-40) y filtro por categoría (JODS-41)."""

from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from .models import Categoria, Coleccion, Producto


class CatalogoBusquedaYFiltrosTests(TestCase):
    def setUp(self):
        self.url = reverse("core:catalogo")
        self.coleccion = Coleccion.objects.create(nombre="Alma Dorada", activa=True)
        self.cat_anillos = Categoria.objects.create(nombre="Anillos", activa=True)
        self.cat_pulseras = Categoria.objects.create(nombre="Pulseras", activa=True)
        self.cat_inactiva = Categoria.objects.create(nombre="Archivada", activa=False)

        self.anillo = Producto.objects.create(
            coleccion=self.coleccion,
            categoria=self.cat_anillos,
            codigo="AN-0101",
            nombre="Anillo Sol Radiante",
            precio=Decimal("1250000.00"),
            imagen_url="https://example.com/anillo-sol.jpg",
            activo=True,
        )
        self.pulsera = Producto.objects.create(
            coleccion=self.coleccion,
            categoria=self.cat_pulseras,
            codigo="PU-0202",
            nombre="Pulsera Brisa Marina",
            precio=Decimal("980000.00"),
            imagen_url="https://example.com/pulsera-brisa.jpg",
            activo=True,
        )
        self.oculto = Producto.objects.create(
            coleccion=self.coleccion,
            categoria=self.cat_inactiva,
            codigo="AR-0303",
            nombre="Aretes Ocultos",
            precio=Decimal("700000.00"),
            imagen_url="https://example.com/aretes.jpg",
            activo=True,
        )

    def test_buscar_por_nombre_y_codigo_sin_distinguir_mayusculas(self):
        r_nombre = self.client.get(self.url, {"q": "radiante"})
        self.assertEqual(r_nombre.status_code, 200)
        self.assertContains(r_nombre, self.anillo.nombre)
        self.assertNotContains(r_nombre, self.pulsera.nombre)

        r_codigo = self.client.get(self.url, {"q": "pu-0202"})
        self.assertEqual(r_codigo.status_code, 200)
        self.assertContains(r_codigo, self.pulsera.nombre)
        self.assertNotContains(r_codigo, self.anillo.nombre)

    def test_filtrar_por_categoria_activa(self):
        r = self.client.get(self.url, {"categoria": self.cat_anillos.pk})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.anillo.nombre)
        self.assertNotContains(r, self.pulsera.nombre)
        self.assertContains(r, "Anillos")
        # Categoría inactiva no aparece en los chips de filtro
        self.assertNotContains(r, f"?categoria={self.cat_inactiva.pk}")

    def test_categoria_inactiva_o_invalida_se_ignora_sin_error(self):
        for valor in (str(self.cat_inactiva.pk), "abc", "-5"):
            r = self.client.get(self.url, {"categoria": valor})
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, self.anillo.nombre)
            self.assertContains(r, self.pulsera.nombre)

    def test_combinar_busqueda_y_categoria(self):
        r_match = self.client.get(
            self.url,
            {"categoria": self.cat_anillos.pk, "q": "Sol"},
        )
        self.assertContains(r_match, self.anillo.nombre)
        self.assertNotContains(r_match, self.pulsera.nombre)

        r_empty = self.client.get(
            self.url,
            {"categoria": self.cat_pulseras.pk, "q": "Sol"},
        )
        self.assertContains(r_empty, "No encontramos productos con esos filtros")

    def test_paginacion_conserva_busqueda_y_categoria(self):
        for i in range(13):
            Producto.objects.create(
                coleccion=self.coleccion,
                categoria=self.cat_anillos,
                codigo=f"AN-9{i:03d}",
                nombre=f"Anillo Oro {i}",
                precio=Decimal("1000000.00"),
                imagen_url=f"https://example.com/anillo-{i}.jpg",
                activo=True,
            )

        r = self.client.get(
            self.url,
            {"categoria": self.cat_anillos.pk, "q": "Anillo Oro"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r,
            f"q=Anillo%20Oro&amp;categoria={self.cat_anillos.pk}&amp;page=2",
        )
        self.assertNotContains(r, "orden=destacados&amp;page=2")

        r_orden = self.client.get(
            self.url,
            {
                "categoria": self.cat_anillos.pk,
                "q": "Anillo Oro",
                "orden": "precio_asc",
            },
        )
        self.assertContains(
            r_orden,
            f"q=Anillo%20Oro&amp;categoria={self.cat_anillos.pk}&amp;orden=precio_asc&amp;page=2",
        )

    def test_filtrar_por_coleccion_y_ordenar_por_precio(self):
        otra_col = Coleccion.objects.create(nombre="Luna de Miel", activa=True)
        mas_caro = Producto.objects.create(
            coleccion=otra_col,
            categoria=self.cat_anillos,
            codigo="AN-0999",
            nombre="Anillo Supremo",
            precio=Decimal("2500000.00"),
            imagen_url="https://example.com/supremo.jpg",
            activo=True,
        )

        r_col = self.client.get(self.url, {"coleccion": otra_col.pk})
        self.assertEqual(r_col.status_code, 200)
        self.assertContains(r_col, mas_caro.nombre)
        self.assertNotContains(r_col, self.anillo.nombre)

        r_asc = self.client.get(self.url, {"orden": "precio_asc"})
        self.assertEqual(r_asc.status_code, 200)
        body_asc = r_asc.content.decode("utf-8")
        self.assertLess(body_asc.index(self.pulsera.nombre), body_asc.index(mas_caro.nombre))

        r_desc = self.client.get(self.url, {"orden": "precio_desc"})
        self.assertEqual(r_desc.status_code, 200)
        body_desc = r_desc.content.decode("utf-8")
        self.assertLess(body_desc.index(mas_caro.nombre), body_desc.index(self.pulsera.nombre))

        r_nombre = self.client.get(self.url, {"orden": "nombre"})
        self.assertEqual(r_nombre.status_code, 200)
        body_nom = r_nombre.content.decode("utf-8")
        self.assertLess(body_nom.index(self.anillo.nombre), body_nom.index(self.pulsera.nombre))
