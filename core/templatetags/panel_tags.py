"""Filtros de plantilla del panel propio (sin acoplar `usuarios` ni `settings.py`)."""

from django import template

from core.dashboard import tiene_acceso_panel

register = template.Library()


@register.filter
def puede_ver_panel(usuario):
    """True si el usuario está autorizado a entrar al panel propio `/panel-admin/`."""
    return tiene_acceso_panel(usuario)
