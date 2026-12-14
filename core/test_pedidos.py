from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from .models import (
    Categoria,
    Coleccion,
    DetallePedido,
    Material,
    Pedido,
    Producto,
    Talla,
    VarianteProducto,
)


class PedidoStockTests(TestCase):
    def setUp(self):
        self.cliente = get_user_model().objects.create_user(
            username="cliente-pedido",
            password="ClaveSegura123!",
            email="cliente-pedido@example.com",
            rol="CLIENTE",
            tipo_documento="CC",
            documento="998877665",
            fecha_nacimiento=date(1990, 1, 1),
            telefono="3001234567",
        )
        self.categoria = Categoria.objects.create(nombre="Anillos")
        self.coleccion = Coleccion.objects.create(nombre="Colección pedidos")
        self.producto = Producto.objects.create(
            categoria=self.categoria,
            coleccion=self.coleccion,
            nombre="Anillo de prueba",
            precio=Decimal("125000.00"),
            imagen_url="https://example.com/anillo.jpg",
        )
        self.talla = Talla.objects.create(talla_us=Decimal("7.0"))
        self.material = Material.objects.create(nombre="Oro de prueba")
        self.variante = VarianteProducto.objects.create(
            producto=self.producto,
            talla=self.talla,
            material=self.material,
            sku="ANILLO-7-ORO",
            stock=5,
        )

    def crear_pedido(self):
        pedido = Pedido.objects.create(
            cliente=self.cliente,
            metodo_pago="Transferencia",
            direccion_envio="Calle de prueba 123",
        )
        detalle = DetallePedido.objects.create(
            pedido=pedido,
            variante=self.variante,
            cantidad=3,
            precio_unitario=Decimal("125000.00"),
        )
        return pedido, detalle

    def test_pagar_descuenta_stock_y_cancelar_lo_devuelve(self):
        pedido, detalle = self.crear_pedido()
        self.assertEqual(detalle.subtotal, Decimal("375000.00"))

        pedido.estado = Pedido.Estado.PAGADO
        pedido.save()
        self.variante.refresh_from_db()
        pedido.refresh_from_db()
        self.assertEqual(self.variante.stock, 2)
        self.assertEqual(pedido.total, Decimal("375000.00"))

        pedido.estado = Pedido.Estado.EN_ENVIO
        pedido.save()
        self.variante.refresh_from_db()
        self.assertEqual(self.variante.stock, 2)

        pedido.estado = Pedido.Estado.CANCELADO
        pedido.save()
        self.variante.refresh_from_db()
        self.assertEqual(self.variante.stock, 5)

    def test_stock_insuficiente_impide_confirmar_el_pedido(self):
        pedido, _ = self.crear_pedido()
        self.variante.stock = 2
        self.variante.save(update_fields=("stock",))

        pedido.estado = Pedido.Estado.PAGADO
        with self.assertRaises(ValidationError):
            pedido.save()

        pedido.refresh_from_db()
        self.variante.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE)
        self.assertEqual(self.variante.stock, 2)

    def test_falta_de_stock_en_una_linea_revierte_toda_la_transaccion(self):
        pedido, _ = self.crear_pedido()
        otra_talla = Talla.objects.create(talla_us=Decimal("8.0"))
        otra_variante = VarianteProducto.objects.create(
            producto=self.producto,
            talla=otra_talla,
            material=self.material,
            sku="ANILLO-8-ORO",
            stock=0,
        )
        DetallePedido.objects.create(
            pedido=pedido,
            variante=otra_variante,
            cantidad=1,
            precio_unitario=Decimal("125000.00"),
        )

        pedido.estado = Pedido.Estado.PAGADO
        with self.assertRaises(ValidationError):
            pedido.save()

        self.variante.refresh_from_db()
        pedido.refresh_from_db()
        self.assertEqual(self.variante.stock, 5)
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE)

    def test_detalles_confirmados_no_se_editan_ni_se_borran(self):
        pedido, detalle = self.crear_pedido()
        pedido.estado = Pedido.Estado.PAGADO
        pedido.save()

        detalle.cantidad = 4
        with self.assertRaises(ValidationError):
            detalle.save()

        pedido.estado = Pedido.Estado.PENDIENTE
        with self.assertRaises(ValidationError):
            pedido.save()

        pedido.refresh_from_db()
        pedido.estado = Pedido.Estado.CANCELADO
        pedido.save()
        detalle.refresh_from_db()
        detalle.pedido.estado = Pedido.Estado.CANCELADO
        with self.assertRaises(ValidationError):
            detalle.delete()

    def test_borrar_detalle_pendiente_actualiza_el_total(self):
        pedido, detalle = self.crear_pedido()
        self.assertEqual(pedido.total, Decimal("375000.00"))

        detalle.delete()

        pedido.refresh_from_db()
        self.assertEqual(pedido.total, Decimal("0.00"))

    def test_borrar_pedido_pagado_devuelve_el_stock(self):
        pedido, _ = self.crear_pedido()
        pedido.estado = Pedido.Estado.PAGADO
        pedido.save()

        pedido.delete()

        self.variante.refresh_from_db()
        self.assertEqual(self.variante.stock, 5)
        self.assertFalse(Pedido.objects.exists())
