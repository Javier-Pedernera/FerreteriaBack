from datetime import datetime, timedelta, timezone
from decimal import Decimal
from operator import and_

from sqlalchemy import func
from app import db
from app.models.cliente import Cliente
from app.models.forma_pago import FormaPago
from app.models.movimiento_cliente import MovimientoCliente, TipoMovimientoCliente
from app.models.pago import Pago
from app.models.usuario import Usuario
from app.models.venta import Venta
from app.models.detalle_venta import DetalleVenta
from app.models.status import Status
from app.models.producto import Producto
from app.services.status_service import StatusService

class VentaService:

    @staticmethod
    def crear_venta(data):

        estado_inicial = Status.query.filter_by(code='in_progress').first()
        if not estado_inicial:
            raise ValueError("No se encontró el estado 'in_progress'")

        venta = Venta(
            fecha_venta=datetime.now(timezone.utc),
            total=data['total'],
            descuento=data.get('descuento', 0),
            forma_pago_id=data.get('forma_pago_id'),
            estado_id=estado_inicial.id,
            vendedor_id=data['vendedor_id'],
            cliente_id=data.get('cliente_id')  # 👈 sigue igual
        )

        db.session.add(venta)
        db.session.flush()  # obtener ID

        # =========================
        # DETALLES (SIN CAMBIOS)
        # =========================
        for item in data['detalles']:

            producto = Producto.query.get(item['producto_id'])
            if not producto:
                raise ValueError(f"Producto {item['producto_id']} no encontrado")

            if (
                producto.es_fraccionable and
                producto.presentacion_cantidad and
                producto.presentacion_cantidad > 0
            ):
                precio_costo_unitario = (
                    Decimal(producto.precio_ars) /
                    Decimal(producto.presentacion_cantidad)
                )
            else:
                precio_costo_unitario = Decimal(producto.precio_ars)

            precio_unitario = Decimal(item['precio_unitario'])

            porcentaje = None
            if precio_costo_unitario > 0:
                porcentaje = float(
                    ((precio_unitario - precio_costo_unitario) / precio_costo_unitario) * 100
                )

            detalle = DetalleVenta(
                venta_id=venta.id,
                producto_id=item['producto_id'],
                cantidad=int(item['cantidad']),
                precio_unitario=precio_unitario,
                precio_costo=precio_costo_unitario,
                porcentaje_ganancia_aplicado=porcentaje
            )

            db.session.add(detalle)

        # =========================
        # NUEVO SISTEMA (NO ROMPE NADA)
        # =========================
        if venta.cliente_id:

            movimiento = MovimientoCliente(
                cliente_id=venta.cliente_id,
                tipo=TipoMovimientoCliente.VENTA,
                monto=-Decimal(venta.total),
                venta_id=venta.id,
                observaciones="AUTO: venta creada"
            )

            db.session.add(movimiento)

        # =========================
        # COMMIT FINAL (igual que antes)
        # =========================
        db.session.commit()

        return venta.serialize()

    @staticmethod
    def obtener_por_id(venta_id):
        venta = Venta.query.get(venta_id)

        if not venta:
            raise ValueError("Venta no encontrada")

        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("Venta no encontrada")

        return venta.serialize()

    @staticmethod
    def obtener_todas():
        estado_deleted = Status.query.filter_by(code='deleted').first()

        query = Venta.query
        if estado_deleted:
            query = query.filter(Venta.estado_id != estado_deleted.id)

        return [
            v.serialize()
            for v in query.order_by(Venta.fecha_venta.desc()).all()
        ]

    def actualizar(venta_id, data):
        venta = Venta.query.get(venta_id)

        if not venta:
            raise ValueError("Venta no encontrada")

        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("No se puede actualizar una venta eliminada")

        venta.descuento = data.get('descuento', venta.descuento)
        venta.total = data.get('total', venta.total)
        venta.forma_pago_id = data.get('forma_pago_id', venta.forma_pago_id)
        venta.estado_id = data.get('estado_id', venta.estado_id)
        venta.cliente_id = data.get('cliente_id', venta.cliente_id)

        db.session.commit()
        return venta.serialize()

    @staticmethod
    def eliminar_logico(venta_id):
        venta = Venta.query.get(venta_id)
        if not venta:
            raise ValueError("Venta no encontrada")

        estado_deleted = Status.query.filter_by(code='deleted').first()
        if not estado_deleted:
            raise ValueError("Estado 'deleted' no encontrado")

        venta.estado_id = estado_deleted.id
        db.session.commit()

        return {"message": "Venta eliminada correctamente"}

    @staticmethod
    def aplicar_pago_a_cuenta(cliente_id, monto_pagado):
        if monto_pagado <= 0:
            raise ValueError("El monto debe ser mayor a cero.")

        estado_en_cuenta = Status.query.filter_by(code='on_account').first()
        estado_pagado = Status.query.filter_by(code='paid').first()
        estado_deleted = Status.query.filter_by(code='deleted').first()

        if not estado_en_cuenta or not estado_pagado:
            raise ValueError("Estados necesarios no encontrados.")

        ventas = Venta.query.filter_by(
            cliente_id=cliente_id,
            estado_id=estado_en_cuenta.id
        ).filter(
            Venta.estado_id != estado_deleted.id
        ).order_by(Venta.fecha_venta).all()

        resultado = []

        for venta in ventas:
            pendiente = float(venta.total) - float(venta.pagado or 0)

            if pendiente <= 0:
                continue

            if monto_pagado >= pendiente:
                venta.pagado = venta.total
                venta.estado_id = estado_pagado.id
                venta.fecha_pago = datetime.now(timezone.utc)
                monto_pagado -= pendiente
            else:
                venta.pagado = (venta.pagado or 0) + monto_pagado
                monto_pagado = 0

            resultado.append(venta.serialize())
            if monto_pagado <= 0:
                break

        db.session.commit()
        return resultado

    @staticmethod
    def obtener_filtradas(estado_code=None, fecha_str=None, page=1, per_page=10, cliente_id=None, facturada=None,
                           sin_cliente=False, venta_id=None, total=None, forma_pago_id=None):
        query = Venta.query.join(Status, Venta.estado_id == Status.id)

        estado_deleted = Status.query.filter_by(code='deleted').first()

        if cliente_id:
            query = query.filter(Venta.cliente_id == cliente_id)
        elif sin_cliente:
            # Ventas de "mostrador" (consumidor final, sin cliente asociado).
            query = query.filter(Venta.cliente_id.is_(None))

        if venta_id:
            query = query.filter(Venta.id == venta_id)

        if total is not None:
            query = query.filter(Venta.total == total)

        if forma_pago_id is not None:
            query = query.filter(Venta.forma_pago_id == forma_pago_id)

        if facturada is not None:
            if facturada:
                query = query.filter(Venta.factura_id.isnot(None))
            else:
                query = query.filter(Venta.factura_id.is_(None))

        # 1️⃣ Manejo del estado
        if estado_code:
            estado = Status.query.filter_by(code=estado_code).first()
            if not estado:
                raise ValueError(f"Estado '{estado_code}' no encontrado")

            query = query.filter(Venta.estado_id == estado.id)
        else:
            # ⚠️ Si NO se filtra por estado → excluir eliminadas
            if estado_deleted:
                query = query.filter(Venta.estado_id != estado_deleted.id)

        # 2️⃣ Filtro por fecha
        if fecha_str:
            try:
                fecha = datetime.strptime(fecha_str, '%Y-%m-%d')
                fecha_fin = fecha + timedelta(days=1)

                query = query.filter(and_(
                    Venta.fecha_venta >= fecha,
                    Venta.fecha_venta < fecha_fin
                ))
            except ValueError:
                raise ValueError("Formato de fecha inválido. Use YYYY-MM-DD")

        paginado = query.order_by(Venta.fecha_venta.desc()).paginate(
            page=page,
            per_page=per_page,
            error_out=False
        )

        return {
            "data": [v.serialize() for v in paginado.items],
            "total_pages": paginado.pages,
            "current_page": paginado.page,
            "total_items": paginado.total
        }
    @staticmethod
    def cliente_tiene_venta_en_proceso(cliente_id: int) -> bool:
        estado = Status.query.filter(Status.code.ilike('in_progress')).first()
        if not estado:
            raise ValueError("Estado 'in_process' no encontrado")

        venta_en_proceso = (
            db.session.query(Venta)
            .filter(Venta.cliente_id == cliente_id, Venta.estado_id == estado.id)
            .first()
        )

        return venta_en_proceso is not None
    
    @staticmethod
    def actualizar_venta(venta_id: int, data: dict) -> Venta:
        venta = Venta.query.get_or_404(venta_id)

        # 🚫 Bloquear si está eliminada
        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("No se puede actualizar una venta eliminada")

        # =========================
        # 🔹 ACTUALIZAR CAMPOS
        # =========================
        cliente_anterior_id = venta.cliente_id
        venta.cliente_id = data.get('cliente_id', venta.cliente_id)

        # Si cambió el cliente, reasignarle (o borrarle) los movimientos y
        # pagos de ESTA venta puntual - mismo criterio que en
        # gestionar_edicion_venta, ver ese comentario para el detalle.
        if 'cliente_id' in data and venta.cliente_id != cliente_anterior_id:
            pagos_de_la_venta = Pago.query.filter_by(venta_id=venta.id).all()
            movimientos_de_la_venta = MovimientoCliente.query.filter_by(venta_id=venta.id).all()

            if venta.cliente_id:
                ids_pago_con_movimiento = {
                    m.pago_id for m in movimientos_de_la_venta
                    if m.tipo == TipoMovimientoCliente.PAGO and m.pago_id
                }
                for p in pagos_de_la_venta:
                    p.cliente_id = venta.cliente_id
                    if p.id not in ids_pago_con_movimiento:
                        db.session.add(MovimientoCliente(
                            cliente_id=venta.cliente_id,
                            tipo=TipoMovimientoCliente.PAGO,
                            monto=p.monto,
                            venta_id=venta.id,
                            pago=p,
                            observaciones=f"Pago venta #{venta.id} (generado al asignarle cliente)"
                        ))
                for m in movimientos_de_la_venta:
                    m.cliente_id = venta.cliente_id
            else:
                for p in pagos_de_la_venta:
                    p.cliente_id = None
                for m in movimientos_de_la_venta:
                    db.session.delete(m)

        venta.total = Decimal(data.get('total', venta.total))
        venta.descuento = Decimal(data.get('descuento', venta.descuento or 0))
        venta.forma_pago_id = data.get('forma_pago_id', venta.forma_pago_id)
        venta.observaciones = data.get('observaciones', getattr(venta, 'observaciones', None))

        if 'pagado' in data:
            venta.pagado = Decimal(data['pagado'] or 0)

        venta.actualizar_saldo()

        # 🔹 Estado
        if venta.saldo <= 0:
            estado_pagada = StatusService.get_status_by_code('charged')
            if estado_pagada:
                venta.estado_id = estado_pagada.id
            if not venta.fecha_pago:
                venta.fecha_pago = datetime.now(timezone.utc)

        # =========================
        # 🔹 DETALLES
        # =========================
        nuevos_detalles = data.get('detalles', [])
        existentes_map = {d.producto_id: d for d in venta.detalles}
        nuevos_ids = {d['producto_id'] for d in nuevos_detalles}

        for producto_id in list(existentes_map):
            if producto_id not in nuevos_ids:
                db.session.delete(existentes_map[producto_id])

        for d in nuevos_detalles:
            producto_id = d['producto_id']
            cantidad = d['cantidad']
            precio_unitario = Decimal(d['precio_unitario'])

            if producto_id in existentes_map:
                detalle = existentes_map[producto_id]
                detalle.cantidad = cantidad
                detalle.precio_unitario = precio_unitario
            else:
                producto = Producto.query.get(producto_id)
                if not producto:
                    raise ValueError(f"Producto {producto_id} no encontrado")

                precio_costo_unitario = (
                    Decimal(producto.precio_ars) / Decimal(producto.presentacion_cantidad)
                    if producto.es_fraccionable and producto.presentacion_cantidad
                    else Decimal(producto.precio_ars)
                )

                nuevo_detalle = DetalleVenta(
                    venta_id=venta.id,
                    producto_id=producto_id,
                    cantidad=cantidad,
                    precio_unitario=precio_unitario,
                    precio_costo=precio_costo_unitario
                )
                db.session.add(nuevo_detalle)

        # =========================
        # 🧠 MOVIMIENTO CLIENTE
        # =========================
        if venta.cliente_id:

            movimiento_base = MovimientoCliente.query.filter_by(
                venta_id=venta.id,
                tipo=TipoMovimientoCliente.VENTA
            ).first()

            nuevo_total = Decimal(venta.total or 0)
            nuevo_monto = -nuevo_total  # 🔥 CLAVE: SIEMPRE NEGATIVO

            if movimiento_base:
                monto_anterior = movimiento_base.monto

                movimiento_base.monto = nuevo_monto
                movimiento_base.observaciones = (
                    f"Actualizado de {monto_anterior} a {nuevo_monto}"
                )
            else:
                db.session.add(MovimientoCliente(
                    cliente_id=venta.cliente_id,
                    tipo=TipoMovimientoCliente.VENTA,
                    monto=nuevo_monto,  # 🔥 NEGATIVO
                    venta_id=venta.id,
                    observaciones="AUTO: reconstrucción de movimiento"
                ))

        db.session.commit()
        return venta


    @staticmethod
    def cobrar_venta(
        venta_id,
        pagos,
        persona_autorizada_id=None,
        observaciones=None,
        recargo_tarjeta=0,
        descuento_aplicado=0
    ):
        """
        pagos: lista de {"forma_pago_id": int, "monto": float}. Hasta hoy
        siempre tenia un solo elemento; ahora puede tener 2 (ej. una parte
        en efectivo y el resto por transferencia).
        """
        venta = Venta.query.get_or_404(venta_id)

        # 🚫 NO operar si está eliminada
        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("No se puede cobrar una venta eliminada")

        if not pagos:
            raise ValueError("Debe indicar al menos una forma de pago")
        if len(pagos) > 2:
            raise ValueError("Como mucho se puede dividir el cobro en 2 formas de pago")

        formas_pago = []
        for p in pagos:
            forma_pago = FormaPago.query.get_or_404(p['forma_pago_id'])
            formas_pago.append(forma_pago)

        es_cuenta_corriente = any(fp.nombre.lower() == 'cuenta corriente' for fp in formas_pago)
        if es_cuenta_corriente and len(pagos) > 1:
            raise ValueError("Cuenta corriente no se puede combinar con otra forma de pago")

        total_ajustado = Decimal(venta.total) * (
            Decimal("1") - Decimal(descuento_aplicado) / Decimal("100")
        )

        if es_cuenta_corriente:
            venta.pagado = Decimal("0")
            venta.fecha_pago = None
            estado_code = 'on_account'
        else:
            monto_total_pagos = sum(Decimal(str(p['monto'])) for p in pagos)
            if monto_total_pagos < total_ajustado:
                raise Exception("El monto abonado no cubre el total")

            venta.pagado = monto_total_pagos
            estado_code = 'charged'

        venta.actualizar_saldo()

        # La forma de pago "principal" de la venta (la columna vieja, que
        # sigue usando el resto del sistema) queda en la de mayor monto.
        pago_principal = max(pagos, key=lambda p: Decimal(str(p['monto'])))
        venta.forma_pago_id = pago_principal['forma_pago_id']

        if persona_autorizada_id:
            venta.persona_autorizada_id = persona_autorizada_id

        if observaciones is not None:
            venta.observaciones = observaciones

        venta.recargo_tarjeta = Decimal(recargo_tarjeta)
        venta.descuento = Decimal(descuento_aplicado)

        nuevo_estado = Status.query.filter_by(code=estado_code).first()
        if not nuevo_estado:
            raise Exception(f"Estado '{estado_code}' no encontrado")

        venta.estado_id = nuevo_estado.id

        # =========================
        # PAGO (SIEMPRE, salvo cuenta corriente)
        # =========================
        if not es_cuenta_corriente:
            for p in pagos:
                monto_pago = Decimal(str(p['monto']))
                pago = Pago(
                    cliente_id=venta.cliente_id,  # puede ser None ✔
                    venta_id=venta.id,
                    monto=monto_pago,
                    forma_pago_id=p['forma_pago_id'],
                    observaciones=observaciones or f"Pago venta #{venta.id}"
                )
                db.session.add(pago)

                # =========================
                # MOVIMIENTO (SOLO SI HAY CLIENTE)
                # =========================
                if venta.cliente_id:
                    db.session.add(MovimientoCliente(
                        cliente_id=venta.cliente_id,
                        tipo=TipoMovimientoCliente.PAGO,
                        monto=monto_pago,
                        venta_id=venta.id,
                        pago=pago,
                        observaciones=f"Pago venta #{venta.id}"
                    ))

        db.session.commit()
        return venta.serialize()
    
    @staticmethod
    def obtener_credito_disponible(cliente_id):
        creditos = db.session.query(
            func.coalesce(func.sum(MovimientoCliente.monto), 0)
        ).filter(
            MovimientoCliente.cliente_id == cliente_id,
            MovimientoCliente.tipo == TipoMovimientoCliente.CREDITO
        ).scalar()

        credito_usado = db.session.query(
            func.coalesce(func.sum(MovimientoCliente.monto), 0)
        ).filter(
            MovimientoCliente.cliente_id == cliente_id,
            MovimientoCliente.tipo == TipoMovimientoCliente.USO_CREDITO
        ).scalar()

        # credito_usado ya es negativo, por eso se suma
        return Decimal(creditos) + Decimal(credito_usado)
    
    
    # =========================================================================
