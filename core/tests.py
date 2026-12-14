from datetime import date
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.urls import reverse

from configuracion.models import Idioma, Impuesto, Moneda, ParametroGeneral

from .dashboard import RECURSOS, construir_menu, construir_migas, url_recurso
from .models import (
    Categoria,
    Coleccion,
    Material,
    Piedra,
    Producto,
    ProductoImagen,
    Talla,
    VarianteProducto,
)


class InicioCatalogoTests(TestCase):
    def test_inicio_muestra_productos_desde_la_base_de_datos(self):
        coleccion = Coleccion.objects.create(
            nombre="Colección de prueba",
            temporada="2026",
        )
        Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo de prueba",
            precio="1250000.00",
            activo=True,
        )

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Anillo de prueba")
        self.assertContains(response, "Colección de prueba")

    def test_inicio_no_muestra_enlaces_rotos_ni_tiene_landmarks_anidados(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count("<main"), 1)
        self.assertContains(response, reverse("core:catalogo"))
        self.assertNotContains(response, 'href="#"')

    def test_pie_de_pagina_tiene_secciones_accesibles_desplegables(self):
        response = self.client.get("/")

        self.assertContains(response, '<details class="footer__col">', count=3)
        self.assertContains(response, 'role="heading" aria-level="2">Colecciones</summary>')
        self.assertContains(response, 'role="heading" aria-level="2">Información</summary>')
        self.assertContains(response, 'role="heading" aria-level="2">Empresa</summary>')

    def test_banner_principal_no_usa_fotografia_con_marca_de_agua(self):
        response = self.client.get("/")

        self.assertContains(response, '<div class="hero__bg" aria-hidden="true"></div>')
        self.assertNotContains(response, "bodafoto.webp")
        self.assertContains(response, "editorial__image--art")
        self.assertContains(response, 'alt="Anillos de oro con piedras de colores"')

    def test_mayoristas_muestra_foto_de_anillos_sin_marca_de_agua(self):
        response = self.client.get("/")

        self.assertContains(response, "img/coleccion-almadorada.webp")
        self.assertContains(response, "Anillos de oro con piedras de colores")
        self.assertNotContains(response, "b2b__ornament-ring")

    def test_inicio_explica_cuando_el_catalogo_esta_vacio(self):
        response = self.client.get("/")

        self.assertContains(response, "Pronto encontrarás aquí nuevas colecciones.")
        self.assertContains(
            response,
            "Estamos preparando el catálogo. Vuelve pronto para descubrir nuestros diseños.",
        )

    def test_inicio_muestra_busqueda_favoritos_carrito_y_redes(self):
        coleccion = Coleccion.objects.create(nombre="Alma dorada")
        Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo de prueba",
            precio="1250000.00",
            activo=True,
        )

        response = self.client.get("/")

        self.assertContains(response, 'id="searchToggle"')
        self.assertContains(response, 'id="searchDialog"')
        self.assertContains(response, 'id="siteSearch"')
        self.assertContains(response, "data-home-url=\"/\"")
        self.assertNotContains(response, 'class="search-dialog__submit"')
        self.assertContains(response, 'data-search-query="anillos"')
        self.assertContains(response, 'data-search-suggestion="Anillo de prueba"')
        self.assertContains(response, 'id="favoritesToggle"')
        self.assertContains(response, 'id="cartToggle"')
        self.assertContains(response, 'id="cartDialog"')
        self.assertContains(response, 'data-action="favorite"')
        self.assertContains(response, 'data-action="add-to-cart"')
        self.assertContains(response, 'data-social-name="Instagram"')
        self.assertContains(response, 'data-social-name="WhatsApp"')

    def test_navegacion_mantiene_categorias_de_la_tienda(self):
        response = self.client.get("/")

        for category in ("Inicio", "XV años", "Bodas", "Solitario", "Hombre", "Mayoristas"):
            with self.subTest(category=category):
                self.assertContains(response, category)
        self.assertContains(response, 'data-category-query="quince"')
        self.assertContains(response, 'data-category-query="boda"')
        self.assertContains(response, 'data-category-query="solitario"')
        self.assertContains(response, 'data-category-query="hombre"')

    def test_inicio_y_catalogo_muestran_solo_coleccion_y_precio_formateado(self):
        coleccion = Coleccion.objects.create(nombre="Alma Dorada")
        Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo Minimal",
            detalle="Este tiene varias variaciones",
            precio="1250000.00",
        )

        inicio = self.client.get(reverse("core:inicio"))
        catalogo = self.client.get(reverse("core:catalogo"))

        self.assertEqual(inicio.status_code, 200)
        self.assertEqual(catalogo.status_code, 200)
        self.assertContains(
            inicio,
            f'{reverse("core:catalogo")}?q=Alma%20Dorada',
        )
        self.assertContains(inicio, 'id="productsFilterBar"')
        for respuesta in (inicio, catalogo):
            self.assertContains(
                respuesta,
                '<span class="product-card__label">Alma Dorada</span>',
                html=False,
            )
            self.assertNotContains(respuesta, "Este tiene varias variaciones")
            self.assertContains(respuesta, "$ 1.250.000 COP")


