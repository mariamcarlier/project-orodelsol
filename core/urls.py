from django.contrib.auth import views as auth_views
from django.urls import path

from usuarios.forms import RateLimitedAuthenticationForm

from . import views, vistas_galeria

app_name = "core"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("catalogo/", views.catalogo, name="catalogo"),
    path(
        "catalogo/<int:pk>/",
        views.catalogo_detalle,
        name="catalogo_detalle",
    ),
    path("favoritos/", views.favoritos, name="favoritos"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html",
            form_class=RateLimitedAuthenticationForm,
        ),
        name="iniciar_sesion",
    ),
    path(
        "logout/",
        auth_views.LogoutView.as_view(),
        name="cerrar_sesion",
    ),
    path("panel-admin/", views.admin_dashboard, name="admin_dashboard"),
    path(
        "panel-admin/modulo/<str:seccion>/",
        views.admin_module_placeholder,
        name="admin_modulo",
    ),
    path(
        "panel-admin/<str:seccion>/",
        views.admin_section,
        name="admin_section",
    ),
    path("productos/", views.producto_listar, name="producto_listar"),
    path(
        "productos/<int:pk>/piedras/<str:ref>/disponible/",
        views.producto_piedra_disponible,
        name="producto_piedra_disponible",
    ),
    path("productos/nuevo/", views.producto_guardar, name="producto_crear"),
    path("productos/<int:pk>/editar/", views.producto_guardar, name="producto_editar"),
    path("productos/<int:pk>/eliminar/", views.producto_eliminar, name="producto_eliminar"),
    path(
        "productos/<int:pk>/galeria/",
        vistas_galeria.producto_galeria,
        name="producto_galeria",
    ),
    path("colecciones/", views.ColeccionListView.as_view(), name="coleccion_listar"),
    path(
        "colecciones/nueva/",
        views.ColeccionCreateView.as_view(),
        name="coleccion_crear",
    ),
    path(
        "colecciones/<int:pk>/editar/",
        views.ColeccionUpdateView.as_view(),
        name="coleccion_editar",
    ),
    path(
        "colecciones/<int:pk>/eliminar/",
        views.ColeccionDeleteView.as_view(),
        name="coleccion_eliminar",
    ),
]
