"""Pruebas de ficha de producto (JODS-38), variantes (JODS-45) y stock (JODS-44)."""

import json
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from .models import (
    Categoria,
    Coleccion,
    Material,
    Producto,
    ProductoImagen,
    Talla,
    VarianteProducto,
)


@override_settings(STOCK_MINIMO=5)
class CatalogoDetalleTests(TestCase):
    def setUp(self):
        self.coleccion = Coleccion.objects.create(nombre="Luna de Miel", activa=True)
        self.categoria = Categoria.objects.create(nombre="Anillos", activa=True)
        self.talla_6 = Talla.objects.create(talla_us=Decimal("6.0"))
        self.talla_7 = Talla.objects.create(talla_us=Decimal("7.0"))
        self.oro_amarillo = Material.objects.create(nombre="Oro amarillo 18K")
        self.oro_blanco = Material.objects.create(nombre="Oro blanco 18K")

        self.producto = Producto.objects.create(
            coleccion=self.coleccion,
            categoria=self.categoria,
            codigo="AN-0500",
            nombre="Anillo Aurora",
            detalle="Diseño clásico en oro macizo.",
            descripcion="Hecho a mano por maestros joyeros.",
            precio=Decimal("1000000.00"),
            imagen_url="https://example.com/aurora.jpg",
            activo=True,
        )
        self.producto.tallas.add(self.talla_6, self.talla_7)
        self.producto.materiales.add(self.oro_amarillo, self.oro_blanco)

        self.var_disponible = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla_6,
            material=self.oro_amarillo,
            sku="AUR-6-OA",
            peso_gramos=Decimal("3.50"),
            precio_adicional=Decimal("150000.00"),
            stock=12,
            activa=True,
        )
        self.var_pocas = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla_7,
            material=self.oro_amarillo,
            sku="AUR-7-OA",
            precio_adicional=Decimal("0.00"),
            stock=3,
            activa=True,
        )
        self.var_agotada = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla_6,
            material=self.oro_blanco,
            sku="AUR-6-OB",
            precio_adicional=Decimal("200000.00"),
            stock=0,
            activa=True,
        )
        self.var_inactiva = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla_7,
            material=self.oro_blanco,
            sku="AUR-7-OB",
            stock=10,
            activa=False,
        )
        self.url = reverse("core:catalogo_detalle", args=[self.producto.pk])

    def test_detalle_publico_renderiza_info_galeria_y_variantes(self):
        ProductoImagen.objects.create(
            producto=self.producto,
            url="https://example.com/aurora-1.jpg",
            es_principal=True,
            orden=0,
        )
        ProductoImagen.objects.create(
            producto=self.producto,
            url="https://example.com/aurora-2.jpg",
            es_principal=False,
            orden=1,
        )

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "core/catalogo/detalle.html")
        self.assertContains(r, "Anillo Aurora")
        self.assertContains(r, "Ref. AN-0500")
        self.assertContains(r, "Hecho a mano por maestros joyeros.")
        self.assertContains(r, "$ 1.150.000 COP")
        self.assertContains(r, "aurora-1.jpg")
        self.assertContains(r, "aurora-2.jpg")
        self.assertContains(r, "Disponible (12 unidades)")
        # Variante inactiva nunca se expone
        self.assertNotContains(r, self.var_inactiva.sku)

        datos = json.loads(json.dumps(r.context["variantes_json"]))
        skus = [item["sku"] for item in datos]
        self.assertEqual(set(skus), {"AUR-6-OA", "AUR-7-OA", "AUR-6-OB"})
        estados = {item["sku"]: item["estado_codigo"] for item in datos}
        self.assertEqual(estados["AUR-6-OA"], "disponible")
        self.assertEqual(estados["AUR-7-OA"], "pocas_unidades")
        self.assertEqual(estados["AUR-6-OB"], "agotado")

    def test_producto_no_publico_o_inexistente_devuelve_404(self):
        borrador = Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Borrador Secreto",
            precio=Decimal("0.00"),
            es_borrador=True,
            activo=True,
        )
        inactivo = Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Inactivo",
            precio=Decimal("500000.00"),
            imagen_url="https://example.com/i.jpg",
            activo=False,
        )
        col_inactiva = Coleccion.objects.create(nombre="Vieja", activa=False)
        de_col_inactiva = Producto.objects.create(
            coleccion=col_inactiva,
            nombre="Colección Off",
            precio=Decimal("500000.00"),
            imagen_url="https://example.com/v.jpg",
            activo=True,
        )

        for prod in (borrador, inactivo, de_col_inactiva):
            r = self.client.get(reverse("core:catalogo_detalle", args=[prod.pk]))
            self.assertEqual(r.status_code, 404)

        self.assertEqual(
            self.client.get(reverse("core:catalogo_detalle", args=[999999])).status_code,
            404,
        )
        self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_si_todas_las_variantes_estan_agotadas_deshabilita_boton_carrito(self):
        self.var_disponible.stock = 0
        self.var_disponible.save(update_fields=["stock"])
        self.var_pocas.stock = 0
        self.var_pocas.save(update_fields=["stock"])

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Agotado temporalmente")
        self.assertContains(r, 'id="detalleAddCart"')
        self.assertContains(r, "disabled")

    def test_inicio_y_catalogo_enlazan_a_ficha_de_detalle(self):
        for vista in (reverse("core:inicio"), reverse("core:catalogo")):
            r = self.client.get(vista)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, self.url)

    def test_selectores_de_material_talla_y_acordeones_pandora(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, f'data-material-id="{self.oro_amarillo.pk}"')
        self.assertContains(r, f'data-material-id="{self.oro_blanco.pk}"')
        self.assertContains(r, f'data-talla-id="{self.talla_6.pk}"')
        self.assertContains(r, f'data-talla-id="{self.talla_7.pk}"')
        self.assertContains(r, "Descripción y detalles")
        self.assertContains(r, "Especificaciones de la pieza")
        self.assertContains(r, "Certificado Oro 18K y cuidados")

    def test_pagina_favoritos_propia_y_enlace_en_header(self):
        borrador = Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Borrador Favoritos",
            precio=Decimal("0.00"),
            es_borrador=True,
            activo=True,
        )
        url_fav = reverse("core:favoritos")
        r = self.client.get(url_fav)
        self.assertEqual(r.status_code, 200)
        self.assertTemplateUsed(r, "core/catalogo/favoritos.html")
        self.assertContains(r, self.producto.nombre)
        self.assertNotContains(r, borrador.nombre)
        self.assertEqual(self.client.post(url_fav).status_code, 405)

        r_inicio = self.client.get(reverse("core:inicio"))
        self.assertContains(r_inicio, f'id="favoritesToggle" href="{url_fav}"')

    def test_inicio_solo_muestra_destacados_cuando_existen(self):
        destacado = Producto.objects.create(
            coleccion=self.coleccion,
            categoria=self.categoria,
            codigo="AN-0777",
            nombre="Anillo Corona Real",
            precio=Decimal("2200000.00"),
            imagen_url="https://example.com/corona.jpg",
            destacado=True,
            activo=True,
        )
        r = self.client.get(reverse("core:inicio"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["solo_destacados"])
        self.assertContains(r, destacado.nombre)
        self.assertNotContains(r, self.producto.nombre)
        self.assertContains(r, f"?categoria={self.categoria.pk}")