class CatalogoPublicoTests(TestCase):
    def setUp(self):
        self.coleccion = Coleccion.objects.create(nombre="Luz Dorada")

    def test_catalogo_muestra_productos_publicados_y_oculta_borradores_e_inactivos(self):
        Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Anillo Ámbar",
            precio="1250000.00",
        )
        Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Diseño en borrador",
            precio="500000.00",
            es_borrador=True,
        )
        Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Diseño inactivo",
            precio="500000.00",
            activo=False,
        )

        response = self.client.get(reverse("core:catalogo"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "core/catalogo/listar.html")
        self.assertContains(response, "Anillo Ámbar")
        self.assertNotContains(response, "Diseño en borrador")
        self.assertNotContains(response, "Diseño inactivo")
        self.assertEqual(response.context["total_productos"], 1)

    def test_producto_activo_de_coleccion_inactiva_no_se_publica(self):
        coleccion_inactiva = Coleccion.objects.create(
            nombre="Colección fuera de temporada",
            activa=False,
        )
        Producto.objects.create(
            coleccion=coleccion_inactiva,
            nombre="Anillo de colección inactiva",
            precio="850000.00",
            activo=True,
        )

        catalogo = self.client.get(reverse("core:catalogo"))
        inicio = self.client.get(reverse("core:inicio"))

        self.assertNotContains(catalogo, "Anillo de colección inactiva")
        self.assertEqual(catalogo.context["total_productos"], 0)
        self.assertNotContains(inicio, "Anillo de colección inactiva")

    def test_catalogo_busca_por_producto_o_coleccion(self):
        Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Anillo Ámbar",
            precio="1250000.00",
        )
        Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Aro clásico",
            precio="750000.00",
        )

        respuesta_por_nombre = self.client.get(
            reverse("core:catalogo"),
            {"q": "Ámbar"},
        )
        respuesta_por_coleccion = self.client.get(
            reverse("core:catalogo"),
            {"q": "Luz Dorada"},
        )

        self.assertContains(respuesta_por_nombre, "Anillo Ámbar")
        self.assertNotContains(respuesta_por_nombre, "Aro clásico")
        self.assertEqual(respuesta_por_coleccion.context["total_productos"], 2)

    def test_catalogo_busca_por_categoria(self):
        from .models import Categoria

        anillos = Categoria.objects.create(nombre="Anillos")
        aretes = Categoria.objects.create(nombre="Aretes")
        Producto.objects.create(
            coleccion=self.coleccion,
            categoria=anillos,
            nombre="Diseño uno",
            precio="1250000.00",
        )
        Producto.objects.create(
            coleccion=self.coleccion,
            categoria=aretes,
            nombre="Diseño dos",
            precio="750000.00",
        )

        respuesta = self.client.get(reverse("core:catalogo"), {"q": "Anillos"})

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Diseño uno")
        self.assertNotContains(respuesta, "Diseño dos")
        self.assertEqual(respuesta.context["total_productos"], 1)

    def test_catalogo_pagina_resultados(self):
        for numero in range(13):
            Producto.objects.create(
                coleccion=self.coleccion,
                nombre=f"Anillo {numero}",
                precio="500000.00",
            )

        response = self.client.get(reverse("core:catalogo"))

        self.assertEqual(response.context["productos"].paginator.num_pages, 2)
        self.assertEqual(len(response.context["productos"]), 12)

    def test_catalogo_muestra_imagen_de_galeria_y_selector_de_piedras(self):
        piedra = Piedra.objects.create(
            ref="A",
            nombre="Cristal",
            imagen="img/piedras/A-Cristal.webp",
        )
        producto = Producto.objects.create(
            coleccion=self.coleccion,
            nombre="Anillo Galería",
            precio="1450000.00",
            galeria_gestionada=True,
            personalizable=True,
        )
        ProductoImagen.objects.create(
            producto=producto,
            url="https://example.com/anillo-principal.webp",
            es_principal=True,
            orden=0,
        )
        producto.piedras.add(piedra)

        response = self.client.get(reverse("core:catalogo"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://example.com/anillo-principal.webp")
        self.assertContains(response, 'data-stone-ref="A"')
        self.assertContains(
            response,
            reverse("core:producto_piedra_disponible", args=[producto.pk, "REF"]),
        )

    def test_guarda_piedra_rechaza_producto_de_coleccion_inactiva(self):
        coleccion_inactiva = Coleccion.objects.create(
            nombre="Pausada",
            activa=False,
        )
        piedra = Piedra.objects.create(
            ref="A",
            nombre="Cristal",
            imagen="img/piedras/A-Cristal.webp",
        )
        producto = Producto.objects.create(
            coleccion=coleccion_inactiva,
            nombre="Anillo Pausado",
            precio="900000.00",
            activo=True,
            personalizable=True,
        )
        producto.piedras.add(piedra)

        response = self.client.get(
            reverse("core:producto_piedra_disponible", args=[producto.pk, "A"])
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["disponible"])


class PanelAdministracionTests(TestCase):
    def setUp(self):
        usuario = get_user_model().objects.create_superuser(
            username="administrador",
            password="clave-de-prueba",
            first_name="Admin",
            last_name="Prueba",
            tipo_documento="CC",
            documento="123456789",
            fecha_nacimiento=date(1990, 1, 1),
            telefono="3001234567",
        )
        self.client.force_login(usuario)

    def test_listado_productos_filtra_por_nombre_coleccion_y_estado(self):
        coleccion = Coleccion.objects.create(nombre="Colección filtrada")
        otra_coleccion = Coleccion.objects.create(nombre="Otra colección")
        activo = Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo Activo",
            precio="480000.00",
            imagen_url="https://example.com/anillo.jpg",
            personalizable=True,
        )
        borrador = Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo Borrador",
            precio="320000.00",
            activo=True,
            es_borrador=True,
        )
        Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo Inactivo",
            precio="210000.00",
            activo=False,
        )
        Producto.objects.create(
            coleccion=otra_coleccion,
            nombre="Anillo de otra colección",
            precio="100000.00",
        )
        url = reverse("core:admin_section", kwargs={"seccion": "productos"})

        respuesta = self.client.get(
            url,
            {
                "q": "Anillo",
                "coleccion": coleccion.pk,
                "estado": "borrador",
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        recurso = respuesta.context["recurso"]
        self.assertEqual(recurso["pagina"].paginator.count, 1)
        self.assertEqual(recurso["coleccion_seleccionada"], coleccion.pk)
        self.assertEqual(recurso["estado_seleccionado"], "borrador")
        self.assertEqual(recurso["filas"][0]["objeto"], borrador)
        self.assertContains(respuesta, "Anillo Borrador")
        self.assertNotContains(respuesta, "Anillo Activo")

        respuesta_activo = self.client.get(
            url,
            {"q": "Anillo", "coleccion": coleccion.pk, "estado": "activo"},
        )

        self.assertContains(respuesta_activo, "Anillo Activo")
        self.assertContains(respuesta_activo, "$ 480.000")
        self.assertContains(respuesta_activo, "pl-badge--activo")
        self.assertEqual(respuesta_activo.context["recurso"]["filas"][0]["imagen_url"],
                         "https://example.com/anillo.jpg")

    def test_paginacion_de_productos_conserva_filtros(self):
        coleccion = Coleccion.objects.create(nombre="Colección paginada")
        Producto.objects.bulk_create(
            [
                Producto(
                    coleccion=coleccion,
                    codigo=f"PG-{numero:03d}",
                    nombre=f"Anillo {numero:02d}",
                    precio="100000.00",
                )
                for numero in range(26)
            ]
        )
        url = reverse("core:admin_section", kwargs={"seccion": "productos"})

        respuesta = self.client.get(
            url,
            {
                "q": "Anillo",
                "coleccion": coleccion.pk,
                "estado": "activo",
                "page": 2,
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context["recurso"]["inicio_pagina"], 26)
        self.assertEqual(respuesta.context["recurso"]["fin_pagina"], 26)
        self.assertContains(respuesta, "Mostrando 26–26 de 26")
        self.assertContains(
            respuesta,
            f"?q=Anillo&amp;coleccion={coleccion.pk}&amp;estado=activo&amp;page=1#registros",
        )

    def test_desactivar_producto_desde_seleccion_masiva(self):
        coleccion = Coleccion.objects.create(nombre="Colección masiva")
        producto = Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo para desactivar",
            precio="250000.00",
            activo=True,
        )
        url = reverse("core:admin_section", kwargs={"seccion": "productos"})

        listado = self.client.get(url)
        self.assertContains(listado, 'id="bulk-productos"')
        self.assertContains(listado, 'id="pl-select-all"')
        self.assertContains(listado, "data-selection-count")
        self.assertContains(listado, f'value="{producto.pk}"')
        self.assertContains(listado, 'form="bulk-productos"')

        response = self.client.post(
            url,
            {
                "recurso": "productos",
                "accion": "bulk",
                "estado": "0",
                "registros": [str(producto.pk)],
            },
        )

        self.assertRedirects(response, f"{url}#registros")
        producto.refresh_from_db()
        self.assertFalse(producto.activo)

    def test_desactivar_coleccion_desde_seleccion_masiva(self):
        coleccion = Coleccion.objects.create(nombre="Colección inactiva")
        url = reverse("core:admin_section", kwargs={"seccion": "colecciones"})

        response = self.client.post(
            url,
            {
                "recurso": "colecciones",
                "accion": "bulk",
                "estado": "0",
                "registros": [str(coleccion.pk)],
            },
        )

        self.assertRedirects(response, f"{url}#registros")
        coleccion.refresh_from_db()
        self.assertFalse(coleccion.activa)

    def test_accion_masiva_exige_elegir_activar_o_desactivar(self):
        coleccion = Coleccion.objects.create(nombre="Colección sin acción")
        url = reverse("core:admin_section", kwargs={"seccion": "colecciones"})

        listado = self.client.get(url)
        self.assertContains(listado, 'name="estado" required')
        self.assertContains(listado, "Selecciona una acción")

        response = self.client.post(
            url,
            {
                "recurso": "colecciones",
                "accion": "bulk",
                "estado": "",
                "registros": [str(coleccion.pk)],
            },
            follow=True,
        )

        self.assertContains(response, "Selecciona si deseas activar o desactivar.")
        coleccion.refresh_from_db()
        self.assertTrue(coleccion.activa)

    def test_cada_recurso_usa_la_plantilla_compartida(self):
        for recurso in RECURSOS:
            with self.subTest(recurso=recurso["key"]):
                destino = url_recurso(recurso)
                response = self.client.get(destino)

                self.assertEqual(response.status_code, 200)
                if recurso.get("tipo", "crud") == "crud":
                    self.assertTemplateUsed(response, "admin_custom/section.html")
                    self.assertContains(response, recurso["title"])
                else:
                    self.assertTemplateUsed(response, "admin_custom/base_dashboard.html")
                # El menú de la cuenta aparece una sola vez y lleva a la tienda.
                self.assertContains(response, "Ver tienda", count=1)
                self.assertContains(response, f'href="{reverse("core:inicio")}"')

    def test_panel_enlaza_al_catalogo_publico(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("core:catalogo"))
        self.assertContains(response, "Ver catálogo público")

    def test_editar_usuario_se_abre_en_dialogo_accesible(self):
        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "usuarios"})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<dialog")
        self.assertContains(response, 'aria-haspopup="dialog"')
        self.assertContains(response, "data-dashboard-dialog-open=")

    def test_asignacion_de_grupos_usa_opciones_visuales_en_usuarios(self):
        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "usuarios"})
        )

        self.assertEqual(response.status_code, 200)
        recurso = response.context["recurso"]
        self.assertIsInstance(
            recurso["crear_formulario"].fields["groups"].widget,
            forms.CheckboxSelectMultiple,
        )
        self.assertIsInstance(
            recurso["filas"][0]["formulario"].fields["groups"].widget,
            forms.CheckboxSelectMultiple,
        )
        self.assertContains(response, "dashboard-field--groups")
        self.assertContains(response, "dashboard-permissions")
        self.assertContains(response, "dashboard-section__heading--users")
        self.assertContains(response, "Completa los datos de la cuenta")
        self.assertContains(response, "Aún no hay grupos creados.")
        self.assertContains(response, "Crear usuario")

    def test_crear_usuario_desde_el_dashboard_asigna_rol(self):
        url = reverse("core:admin_section", kwargs={"seccion": "usuarios"})
        get_response = self.client.get(url)
        self.assertNotIn("username", get_response.context["recurso"]["crear_formulario"].fields)

        response = self.client.post(
            url,
            {
                "recurso": "usuarios",
                "accion": "create",
                "usuarios-nuevo-email": "mayorista@example.com",
                "usuarios-nuevo-first_name": "Nuevo",
                "usuarios-nuevo-last_name": "Mayorista",
                "usuarios-nuevo-tipo_documento": "CC",
                "usuarios-nuevo-documento": "5566778899",
                "usuarios-nuevo-fecha_nacimiento": "2000-05-20",
                "usuarios-nuevo-telefono": "3005556677",
                "usuarios-nuevo-rol": "MAYORISTA",
                "usuarios-nuevo-password1": "StrongPass123!",
                "usuarios-nuevo-password2": "StrongPass123!",
            },
        )

        self.assertRedirects(response, f"{url}#registros")
        nuevo_usuario = get_user_model().objects.get(email="mayorista@example.com")
        self.assertTrue(nuevo_usuario.username)
        self.assertEqual(nuevo_usuario.rol, "MAYORISTA")
        self.assertTrue(nuevo_usuario.check_password("StrongPass123!"))

    def test_dashboard_muestra_los_modulos_y_el_grupo_de_administracion(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Saltar al contenido principal")
        self.assertContains(response, "Tienda")
        self.assertContains(response, "Administración")
        self.assertContains(response, "Dashboard")
        self.assertContains(
            response,
            '<span class="sidebar-user__name">Admin</span>',
            html=True,
        )
        self.assertContains(response, f'href="{reverse("usuarios:perfil")}"')
        for modulo in ("productos", "colecciones", "categorias"):
            self.assertContains(
                response,
                reverse("core:admin_section", kwargs={"seccion": modulo}),
            )
        for modulo in ("inventario", "pedidos", "clientes", "reportes"):
            self.assertContains(
                response,
                reverse("core:admin_modulo", kwargs={"seccion": modulo}),
            )

    def test_dashboard_calcula_clientes_y_stock_desde_la_base_de_datos(self):
        get_user_model().objects.create_user(
            username="cliente_activo",
            password="password123",
            email="cliente-activo@example.com",
            rol="CLIENTE",
            is_active=True,
        )
        get_user_model().objects.create_user(
            username="cliente_inactivo",
            password="password123",
            email="cliente-inactivo@example.com",
            rol="CLIENTE",
            is_active=False,
        )
        administrador = get_user_model().objects.create_user(
            username="administrador_por_grupo",
            password="password123",
            email="admin-grupo-stats@example.com",
            rol="CLIENTE",
        )
        administrador.groups.add(Group.objects.create(name="Administrador"))
        coleccion = Coleccion.objects.create(nombre="Colección de estadísticas")
        producto = Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo para estadísticas",
            precio="100000.00",
        )
        talla = Talla.objects.create(talla_us="7.0")
        talla_inactiva = Talla.objects.create(talla_us="8.0")
        material = Material.objects.create(nombre="Oro para estadísticas")
        VarianteProducto.objects.create(
            producto=producto,
            talla=talla_inactiva,
            material=material,
            sku="STATS-ACTIVA",
            stock=4,
            activa=True,
        )
        VarianteProducto.objects.create(
            producto=producto,
            talla=talla,
            material=material,
            sku="STATS-INACTIVA",
            stock=1,
            activa=False,
        )

        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(response.status_code, 200)
        estadisticas = response.context["estadisticas"]
        self.assertEqual(estadisticas["clientes"], 1)
        self.assertEqual(estadisticas["productos_publicados"], 1)
        self.assertEqual(estadisticas["colecciones_activas"], 1)
        self.assertEqual(estadisticas["stock_bajo"], 1)
        self.assertEqual(estadisticas["unidades_stock"], 4)
        self.assertEqual(estadisticas["ventas_mes"], Decimal("0.00"))
        self.assertContains(response, "Aún no hay ventas")
        self.assertNotContains(response, "TODO")
        self.assertContains(response, "Catálogo actual:")

    def test_modulo_categorias_usa_el_crud_y_marca_el_menu_activo(self):
        url = reverse("core:admin_section", kwargs={"seccion": "categorias"})
        Categoria.objects.create(nombre="Anillos")

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "admin_custom/section.html")
        self.assertContains(response, "Lista de categorías")
        self.assertContains(response, "Buscar categoría")
        self.assertContains(response, "Nueva categoría")
        self.assertContains(response, "categories-dialog--delete")
        self.assertContains(response, "Editar categoría")
        self.assertContains(response, "data-character-counter")
        self.assertContains(response, "Si la desactivas, dejará de mostrarse en la tienda.")
        self.assertContains(response, 'role="switch"')
        self.assertContains(response, 'aria-checked="true"')
        self.assertContains(response, "Guardar cambios")
        self.assertContains(response, f'href="{url}" aria-current="page"')

    def test_categoria_se_puede_crear_y_editar_desde_el_panel(self):
        url = reverse("core:admin_section", kwargs={"seccion": "categorias"})
        response = self.client.post(
            url,
            {
                "recurso": "categorias",
                "accion": "create",
                "categorias-nuevo-nombre": "Anillos",
                "categorias-nuevo-descripcion": "Compromiso y alianzas",
                "categorias-nuevo-activa": "on",
            },
        )
        self.assertRedirects(response, f"{url}#registros")
        categoria = Categoria.objects.get(nombre="Anillos")

        response = self.client.post(
            url,
            {
                "recurso": "categorias",
                "accion": "edit",
                "registro": categoria.pk,
                f"categorias-{categoria.pk}-nombre": "Anillos finos",
                f"categorias-{categoria.pk}-descripcion": "Piezas especiales",
                f"categorias-{categoria.pk}-activa": "",
            },
        )
        self.assertRedirects(response, f"{url}#registros")
        categoria.refresh_from_db()
        self.assertEqual(categoria.nombre, "Anillos finos")
        self.assertEqual(categoria.descripcion, "Piezas especiales")
        self.assertFalse(categoria.activa)

    def test_categoria_con_nombre_invalido_reabre_edicion_y_marca_error_accesible(self):
        categoria = Categoria.objects.create(nombre="Anillos")
        url = reverse("core:admin_section", kwargs={"seccion": "categorias"})

        response = self.client.post(
            url,
            {
                "recurso": "categorias",
                "accion": "edit",
                "registro": categoria.pk,
                f"categorias-{categoria.pk}-nombre": "",
                f"categorias-{categoria.pk}-descripcion": "",
                f"categorias-{categoria.pk}-activa": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-dashboard-dialog-autoshow")
        self.assertContains(response, 'aria-invalid="true"')
        self.assertContains(response, "Este campo es obligatorio.")

    def test_categoria_se_puede_eliminar_si_no_tiene_productos(self):
        categoria = Categoria.objects.create(nombre="Pulseras")
        url = reverse("core:admin_section", kwargs={"seccion": "categorias"})

        response = self.client.post(
            url,
            {
                "recurso": "categorias",
                "accion": "delete",
                "registro": categoria.pk,
            },
        )

        self.assertRedirects(response, f"{url}#registros")
        self.assertFalse(Categoria.objects.filter(pk=categoria.pk).exists())

    def test_categoria_con_productos_no_se_puede_eliminar(self):
        categoria = Categoria.objects.create(nombre="Aretes")
        coleccion = Coleccion.objects.create(nombre="Colección de aretes")
        producto = Producto.objects.create(
            categoria=categoria,
            coleccion=coleccion,
            nombre="Arete dorado",
            precio="100000.00",
        )
        url = reverse("core:admin_section", kwargs={"seccion": "categorias"})

        response = self.client.post(
            url,
            {
                "recurso": "categorias",
                "accion": "delete",
                "registro": categoria.pk,
            },
            follow=True,
        )

        self.assertContains(
            response,
            "No se puede eliminar una categoría que tiene productos.",
        )
        categoria.refresh_from_db()
        self.assertEqual(producto.categoria_id, categoria.pk)

    def test_grupo_administrador_puede_abrir_el_panel_sin_is_staff(self):
        grupo = Group.objects.create(name="Administrador")
        usuario = get_user_model().objects.create_user(
            username="admin_grupo",
            password="password123",
            email="admin-grupo@example.com",
        )
        usuario.groups.add(grupo)
        self.client.force_login(usuario)

        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Administración")
        self.assertContains(response, "Panel de administrador")
        response = self.client.get(
            reverse(
                "core:admin_modulo",
                kwargs={"seccion": "panel-administrador"},
            )
        )
        self.assertEqual(response.status_code, 200)

    def test_usuario_sin_rol_administrador_no_puede_abrir_modulos_del_panel(self):
        usuario = get_user_model().objects.create_user(
            username="usuario_sin_acceso",
            password="password123",
            email="usuario@example.com",
        )
        self.client.force_login(usuario)

        response = self.client.get(
            reverse("core:admin_modulo", kwargs={"seccion": "categorias"})
        )

        self.assertEqual(response.status_code, 403)

    def test_seccion_actual_se_marca_como_pagina_activa(self):
        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("core:admin_section", kwargs={"seccion": "impuestos"})}" '
            'aria-current="page"',
        )

    def test_usuario_con_rol_admin_pero_sin_is_staff_no_accede_al_panel(self):
        usuario = get_user_model().objects.create_user(
            username="admin_sin_staff",
            password="password123",
            rol="ADMIN",
            first_name="Admin",
            last_name="Sin acceso",
            tipo_documento="CC",
            documento="987654321",
            fecha_nacimiento=date(1990, 1, 1),
        )
        self.client.force_login(usuario)

        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        )

        self.assertEqual(response.status_code, 403)

    def test_staff_sin_permiso_de_modelo_no_accede_a_la_seccion(self):
        usuario = get_user_model().objects.create_user(
            username="staff_sin_permiso",
            password="password123",
            is_staff=True,
            first_name="Staff",
            last_name="Sin permiso",
            tipo_documento="CC",
            documento="876543210",
            fecha_nacimiento=date(1990, 1, 1),
        )
        self.client.force_login(usuario)

        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        )

        self.assertEqual(response.status_code, 403)

    def test_staff_con_permiso_de_modelo_puede_ver_la_seccion(self):
        usuario = get_user_model().objects.create_user(
            username="staff_con_permiso",
            password="password123",
            is_staff=True,
            first_name="Staff",
            last_name="Con permiso",
            tipo_documento="CC",
            documento="765432109",
            fecha_nacimiento=date(1990, 1, 1),
        )
        permiso_ver_impuesto = Permission.objects.get(
            content_type__app_label="configuracion",
            codename="view_impuesto",
        )
        usuario.user_permissions.add(permiso_ver_impuesto)
        self.client.force_login(usuario)

        response = self.client.get(
            reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        )

        self.assertEqual(response.status_code, 200)

    def test_editar_permisos_de_grupo_actualiza_acceso_de_sus_miembros(self):
        grupo = Group.objects.create(name="Operadores de catálogo")
        permiso_anterior = Permission.objects.get(
            content_type__app_label="core",
            codename="view_producto",
        )
        permiso_nuevo = Permission.objects.get(
            content_type__app_label="core",
            codename="change_producto",
        )
        grupo.permissions.add(permiso_anterior)
        miembro = get_user_model().objects.create_user(
            username="miembro_catalogo",
            password="PruebaSegura123!",
            is_staff=True,
            first_name="Miembro",
            last_name="Catálogo",
            tipo_documento="CC",
            documento="345678901",
            fecha_nacimiento=date(1990, 1, 1),
        )
        miembro.groups.add(grupo)
        url = reverse("core:admin_section", kwargs={"seccion": "grupos"})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Permisos del grupo")
        self.assertContains(response, "dashboard-form--groups")
        self.assertContains(response, "dashboard-field--permissions")
        self.assertContains(response, "dashboard-permissions")
        self.assertContains(response, "· Cambiar")
        self.assertContains(
            response,
            "Los usuarios miembros del grupo reciben estos permisos.",
        )
        self.assertRegex(
            response.content.decode(),
            rf'<input[^>]*name="grupos-{grupo.pk}-permissions"'
            rf'[^>]*value="{permiso_anterior.pk}"[^>]*checked',
        )

        response = self.client.post(
            url,
            {
                "recurso": "grupos",
                "accion": "edit",
                "registro": grupo.pk,
                f"grupos-{grupo.pk}-name": grupo.name,
                f"grupos-{grupo.pk}-permissions": [permiso_nuevo.pk],
            },
        )

        self.assertRedirects(response, f"{url}#registros")
        grupo.refresh_from_db()
        self.assertQuerySetEqual(
            grupo.permissions.order_by("pk"),
            [permiso_nuevo],
        )
        miembro_actualizado = get_user_model().objects.get(pk=miembro.pk)
        self.assertTrue(miembro_actualizado.has_perm("core.change_producto"))
        self.assertFalse(miembro_actualizado.has_perm("core.view_producto"))

    def test_staff_sin_permiso_para_cambiar_grupos_no_puede_modificarlos(self):
        grupo = Group.objects.create(name="Grupo protegido")
        permiso_ver_grupo = Permission.objects.get(
            content_type__app_label="auth",
            codename="view_group",
        )
        permiso_cambiar_producto = Permission.objects.get(
            content_type__app_label="core",
            codename="change_producto",
        )
        usuario = get_user_model().objects.create_user(
            username="staff_solo_lectura_grupos",
            password="PruebaSegura123!",
            is_staff=True,
            first_name="Staff",
            last_name="Lectura",
            tipo_documento="CC",
            documento="456789012",
            fecha_nacimiento=date(1990, 1, 1),
        )
        usuario.user_permissions.add(permiso_ver_grupo)
        self.client.force_login(usuario)
        url = reverse("core:admin_section", kwargs={"seccion": "grupos"})

        response = self.client.post(
            url,
            {
                "recurso": "grupos",
                "accion": "edit",
                "registro": grupo.pk,
                f"grupos-{grupo.pk}-name": grupo.name,
                f"grupos-{grupo.pk}-permissions": [permiso_cambiar_producto.pk],
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(grupo.permissions.exists())

    def test_crear_impuesto_desde_el_panel_respeta_nombre_unico(self):
        url = reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        impuesto = Impuesto.objects.create(nombre="IVA", tasa="19.00")

        response = self.client.post(url, {
            "recurso": "impuestos",
            "accion": "create",
            "impuestos-nuevo-nombre": "IVA",
            "impuestos-nuevo-tasa": "16.00",
            "impuestos-nuevo-vigente": "on",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Impuesto.objects.count(), 1)
        impuesto.refresh_from_db()
        self.assertEqual(impuesto.tasa, Decimal("19.00"))

    def test_crear_impuesto_desde_el_panel(self):
        url = reverse("core:admin_section", kwargs={"seccion": "impuestos"})

        response = self.client.post(url, {
            "recurso": "impuestos",
            "accion": "create",
            "impuestos-nuevo-nombre": "IVA",
            "impuestos-nuevo-tasa": "19.00",
            "impuestos-nuevo-vigente": "on",
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Impuesto.objects.get().nombre, "IVA")

    def test_listado_del_panel_muestra_los_registros(self):
        Impuesto.objects.create(nombre="IVA", tasa="19.00")
        url = reverse("core:admin_section", kwargs={"seccion": "impuestos"})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "IVA")
        self.assertContains(response, "19.00")

    def test_crear_moneda_principal_desmarca_la_anterior(self):
        Moneda.objects.create(
            codigo_iso="COP",
            nombre="Peso colombiano",
            simbolo="$",
            es_principal=True,
        )
        url = reverse("core:admin_section", kwargs={"seccion": "monedas"})

        response = self.client.post(url, {
            "recurso": "monedas",
            "accion": "create",
            "monedas-nuevo-codigo_iso": "USD",
            "monedas-nuevo-nombre": "Dólar estadounidense",
            "monedas-nuevo-simbolo": "$",
            "monedas-nuevo-tasa_cambio": "1.0000",
            "monedas-nuevo-es_principal": "on",
            "monedas-nuevo-activa": "on",
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Moneda.objects.get(codigo_iso="COP").es_principal)
        self.assertTrue(Moneda.objects.get(codigo_iso="USD").es_principal)

    def test_rechazar_moneda_con_codigo_iso_duplicado(self):
        Moneda.objects.create(
            codigo_iso="COP",
            nombre="Peso colombiano",
            simbolo="$",
        )
        url = reverse("core:admin_section", kwargs={"seccion": "monedas"})

        response = self.client.post(url, {
            "recurso": "monedas",
            "accion": "create",
            "monedas-nuevo-codigo_iso": "COP",
            "monedas-nuevo-nombre": "Peso duplicado",
            "monedas-nuevo-simbolo": "$",
            "monedas-nuevo-tasa_cambio": "1.0000",
            "monedas-nuevo-activa": "on",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Moneda.objects.count(), 1)

    def test_crear_idioma_principal_desmarca_el_anterior(self):
        Idioma.objects.create(codigo="es", nombre="Español", es_principal=True)
        url = reverse("core:admin_section", kwargs={"seccion": "idiomas"})

        response = self.client.post(url, {
            "recurso": "idiomas",
            "accion": "create",
            "idiomas-nuevo-codigo": "en",
            "idiomas-nuevo-nombre": "English",
            "idiomas-nuevo-es_principal": "on",
            "idiomas-nuevo-activo": "on",
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Idioma.objects.get(codigo="es").es_principal)
        self.assertTrue(Idioma.objects.get(codigo="en").es_principal)

    def test_rechazar_idioma_con_codigo_duplicado(self):
        Idioma.objects.create(codigo="es", nombre="Español")
        url = reverse("core:admin_section", kwargs={"seccion": "idiomas"})

        response = self.client.post(url, {
            "recurso": "idiomas",
            "accion": "create",
            "idiomas-nuevo-codigo": "es",
            "idiomas-nuevo-nombre": "Español duplicado",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Idioma.objects.count(), 1)

    def test_editar_parametros_registra_usuario_y_fecha_de_actualizacion(self):
        parametros = ParametroGeneral.get_solo()
        url = reverse("core:admin_section", kwargs={"seccion": "parametros"})

        response = self.client.post(url, {
            "recurso": "parametros",
            "accion": "edit",
            "registro": parametros.pk,
            f"parametros-{parametros.pk}-nombre_tienda": "Oro del Sol actualizado",
            f"parametros-{parametros.pk}-lema": "Joyería fina",
            f"parametros-{parametros.pk}-nit": "901.999.888-1",
            f"parametros-{parametros.pk}-correo_contacto": "info@orodelsol.com",
            f"parametros-{parametros.pk}-telefono_contacto": "3001234567",
            f"parametros-{parametros.pk}-direccion": "Carrera 15",
            f"parametros-{parametros.pk}-ciudad": "Bogotá",
            f"parametros-{parametros.pk}-horario_atencion": "Lunes a viernes",
        })

        self.assertEqual(response.status_code, 302)
        parametros.refresh_from_db()
        self.assertEqual(parametros.nombre_tienda, "Oro del Sol actualizado")
        self.assertEqual(parametros.actualizado_por.username, "administrador")
        self.assertIsNotNone(parametros.fecha_actualizacion)

    def test_editar_parametros_rechaza_nombre_obligatorio_vacio(self):
        parametros = ParametroGeneral.get_solo()
        nombre_original = parametros.nombre_tienda
        url = reverse("core:admin_section", kwargs={"seccion": "parametros"})

        response = self.client.post(url, {
            "recurso": "parametros",
            "accion": "edit",
            "registro": parametros.pk,
            f"parametros-{parametros.pk}-nombre_tienda": "",
            f"parametros-{parametros.pk}-lema": "",
            f"parametros-{parametros.pk}-nit": "901.999.888-1",
            f"parametros-{parametros.pk}-correo_contacto": "info@orodelsol.com",
            f"parametros-{parametros.pk}-telefono_contacto": "3001234567",
            f"parametros-{parametros.pk}-direccion": "Carrera 15",
            f"parametros-{parametros.pk}-ciudad": "Bogotá",
            f"parametros-{parametros.pk}-horario_atencion": "",
        })

        self.assertEqual(response.status_code, 200)
        parametros.refresh_from_db()
        self.assertEqual(parametros.nombre_tienda, nombre_original)
        self.assertTrue(response.context["recurso"]["filas"][0]["formulario"].errors)

    def test_parametros_generales_no_permiten_crear_un_segundo_registro(self):
        ParametroGeneral.get_solo()
        url = reverse("core:admin_section", kwargs={"seccion": "parametros"})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["recurso"]["crear_formulario"])


class MenuLateralTests(TestCase):
    CLAVES_CONFIGURACION = [
        "parametros",
        "impuestos",
        "monedas",
        "idiomas",
        "costos_envio",
        "metodos_pago",
        "politicas_comerciales",
        "plantillas_documentos",
    ]
    CLAVES_SUELTAS = ["productos", "colecciones", "usuarios", "grupos"]

    def crear_staff(self, username, documento, codenames=()):
        usuario = get_user_model().objects.create_user(
            username=username,
            password="password123",
            is_staff=True,
            first_name="Staff",
            last_name="Prueba",
            tipo_documento="CC",
            documento=documento,
            fecha_nacimiento=date(1990, 1, 1),
        )
        for codename in codenames:
            usuario.user_permissions.add(
                Permission.objects.get(codename=codename)
            )
        return usuario

    def setUp(self):
        administrador = get_user_model().objects.create_superuser(
            username="administrador",
            password="clave-de-prueba",
            first_name="Admin",
            last_name="Prueba",
            tipo_documento="CC",
            documento="123456789",
            fecha_nacimiento=date(1990, 1, 1),
            telefono="3001234567",
        )
        self.client.force_login(administrador)

    def url_seccion(self, clave):
        return reverse("core:admin_section", kwargs={"seccion": clave})

    def claves(self, entradas):
        return [entrada["recurso"]["key"] for entrada in entradas]

    def claves_panel(self, entradas):
        return [entrada["key"] for entrada in entradas]

    def test_navegacion_muestra_grupos_y_modulos_en_el_orden_previsto(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        menu = response.context["menu_panel"]
        self.assertEqual(
            self.claves_panel(menu["tienda"]),
            [
                "dashboard",
                "productos",
                "categorias",
                "colecciones",
                "inventario",
                "pedidos",
                "clientes",
                "reportes",
            ],
        )
        self.assertEqual(
            self.claves_panel(menu["administracion"]),
            ["panel-administrador", "usuarios", "configuracion"],
        )
        self.assertContains(response, "Tienda")
        self.assertContains(response, "Administración")
        menu_lateral = response.context["menu_lateral"]
        grupo = next(g for g in menu_lateral["grupos"] if g["key"] == "configuracion")
        self.assertEqual(grupo["title"], "Configuración")
        self.assertEqual(self.claves(grupo["items"]), self.CLAVES_CONFIGURACION)

    def test_configuracion_se_marca_activa_en_sus_secciones(self):
        for clave in self.CLAVES_CONFIGURACION:
            with self.subTest(seccion=clave):
                response = self.client.get(self.url_seccion(clave))
                config = next(
                    item
                    for item in response.context["menu_panel"]["administracion"]
                    if item["key"] == "configuracion"
                )
                self.assertTrue(config["activo"])

    def test_modulo_de_tienda_se_marca_activo(self):
        response = self.client.get(self.url_seccion("productos"))
        productos = next(
            item
            for item in response.context["menu_panel"]["tienda"]
            if item["key"] == "productos"
        )
        self.assertTrue(productos["activo"])

        self.assertContains(
            response,
            f'href="{self.url_seccion("productos")}" aria-current="page"',
        )

    def test_permisos_filtran_los_submodulos_visibles(self):
        usuario = self.crear_staff("solo_impuestos", "111", ["view_impuesto"])
        self.client.force_login(usuario)

        response = self.client.get(self.url_seccion("impuestos"))

        menu = response.context["menu_lateral"]
        self.assertEqual(self.claves(menu["grupos"][0]["items"]), ["impuestos"])
        self.assertEqual(menu["sueltos"], [])
        config = response.context["menu_panel"]["administracion"][-1]
        self.assertEqual(config["url"], self.url_seccion("impuestos"))

    def test_administracion_aparece_para_staff_aunque_tenga_permisos_limitados(self):
        usuario = self.crear_staff("solo_productos", "222", ["view_producto"])
        self.client.force_login(usuario)

        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertContains(response, "Administración")
        self.assertEqual(
            self.claves_panel(response.context["menu_panel"]["administracion"]),
            ["panel-administrador"],
        )

    def test_el_servidor_sigue_bloqueando_submodulos_sin_permiso(self):
        usuario = self.crear_staff("solo_impuestos_2", "333", ["view_impuesto"])
        self.client.force_login(usuario)

        response = self.client.get(self.url_seccion("monedas"))

        self.assertEqual(response.status_code, 403)

    def test_configuracion_conserva_su_acceso_desde_el_menu(self):
        recurso = next(r for r in RECURSOS if r["key"] == "costos_envio")
        self.assertEqual(recurso["icon"], "bxs-truck")

        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertContains(
            response,
            f'href="{reverse("core:admin_section", kwargs={"seccion": "costos_envio"})}"',
        )
        self.assertEqual(self.client.get(self.url_seccion("costos_envio")).status_code, 200)

    def test_el_resto_del_menu_sigue_funcionando(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        for clave in self.CLAVES_SUELTAS:
            with self.subTest(recurso=clave):
                self.assertEqual(
                    self.client.get(self.url_seccion(clave)).status_code, 200
                )
        self.assertContains(response, "Dashboard")
        self.assertContains(response, "Ver tienda", count=1)

    def test_construir_menu_ignora_recursos_sin_grupo_conocido(self):
        recursos = [
            {"key": "a", "grupo": "no_existe"},
            {"key": "b"},
        ]

        menu = construir_menu(recursos, "a")

        self.assertEqual(menu["grupos"], [])
        self.assertEqual(self.claves(menu["sueltos"]), ["a", "b"])


class MigasTests(TestCase):
    def setUp(self):
        administrador = get_user_model().objects.create_superuser(
            username="administrador",
            password="clave-de-prueba",
            first_name="Admin",
            last_name="Prueba",
            tipo_documento="CC",
            documento="123456789",
            fecha_nacimiento=date(1990, 1, 1),
            telefono="3001234567",
        )
        self.client.force_login(administrador)

    def titulos(self, migas):
        return [miga["title"] for miga in migas]

    def test_migas_del_resumen(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        migas = response.context["migas"]
        self.assertEqual(self.titulos(migas), ["Panel"])
        self.assertIsNone(migas[0]["url"])
        self.assertContains(response, 'aria-label="Migas de pan"')

    def test_migas_de_un_submodulo_incluyen_el_grupo(self):
        url = reverse("core:admin_section", kwargs={"seccion": "impuestos"})
        response = self.client.get(url)

        migas = response.context["migas"]
        self.assertEqual(
            self.titulos(migas), ["Panel", "Configuración", "Impuestos"]
        )
        self.assertEqual(migas[0]["url"], reverse("core:admin_dashboard"))
        self.assertIsNone(migas[1]["url"])
        self.assertIsNone(migas[2]["url"])
        self.assertContains(
            response, f'<a href="{reverse("core:admin_dashboard")}">Panel</a>'
        )

    def test_migas_de_un_recurso_sin_grupo(self):
        url = reverse("core:admin_section", kwargs={"seccion": "productos"})
        response = self.client.get(url)

        self.assertEqual(
            self.titulos(response.context["migas"]),
            ["Panel", "Productos"],
        )

    def test_construir_migas_con_clave_desconocida_no_falla(self):
        migas = construir_migas("no_existe")

        self.assertEqual(self.titulos(migas), ["Panel"])


class ResponsivePanelTests(TestCase):
    def setUp(self):
        administrador = get_user_model().objects.create_superuser(
            username="administrador",
            password="clave-de-prueba",
            first_name="Admin",
            last_name="Prueba",
            tipo_documento="CC",
            documento="123456789",
            fecha_nacimiento=date(1990, 1, 1),
            telefono="3001234567",
        )
        self.client.force_login(administrador)

    def test_la_pagina_incluye_boton_de_menu_overlay_y_script(self):
        response = self.client.get(reverse("core:admin_dashboard"))

        self.assertContains(response, 'id="menuToggle"')
        self.assertContains(response, 'aria-controls="sidebar"')
        self.assertContains(response, 'aria-expanded="false"')
        self.assertContains(response, 'id="dashboardOverlay"')
        self.assertContains(response, "js/dashboard.js")


class ColeccionCBVTests(TestCase):
    def setUp(self):
        usuario = get_user_model().objects.create_user(
            username="crud",
            password="PruebaSegura123!",
            first_name="Usuario",
            last_name="Prueba",
            tipo_documento="CC",
            documento="987654321",
            fecha_nacimiento=date(1995, 5, 10),
            telefono="3007654321",
            is_staff=True,
        )
        # Permisos de colección necesarios para las operaciones CRUD.
        ct = ContentType.objects.get_for_model(Coleccion)
        for codename in ("view_coleccion", "add_coleccion", "change_coleccion", "delete_coleccion"):
            usuario.user_permissions.add(Permission.objects.get(codename=codename, content_type=ct))
        self.client.force_login(usuario)

    def test_listado_muestra_titulo_y_colecciones(self):
        Coleccion.objects.create(nombre="Luz Dorada", temporada="Clásica")

        response = self.client.get(reverse("core:coleccion_listar"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Colecciones")
        self.assertContains(response, "Luz Dorada")

    def test_crear_y_actualizar_coleccion(self):
        create_response = self.client.post(
            reverse("core:coleccion_crear"),
            {
                "nombre": "Luz Dorada",
                "descripcion": "Diseños clásicos",
                "temporada": "Clásica",
                "imagen_url": "",
                "activa": "on",
            },
        )
        coleccion = Coleccion.objects.get(nombre="Luz Dorada")

        self.assertRedirects(create_response, reverse("core:coleccion_listar"))

        update_response = self.client.post(
            reverse("core:coleccion_editar", kwargs={"pk": coleccion.pk}),
            {
                "nombre": "Luz Dorada 2026",
                "descripcion": "Diseños clásicos actualizados",
                "temporada": "2026",
                "imagen_url": "",
                "activa": "on",
            },
        )
        coleccion.refresh_from_db()

        self.assertRedirects(update_response, reverse("core:coleccion_listar"))
        self.assertEqual(coleccion.nombre, "Luz Dorada 2026")

    def test_eliminar_coleccion_por_post(self):
        coleccion = Coleccion.objects.create(nombre="Temporal")

        response = self.client.post(
            reverse("core:coleccion_eliminar", kwargs={"pk": coleccion.pk})
        )

        self.assertRedirects(response, reverse("core:coleccion_listar"))
        self.assertFalse(Coleccion.objects.filter(pk=coleccion.pk).exists())

    def test_eliminar_coleccion_con_productos_muestra_error(self):
        coleccion = Coleccion.objects.create(nombre="Con productos")
        Producto.objects.create(
            coleccion=coleccion,
            nombre="Anillo de prueba",
            precio="100000.00",
        )

        response = self.client.post(
            reverse("core:coleccion_eliminar", kwargs={"pk": coleccion.pk}),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "tiene productos asociados")
        self.assertTrue(Coleccion.objects.filter(pk=coleccion.pk).exists())


class AuthenticationViewTests(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_user(
            username="acceso",
            email="acceso@example.com",
            password="PruebaSegura123!",
            first_name="Usuario",
            last_name="Autenticado",
            tipo_documento="CC",
            documento="123450987",
            fecha_nacimiento=date(1992, 3, 14),
            telefono="3001230098",
        )

    def test_login_view_muestra_formulario_y_conserva_next(self):
        response = self.client.get(
            reverse("core:iniciar_sesion"),
            {"next": reverse("core:producto_listar")},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertContains(response, 'name="csrfmiddlewaretoken"', html=False)
        self.assertContains(response, 'name="next"', html=False)

    @override_settings(GOOGLE_OAUTH_ENABLED=True)
    def test_login_muestra_acceso_google_y_conserva_next(self):
        response = self.client.get(
            reverse("core:iniciar_sesion"),
            {"next": reverse("core:producto_listar")},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'action="/accounts/google/login/"',
            html=False,
        )
        self.assertContains(response, "Iniciar sesión con Google")
        self.assertContains(
            response,
            f'<input type="hidden" name="next" value="{reverse("core:producto_listar")}">',
            html=False,
        )

    @override_settings(GOOGLE_OAUTH_ENABLED=False)
    def test_login_indica_cuando_google_no_esta_configurado(self):
        response = self.client.get(reverse("core:iniciar_sesion"))

        self.assertContains(response, "Iniciar sesión con Google")
        self.assertContains(response, "El acceso con Google estará disponible")
        self.assertContains(response, "disabled", html=False)

    def test_login_y_logout(self):
        login_response = self.client.post(
            reverse("core:iniciar_sesion"),
            {"email": self.usuario.email, "password": "PruebaSegura123!"},
        )
        self.assertRedirects(login_response, "/usuario/perfil/")

        logout_response = self.client.post(reverse("core:cerrar_sesion"))
        self.assertRedirects(logout_response, reverse("core:iniciar_sesion"))
