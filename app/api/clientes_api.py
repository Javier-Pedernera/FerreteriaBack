from datetime import datetime
from flask import Blueprint, jsonify, request
from zeep.exceptions import Fault
from app import db
from app.models.cliente import Cliente
from app.services.cliente_service import ClienteService
from app.services.pago_service import PagoService
from app.services.resumen_cuenta_corriente import ResumenCuentaCorrienteService
from app.services.empresa_fiscal_service import EmpresaFiscalService
from app.services.arca_service import ArcaService

clientes_bp = Blueprint('clientes_api', __name__)

@clientes_bp.route('/', methods=['GET'])
def listar_clientes():
    clientes = ClienteService.get_all_clientes()
    return jsonify([c.serialize() for c in clientes]), 200

@clientes_bp.route('/<int:cliente_id>', methods=['GET'])
def obtener_cliente(cliente_id):
    cliente = ClienteService.get_cliente_by_id(cliente_id)
    if not cliente:
        return jsonify({'error': 'Cliente no encontrado'}), 404
    return jsonify(cliente.serialize()), 200

@clientes_bp.route('/', methods=['POST'])
def crear_cliente():
    data = request.json
    cliente = ClienteService.create_cliente(data)
    return jsonify(cliente.serialize()), 201

@clientes_bp.route('/consultar-cuit/<cuit>', methods=['GET'])
def consultar_cuit(cuit):
    cuit_limpio = cuit.replace('-', '').replace(' ', '')
    if not cuit_limpio.isdigit() or len(cuit_limpio) != 11:
        return jsonify({"error": "El CUIT debe tener 11 dígitos"}), 400

    try:
        empresa = EmpresaFiscalService.get_empresa_activa()
        resultado = ArcaService(empresa).consultar_padron(cuit_limpio)
    except Fault as e:
        mensaje = str(e)
        if 'no autorizado' in mensaje.lower():
            mensaje = (
                "El certificado de ARCA no tiene habilitado el servicio de "
                "Consulta de Padrón (hay que adherirlo en el Administrador "
                "de Relaciones de Clave Fiscal, además de WSFE)."
            )
        return jsonify({"encontrado": False, "error": mensaje}), 200
    except Exception as e:
        return jsonify({"encontrado": False, "error": str(e)}), 200

    return jsonify(resultado), 200

@clientes_bp.route('/<int:cliente_id>', methods=['PUT'])
def actualizar_cliente(cliente_id):
    data = request.json
    cliente = ClienteService.update_cliente(cliente_id, data)
    if not cliente:
        return jsonify({'error': 'Cliente no encontrado'}), 404
    return jsonify(cliente.serialize()), 200

@clientes_bp.route('/<int:cliente_id>/deuda', methods=['GET'])
def cliente_deuda(cliente_id):
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")

    try:
        data = ClienteService.get_cliente_con_deuda(
            cliente_id=cliente_id,
            desde=desde,
            hasta=hasta
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    if not data:
        return jsonify({"error": "Cliente no encontrado"}), 404

    return jsonify(data), 200

@clientes_bp.route('/<int:cliente_id>/pagos', methods=['POST'])
def registrar_pago(cliente_id):
    data = request.json
    monto = data.get('monto')
    forma_pago_id = data.get('forma_pago_id')
    observaciones = data.get('observaciones')
    usar_saldo_favor = data.get('usar_saldo_favor', False)
    fecha_pago_raw = data.get('fecha_pago')

    if monto is None:
        return jsonify({"error": "El monto es obligatorio"}), 400

    fecha_pago = None
    if fecha_pago_raw:
        try:
            fecha_pago = datetime.strptime(fecha_pago_raw, "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "fecha_pago debe tener el formato YYYY-MM-DD"}), 400

    # Registrar el pago usando el servicio
    pago, restante = PagoService.registrar_pago_cliente(
        cliente_id=cliente_id,
        monto=monto,
        forma_pago_id=forma_pago_id,
        observaciones=observaciones,
        fecha_pago=fecha_pago,
        # usar_saldo_favor=usar_saldo_favor
    )

    cliente = Cliente.query.get(cliente_id)

    # Serializar el pago
    pago_serializado = {
        "id": pago.id,
        "cliente_id": pago.cliente_id,
        "monto": float(pago.monto),
        "forma_pago_id": pago.forma_pago_id,
        "observaciones": pago.observaciones,
        "fecha": pago.fecha.isoformat() if pago.fecha else None
    }

    return jsonify({
        "pago": pago_serializado,
        "restante": float(restante),
        "saldo_favor": float(cliente.saldo_favor or 0)
    }), 200
    
@clientes_bp.route('/<int:cliente_id>/resumen', methods=['GET'])
def cliente_resumen(cliente_id):
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")

    try:
        data = ClienteService.get_resumen_cuenta_corriente(
            cliente_id=cliente_id,
            desde=desde,
            hasta=hasta
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    if not data:
        return jsonify({"error": "Cliente no encontrado"}), 404

    return jsonify(data), 200

# @clientes_bp.route('/<int:cliente_id>/resumen_para_cliente', methods=['GET'])
# def resumen_para_cliente(cliente_id):
#     data = ClienteService.get_resumen_para_cliente(cliente_id)

#     if not data:
#         return jsonify({"error": "Cliente no encontrado"}), 404

#     return jsonify(data), 200

@clientes_bp.route('/<int:cliente_id>/resumen_para_cliente', methods=['GET'])
def resumen_para_cliente(cliente_id):
    desde = request.args.get("desde")
    hasta = request.args.get("hasta")
    solo_cc = request.args.get("solo_cuenta_corriente", "false").lower() == "true"

    if not desde or not hasta:
        return jsonify({
            "error": "Los parámetros 'desde' y 'hasta' son obligatorios (YYYY-MM-DD)"
        }), 400

    try:
        data = ResumenCuentaCorrienteService.get_resumen_para_cliente(
            cliente_id=cliente_id,
            desde=desde,
            hasta=hasta,
            solo_cuenta_corriente=solo_cc
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    if not data:
        return jsonify({"error": "Cliente no encontrado"}), 404

    return jsonify(data), 200

@clientes_bp.route('/<int:cliente_id>/movimientos/ajuste', methods=['POST'])
def crear_ajuste_migracion(cliente_id):
    data = request.get_json()

    if not data:
        return jsonify({"error": "Body requerido"}), 400

    diferencia = data.get("diferencia")
    # El frontend manda "legacy"/"movimientos" (ver crearMovimientoAjuste en
    # clienteService.ts), no "deuda_legacy"/"deuda_movimientos" - quedaban
    # siempre en None y la observacion del ajuste no reflejaba los numeros
    # reales. Solo afecta el texto que se guarda, no el calculo.
    deuda_legacy = data.get("legacy")
    deuda_movimientos = data.get("movimientos")
    saldo_favor = data.get("saldo_favor")

    if diferencia is None:
        return jsonify({"error": "diferencia es obligatoria"}), 400

    try:
        movimiento = ClienteService.crear_ajuste(
            cliente_id=cliente_id,
            diferencia=float(diferencia),
            deuda_legacy=deuda_legacy,
            deuda_movimientos=deuda_movimientos,
            saldo_favor=saldo_favor
        )

        return jsonify(movimiento), 200

    except Exception as e:
        return jsonify({"error": str(e)}), 400
    
@clientes_bp.route('/<int:cliente_id>/migrar-saldo', methods=['POST'])
def migrar_saldo(cliente_id):
    try:
        result = ClienteService.migrar_saldo_a_movimientos(cliente_id)
        return jsonify(result), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 400