# Agregar este import arriba de ventas_service.py, junto a los demás:
#   from app.models.cliente import Cliente
#   from app.models.usuario import Usuario   # ajustar el nombre si difiere
#
# Agregar este método DENTRO de la clase VentaService:
# =========================================================================

    @staticmethod
    def gestionar_devolucion(venta_id: int, data: dict) -> dict:
        """
        Devuelve parte o la totalidad de los productos de una venta.
        Si se devuelve todo, el total de la venta queda en 0.
    
        Si la venta ya tenía pago(s) registrado(s) (tabla `pagos`, vía el
        MovimientoCliente tipo PAGO ligado a esta venta) y el excedente generado
        por la devolución los cubre, se reducen o eliminan esos pagos para que
        reflejen la realidad (no se toca saldo_favor ni deuda del cliente).
    
        data esperado:
        {
            "usuario_id": 1,                      # opcional, solo para la nota
            "motivo": "Producto en mal estado",    # opcional
            "items": [
                {"producto_id": 10, "cantidad": 2}
            ]
        }
        """
        venta = Venta.query.get_or_404(venta_id)
    
        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("No se puede procesar una devolución de una venta eliminada")
    
        items = data.get('items') or []
        if not items:
            raise ValueError("Debe incluir al menos un item a devolver")
    
        motivo = data.get('motivo', '')
        usuario_id = data.get('usuario_id')
    
        detalles_map = {d.producto_id: d for d in venta.detalles}
    
        monto_devuelto_total = Decimal("0")
        resumen_items = []
    
        # =========================
        # 🔹 PROCESAR CADA ITEM DEVUELTO
        # =========================
        for item in items:
            producto_id = item.get('producto_id')
            cantidad_devuelta = Decimal(str(item.get('cantidad', 0)))
    
            if cantidad_devuelta <= 0:
                raise ValueError(f"Cantidad inválida para producto {producto_id}")
    
            detalle = detalles_map.get(producto_id)
            if not detalle:
                raise ValueError(f"El producto {producto_id} no pertenece a esta venta")
    
            if cantidad_devuelta > Decimal(str(detalle.cantidad)):
                raise ValueError(
                    f"No se puede devolver {cantidad_devuelta} de un producto "
                    f"del que solo se vendieron {detalle.cantidad}"
                )
    
            precio_unitario = Decimal(detalle.precio_unitario)
            monto_devuelto_total += cantidad_devuelta * precio_unitario
    
            nombre_producto = detalle.producto.nombre if detalle.producto else f"#{producto_id}"
            resumen_items.append(f"-{cantidad_devuelta} {nombre_producto}")
    
            # Reduce (o elimina) el detalle original
            nueva_cantidad = Decimal(str(detalle.cantidad)) - cantidad_devuelta
            if nueva_cantidad <= 0:
                db.session.delete(detalle)
            else:
                detalle.cantidad = nueva_cantidad
    
            # TODO: cuando esté funcionando el control de stock,
            # reponer acá: producto = Producto.query.get(producto_id); producto.disponibles += cantidad_devuelta
    
        # =========================
        # 🔹 RECALCULAR TOTAL DE LA VENTA
        # =========================
        nuevo_total = Decimal(venta.total) - monto_devuelto_total
        if nuevo_total < 0:
            nuevo_total = Decimal("0")
    
        venta.total = nuevo_total

        # 🔹 Si se devolvió todo, la venta queda anulada
        if nuevo_total == 0:
            estado_cancelado = Status.query.filter_by(code='cancelled').first()
            if estado_cancelado:
                venta.estado_id = estado_cancelado.id
        # =========================
        # 🔹 EXCEDENTE: si ya se había pagado más de lo que ahora corresponde,
        # ajustamos/eliminamos los Pago reales de esta venta
        # =========================
        diferencia = Decimal(venta.pagado or 0) - nuevo_total
    
        if diferencia > 0:
            monto_restante = diferencia

            if venta.cliente_id:
                # Cliente registrado: un mismo Pago puede haber cubierto varias ventas
                # (ej. registrar_pago_cliente). El MovimientoCliente(tipo=PAGO, venta_id=X)
                # nos dice cuánto de qué pago se aplicó específicamente a ESTA venta.
                movimientos_pago = MovimientoCliente.query.filter_by(
                    venta_id=venta.id,
                    tipo=TipoMovimientoCliente.PAGO
                ).order_by(MovimientoCliente.fecha.desc()).all()

                for mov_pago in movimientos_pago:
                    if monto_restante <= 0:
                        break

                    monto_aplicado_a_esta_venta = Decimal(mov_pago.monto)
                    pago = mov_pago.pago

                    reduccion = min(monto_restante, monto_aplicado_a_esta_venta)

                    # Reducimos lo que este pago había aplicado a ESTA venta puntual
                    nuevo_monto_mov = monto_aplicado_a_esta_venta - reduccion
                    if nuevo_monto_mov <= 0:
                        db.session.delete(mov_pago)
                    else:
                        mov_pago.monto = nuevo_monto_mov

                    # Reducimos el Pago real en la misma medida, sin importar
                    # si también cubrió otras ventas (no lo borramos si aún les queda)
                    if pago:
                        nuevo_monto_pago = Decimal(pago.monto) - reduccion
                        if nuevo_monto_pago <= 0:
                            db.session.delete(pago)
                        else:
                            pago.monto = nuevo_monto_pago

                    monto_restante -= reduccion

            else:
                # Cliente desconocido: el Pago está 1 a 1 con la venta (vía venta_id directo,
                # cargado en cobrar_venta), no hay reparto posible.
                pagos_venta = Pago.query.filter_by(venta_id=venta.id).order_by(Pago.fecha.desc()).all()

                for pago in pagos_venta:
                    if monto_restante <= 0:
                        break

                    monto_pago_actual = Decimal(pago.monto)

                    if monto_restante >= monto_pago_actual:
                        monto_restante -= monto_pago_actual
                        db.session.delete(pago)
                    else:
                        pago.monto = monto_pago_actual - monto_restante
                        monto_restante = Decimal("0")

            venta.pagado = nuevo_total
    
        # =========================
        # 🔹 ACTUALIZAR MOVIMIENTO DE VENTA (mismo patrón que actualizar_venta)
        # =========================
        if venta.cliente_id:
            movimiento_venta = MovimientoCliente.query.filter_by(
                venta_id=venta.id,
                tipo=TipoMovimientoCliente.VENTA
            ).first()
    
            nuevo_monto = -nuevo_total
    
            if movimiento_venta:
                movimiento_venta.monto = nuevo_monto
                movimiento_venta.observaciones = f"Actualizado por devolución (venta #{venta.id})"
            else:
                db.session.add(MovimientoCliente(
                    cliente_id=venta.cliente_id,
                    tipo=TipoMovimientoCliente.VENTA,
                    monto=nuevo_monto,
                    venta_id=venta.id,
                    observaciones="AUTO: reconstrucción de movimiento por devolución"
                ))
    
        # =========================
        # 🔹 NOTA EN OBSERVACIONES (rastro liviano, sin tabla nueva)
        # =========================
        usuario_nombre = None
        if usuario_id:
            usuario = Usuario.query.get(usuario_id)
            usuario_nombre = usuario.nombre if usuario else None
    
        fecha_str = datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')
        nota = f"[Devolución {fecha_str}"
        if usuario_nombre:
            nota += f" - {usuario_nombre}"
        nota += f"] {', '.join(resumen_items)}"
        if motivo:
            nota += f". Motivo: {motivo}"
        if diferencia > 0:
            nota += f". Excedente ${diferencia} ajustado en los pagos de la venta"
    
        venta.observaciones = f"{venta.observaciones}\n{nota}" if venta.observaciones else nota
    
        db.session.commit()
        return venta.serialize()
    
    @staticmethod
    def _ajustar_pago_existente(venta, delta: Decimal) -> Decimal:
        """
        Sube o baja el monto ya cobrado de una venta, modificando el/los Pago(s)
        REALES existentes (nunca crea uno nuevo). delta > 0 sube el monto
        pagado, delta < 0 lo baja (puede llegar a eliminar algún Pago si llega
        a cero). Si la venta se cobró dividida en más de una forma de pago,
        el delta se reparte proporcionalmente entre todas, para no cargarle
        el ajuste entero a una sola forma.

        Si hay cliente, busca los Pago vía los MovimientoCliente(tipo=PAGO,
        venta_id=X) de esta venta puntual — esto funciona tanto si el pago es
        exclusivo de esta venta como si viene repartido entre varias (el monto
        del movimiento siempre refleja la porción de ESTA venta).
        Si no hay cliente, busca los Pago directo por Pago.venta_id.

        Devuelve el delta que no se pudo aplicar (0 si se aplicó completo;
        por ejemplo, si no hay ningún Pago registrado para ajustar).
        """
        if delta == 0:
            return Decimal("0")

        if venta.cliente_id:
            movimientos = MovimientoCliente.query.filter_by(
                venta_id=venta.id,
                tipo=TipoMovimientoCliente.PAGO
            ).order_by(MovimientoCliente.fecha.asc()).all()
            items = [(m.pago, m) for m in movimientos if m.pago]
        else:
            pagos = Pago.query.filter_by(venta_id=venta.id).order_by(Pago.fecha.asc()).all()
            items = [(p, None) for p in pagos]

        if not items:
            return delta  # no hay nada que ajustar, queda sin aplicar

        monto_total_actual = sum(Decimal(pago.monto) for pago, _ in items)
        if monto_total_actual <= 0:
            return delta

        # Reparto proporcional: cada pago se lleva una porcion del delta segun
        # cuanto representa sobre el total ya cobrado. El ultimo se lleva lo
        # que sobre, para no perder centavos por el redondeo de los anteriores.
        restante = delta
        sobra_total = Decimal("0")
        for i, (pago, mov_pago) in enumerate(items):
            if i == len(items) - 1:
                delta_pago = restante
            else:
                proporcion = Decimal(pago.monto) / monto_total_actual
                delta_pago = (delta * proporcion).quantize(Decimal("0.01"))
                restante -= delta_pago

            nuevo_monto_pago = Decimal(pago.monto) + delta_pago

            if nuevo_monto_pago <= 0:
                sobra_total += -nuevo_monto_pago
                db.session.delete(pago)
                if mov_pago:
                    db.session.delete(mov_pago)
                continue

            pago.monto = nuevo_monto_pago
            if mov_pago:
                nuevo_monto_mov = Decimal(mov_pago.monto) + delta_pago
                mov_pago.monto = nuevo_monto_mov if nuevo_monto_mov > 0 else Decimal("0")

        return sobra_total
 
 
    @staticmethod
    def gestionar_edicion_venta(venta_id: int, data: dict) -> dict:
        """
        Corrige una venta ya cobrada: productos/cantidades/precios, forma de pago,
        descuento y/o cliente. El total se recalcula siempre desde los detalles.
        El Pago real ya existente se ajusta (sube o baja) para que 'pagado'
        quede sincronizado con el nuevo total — nunca se crea un Pago nuevo,
        salvo la única excepción de que la venta pase de 'cuenta corriente' a
        tener un pago real por primera vez (ahí no hay nada previo que ajustar).
    
        data esperado (todos los campos son opcionales salvo que quieras
        tocar ese aspecto puntual):
        {
            "cliente_id": 5,
            "forma_pago_id": 2,
            "descuento": 10,                       # porcentaje
            "observaciones": "...",
            "persona_autorizada_id": 3,             # o None
            "motivo": "Se cargó mal la cantidad",  # para la nota
            "usuario_id": 1,                        # para la nota
            "detalles": [
                {"producto_id": 10, "cantidad": 3, "precio_unitario": 1500}
            ]
        }
        """
        venta = Venta.query.get_or_404(venta_id)
    
        if venta.estado and venta.estado.code == 'deleted':
            raise ValueError("No se puede editar una venta eliminada")
    
        forma_pago_anterior = venta.forma_pago
        era_cuenta_corriente = bool(
            forma_pago_anterior and forma_pago_anterior.nombre.lower() == 'cuenta corriente'
        )
        cliente_anterior_id = venta.cliente_id

        # =========================
        # 🔹 CAMPOS SIMPLES
        # =========================
        if 'cliente_id' in data:
            venta.cliente_id = data['cliente_id']

        # =========================
        # 🔹 REASIGNAR (O BORRAR) LOS MOVIMIENTOS/PAGOS DE ESTA VENTA SI
        # CAMBIÓ EL CLIENTE
        # =========================
        # Solo toca lo que pertenece a ESTA venta puntual (venta_id=venta.id),
        # nunca otros movimientos del cliente anterior ni su saldo_favor.
        if 'cliente_id' in data and venta.cliente_id != cliente_anterior_id:
            pagos_de_la_venta = Pago.query.filter_by(venta_id=venta.id).all()
            movimientos_de_la_venta = MovimientoCliente.query.filter_by(venta_id=venta.id).all()

            if venta.cliente_id:
                # Se asignó/cambió el cliente: todo lo de esta venta pasa a
                # ser suyo. Si algún pago ya cobrado nunca tuvo su movimiento
                # (se cobró sin cliente en su momento), se genera ahora para
                # que quede reflejado en su cuenta.
                ids_pago_con_movimiento = {
                    m.pago_id for m in movimientos_de_la_venta
                    if m.tipo == TipoMovimientoCliente.PAGO and m.pago_id
                }
                for p in pagos_de_la_venta:
                    p.cliente_id = venta.cliente_id
                    if p.id not in ids_pago_con_movimiento:
                        db.session.add(MovimientoCliente(
                            cliente_id=venta.cliente_id,
                            tipo=TipoMovimientoCliente.PAGO,
                            monto=p.monto,
                            venta_id=venta.id,
                            pago=p,
                            observaciones=f"Pago venta #{venta.id} (generado al asignarle cliente)"
                        ))
                for m in movimientos_de_la_venta:
                    m.cliente_id = venta.cliente_id
            else:
                # Se le quitó el cliente: un MovimientoCliente no puede
                # existir sin cliente (cliente_id no admite NULL), así que
                # se borran en vez de dejarlos pegados al cliente anterior.
                # El Pago en sí (el cobro real) se conserva, solo se
                # desvincula del cliente.
                for p in pagos_de_la_venta:
                    p.cliente_id = None
                for m in movimientos_de_la_venta:
                    db.session.delete(m)

        if 'forma_pago_id' in data:
            venta.forma_pago_id = data['forma_pago_id']
    
        if 'descuento' in data:
            venta.descuento = Decimal(str(data['descuento']))
    
        if 'observaciones' in data:
            venta.observaciones = data['observaciones']

        if 'persona_autorizada_id' in data:
            venta.persona_autorizada_id = data['persona_autorizada_id']

        forma_pago_nueva = FormaPago.query.get(venta.forma_pago_id) if venta.forma_pago_id else None
        es_cuenta_corriente = bool(forma_pago_nueva and forma_pago_nueva.nombre.lower() == 'cuenta corriente')
    
        # =========================
        # 🔹 DETALLES (reemplazo completo, mismo patrón que actualizar_venta)
        # =========================
        nuevos_detalles = data.get('detalles')
        if nuevos_detalles is not None:
            if not nuevos_detalles:
                raise ValueError("La venta debe tener al menos un producto")
    
            existentes_map = {d.producto_id: d for d in venta.detalles}
            nuevos_ids = {d['producto_id'] for d in nuevos_detalles}
    
            for producto_id in list(existentes_map):
                if producto_id not in nuevos_ids:
                    db.session.delete(existentes_map[producto_id])
    
            for d in nuevos_detalles:
                producto_id = d['producto_id']
                cantidad = Decimal(str(d['cantidad']))
                precio_unitario = Decimal(str(d['precio_unitario']))
    
                if cantidad <= 0:
                    raise ValueError(f"Cantidad inválida para producto {producto_id}")
    
                if producto_id in existentes_map:
                    detalle = existentes_map[producto_id]
                    detalle.cantidad = cantidad
                    detalle.precio_unitario = precio_unitario
                else:
                    producto = Producto.query.get(producto_id)
                    if not producto:
                        raise ValueError(f"Producto {producto_id} no encontrado")
    
                    precio_costo_unitario = (
                        Decimal(producto.precio_ars) / Decimal(producto.presentacion_cantidad)
                        if producto.es_fraccionable and producto.presentacion_cantidad
                        else Decimal(producto.precio_ars)
                    )
    
                    porcentaje = None
                    if precio_costo_unitario > 0:
                        porcentaje = float(
                            ((precio_unitario - precio_costo_unitario) / precio_costo_unitario) * 100
                        )
    
                    db.session.add(DetalleVenta(
                        venta_id=venta.id,
                        producto_id=producto_id,
                        cantidad=cantidad,
                        precio_unitario=precio_unitario,
                        precio_costo=precio_costo_unitario,
                        porcentaje_ganancia_aplicado=porcentaje
                    ))
    
            db.session.flush()  # asegura que los INSERT/DELETE de detalles ya impactaron en la base
    
        # =========================
        # 🔹 RECALCULAR TOTAL DESDE LOS DETALLES (fuente de verdad)
        # =========================
        # OJO: no usamos venta.detalles acá porque esa colección puede haber quedado
        # cacheada en memoria desde antes de agregar/borrar detalles en este mismo
        # request (SQLAlchemy no la refresca sola con flush()). Consultamos directo.
        detalles_actuales = DetalleVenta.query.filter_by(venta_id=venta.id).all()
    
        total_bruto = sum(
            (Decimal(d.cantidad) * Decimal(d.precio_unitario) for d in detalles_actuales),
            Decimal("0")
        )
        venta.total = total_bruto
    
        total_ajustado = total_bruto * (Decimal("1") - Decimal(venta.descuento or 0) / Decimal("100"))
    
        pagado_anterior = Decimal(venta.pagado or 0)
        sin_aplicar = Decimal("0")
    
        # =========================
        # 🔹 AJUSTAR EL PAGO SEGÚN CORRESPONDA
        # =========================
        if es_cuenta_corriente:
            # Sin pago real. Si antes tenía uno (se cambió la forma de pago a
            # cuenta corriente), lo devolvemos a $0 tocando el Pago real.
            if pagado_anterior > 0:
                VentaService._ajustar_pago_existente(venta, -pagado_anterior)
            venta.pagado = Decimal("0")
            venta.fecha_pago = None
    
        else:
            if era_cuenta_corriente and pagado_anterior == 0:
                # Única excepción: pasa de cuenta corriente a cobrada por primera
                # vez. No hay Pago previo que ajustar, hay que crear el primero.
                pago_nuevo = Pago(
                    cliente_id=venta.cliente_id,
                    venta_id=venta.id,
                    monto=total_ajustado,
                    forma_pago_id=venta.forma_pago_id,
                    observaciones=f"Pago venta #{venta.id} (generado al corregir la venta)"
                )
                db.session.add(pago_nuevo)
    
                if venta.cliente_id:
                    db.session.add(MovimientoCliente(
                        cliente_id=venta.cliente_id,
                        tipo=TipoMovimientoCliente.PAGO,
                        monto=total_ajustado,
                        venta_id=venta.id,
                        pago=pago_nuevo,
                        observaciones=f"Pago venta #{venta.id} (generado al corregir la venta)"
                    ))
            else:
                delta = total_ajustado - pagado_anterior
                sin_aplicar = VentaService._ajustar_pago_existente(venta, delta)
    
            venta.pagado = total_ajustado - sin_aplicar
            if not venta.fecha_pago:
                venta.fecha_pago = datetime.now(timezone.utc)
    
        venta.actualizar_saldo()
    
        # =========================
        # 🔹 MOVIMIENTO DE VENTA (deuda del cliente)
        # =========================
        if venta.cliente_id:
            movimiento_venta = MovimientoCliente.query.filter_by(
                venta_id=venta.id,
                tipo=TipoMovimientoCliente.VENTA
            ).first()
    
            nuevo_monto = -venta.total
    
            if movimiento_venta:
                movimiento_venta.monto = nuevo_monto
                movimiento_venta.observaciones = f"Actualizado por corrección de venta #{venta.id}"
            else:
                db.session.add(MovimientoCliente(
                    cliente_id=venta.cliente_id,
                    tipo=TipoMovimientoCliente.VENTA,
                    monto=nuevo_monto,
                    venta_id=venta.id,
                    observaciones="AUTO: reconstrucción de movimiento por corrección"
                ))
    
        # =========================
        # 🔹 NOTA EN OBSERVACIONES
        # =========================
        usuario_id = data.get('usuario_id')
        motivo = data.get('motivo')
        usuario_nombre = None
        if usuario_id:
            usuario = Usuario.query.get(usuario_id)
            usuario_nombre = usuario.nombre if usuario else None
    
        fecha_str = datetime.now(timezone.utc).strftime('%d/%m/%Y %H:%M')
        nota = f"[Corrección {fecha_str}"
        if usuario_nombre:
            nota += f" - {usuario_nombre}"
        nota += "]"
        if motivo:
            nota += f" {motivo}"
        if sin_aplicar > 0:
            nota += f". No se pudo ajustar ${sin_aplicar} en pagos (sin registro asociado), revisar a mano."
    
        venta.observaciones = f"{venta.observaciones}\n{nota}" if venta.observaciones else nota
    
        db.session.commit()
        return venta.serialize()
