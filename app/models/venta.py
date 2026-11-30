from datetime import datetime, timezone
from decimal import Decimal
from app import db

class Venta(db.Model):
    __tablename__ = 'ventas'

    id = db.Column(db.Integer, primary_key=True)
    fecha_venta = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    fecha_pago = db.Column(db.DateTime, nullable=True)

    total = db.Column(db.Numeric, nullable=False)
    descuento = db.Column(db.Numeric, default=0)
    pagado = db.Column(db.Numeric, default=0)
    saldo = db.Column(db.Numeric, default=0)  # NUEVO CAMPO
    forma_pago_id = db.Column(db.Integer, db.ForeignKey('formas_pago.id'), nullable=True)
    estado_id = db.Column(db.Integer, db.ForeignKey('status.id'), nullable=False)
    observaciones = db.Column(db.Text, nullable=True)
    vendedor_id = db.Column(db.Integer, db.ForeignKey('usuarios.id'), nullable=False)
    cliente_id = db.Column(db.Integer, db.ForeignKey('clientes.id'), nullable=True)
    
    factura_id = db.Column(db.Integer, db.ForeignKey('facturas.id'), nullable=True)
    factura = db.relationship('Factura', back_populates='ventas')
    
    recargo_tarjeta = db.Column(db.Numeric, default=0)
    persona_autorizada_id = db.Column(db.Integer, db.ForeignKey('personas_autorizadas.id'), nullable=True)
    persona_autorizada = db.relationship('PersonaAutorizada', lazy=True)
    
    vendedor = db.relationship('Usuario', back_populates='ventas', lazy=True)
    cliente = db.relationship('Cliente', back_populates='ventas', lazy=True)
    forma_pago = db.relationship('FormaPago', lazy=True)
    estado = db.relationship('Status', lazy=True)

    detalles = db.relationship('DetalleVenta', back_populates='venta', lazy=True)

    def forma_pago_display(self):
        """
        Texto de forma de pago para mostrar. Si la venta se cobro con un
        solo metodo (el caso de siempre), es igual a self.forma_pago.nombre.
        Si se dividio en mas de un metodo (ej. Efectivo + Transferencia),
        se arman los nombres en el orden en que se cargaron los pagos.
        """
        pagos_con_forma = [p for p in (self.pagos or []) if p.forma_pago]
        if len(pagos_con_forma) <= 1:
            return self.forma_pago.nombre if self.forma_pago else None

        nombres = []
        for p in sorted(pagos_con_forma, key=lambda p: p.id):
            if p.forma_pago.nombre not in nombres:
                nombres.append(p.forma_pago.nombre)

        if len(nombres) <= 1:
            return self.forma_pago.nombre if self.forma_pago else None
        return " + ".join(nombres)

    def actualizar_saldo(self):
        """Actualiza el saldo según total y pagado y setea fecha_pago si se paga totalmente."""
        self.saldo = (self.total or 0) - (self.pagado or 0)
        if self.saldo <= 0:
            self.saldo = Decimal("0")
            if not self.fecha_pago:
                self.fecha_pago = datetime.now(timezone.utc)

    def serialize(self):
        return {
            "id": self.id,
            "fecha_venta": self.fecha_venta.isoformat(),
            "fecha_pago": self.fecha_pago.isoformat() if self.fecha_pago else None,
            "total": str(self.total),
            "descuento": str(self.descuento),
            "pagado": str(self.pagado),
            "saldo": str(self.saldo),  # NUEVO
            "forma_pago": self.forma_pago_display(),
            "pagos": [
                {"forma_pago_id": p.forma_pago_id, "forma_pago": p.forma_pago.nombre, "monto": str(p.monto)}
                for p in sorted(self.pagos or [], key=lambda p: p.id)
                if p.forma_pago
            ],
            "estado": self.estado.label if self.estado else None,
            "vendedor": self.vendedor.nombre if self.vendedor else None,
            "cliente": self.cliente.serialize() if self.cliente else None,
            "detalles": [detalle.serialize() for detalle in self.detalles],
            "recargo_tarjeta": str(self.recargo_tarjeta or 0),
            "persona_autorizada": self.persona_autorizada.serialize() if self.persona_autorizada else None,
            "cliente_id": self.cliente_id,
            "factura_id": self.factura_id,
            "observaciones": self.observaciones
        }