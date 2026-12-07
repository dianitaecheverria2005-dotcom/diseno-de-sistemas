from dominio.pagos import GarantiaDeReserva, Dinero
from dominio.configuracion import Configuracion
from dominio.errores import ErrorDominio
from puertos import PuertoCobros, PuertoResultadoCancelacion
from casos_de_uso.idempotencia import firma_cuerpo, registrar, guardar


class CasosDeUsoPagos(PuertoCobros, PuertoResultadoCancelacion):
    def __init__(self, repositorio, pasarela):
        self.repositorio, self.pasarela = repositorio, pasarela

    def cobrar_solicitud(self, actor_id, clave, cuerpo):
        """Registra incluso solicitudes inválidas con una clave válida."""
        llave = 'cliente:' + clave
        firma = firma_cuerpo(actor_id, cuerpo)
        with self.repositorio.operacion():
            anterior = registrar(self.repositorio, llave, firma)
            if anterior is not None:
                codigo, respuesta = anterior
                return codigo, respuesta
            try:
                if set(cuerpo) != {'reserva_id', 'titular_id', 'centavos'} or cuerpo['titular_id'] != actor_id:
                    raise ErrorDominio('Cuerpo de pago o titular invalido', 422)
                if not isinstance(cuerpo['reserva_id'], str) or not cuerpo['reserva_id']:
                    raise ErrorDominio('Identificador de reserva invalido', 422)
                monto = Dinero(cuerpo['centavos'])
                resultado = (201, self.cobrar(cuerpo['reserva_id'], actor_id, monto, 'cliente-cargo:' + clave))
            except ErrorDominio as error:
                resultado = (error.codigo, {'error': str(error)})
            except (ValueError, TypeError, KeyError) as error:
                resultado = (422, {'error': str(error)})
            if resultado[0] < 500:
                with self.repositorio.transaccion() as e:
                    guardar(e, llave, firma, resultado)
            return resultado

    def cobrar(self, reserva_id, titular_id, monto, clave):
        # Registro pendiente confirmado antes de invocar la pasarela.
        cuerpo = (reserva_id, titular_id, monto)
        with self.repositorio.operacion():
            anterior = registrar(self.repositorio, clave, cuerpo)
            if anterior is not None:
                return anterior
            if monto != Dinero(Configuracion().garantia_centavos):
                raise ErrorDominio('Monto de garantia invalido', 422)
            with self.repositorio.transaccion() as e:
                garantia = e['garantias'].get(reserva_id)
                if garantia is None:
                    garantia = GarantiaDeReserva('g-' + reserva_id, reserva_id, titular_id, monto)
                    e['garantias'][reserva_id] = garantia
                elif (garantia.titular_id, garantia.monto) != (titular_id, monto):
                    raise ErrorDominio('Garantia incompatible', 422)
                pendiente = garantia.estado == 'PENDIENTE'
                if garantia.estado not in ('PENDIENTE', 'COBRADA'):
                    raise ErrorDominio('Garantia ya resuelta', 409)
            if pendiente:
                for intento in range(3):
                    try:
                        self.pasarela.cobrar('cargo:' + reserva_id, titular_id, monto)
                        break
                    except (TimeoutError, ConnectionError):
                        print(f'  Pago: respuesta no confirmada, intento {intento + 1}/3')
                else:
                    raise ErrorDominio('Cobro sin confirmar; reintentar misma clave', 503)
            with self.repositorio.transaccion() as e:
                garantia = e['garantias'][reserva_id]
                garantia.cobrar()
                respuesta = {'id': garantia.id, 'reserva_id': reserva_id, 'estado': garantia.estado, 'centavos': monto.centavos}
                guardar(e, clave, cuerpo, respuesta)
                return respuesta

    def compensar_cobro(self, reserva_id):
        """Una creación fallida no es una cancelación de una reserva confirmada.
        Consulta el cargo original; nunca crea un cargo para compensarlo.
        """
        with self.repositorio.operacion():
            with self.repositorio.transaccion() as e:
                g = e['garantias'].get(reserva_id)
                if g is None or g.estado in ('REEMBOLSADA', 'RETENIDA'):
                    return
                if g.estado == 'PENDIENTE':
                    if self.pasarela.consultar_cargo('cargo:' + reserva_id) is None:
                        # No se materializó un cobro; no hay dinero que devolver.
                        del e['garantias'][reserva_id]
                        return
                    g.cobrar()
                self.pasarela.reembolsar('reembolso:' + reserva_id, g.monto)
                g.reembolsar()
                print('  Compensacion: cargo de creacion fallida reembolsado')

    def resolver_garantia(self, reserva_id, resultado):
        with self.repositorio.transaccion() as e:
            garantia = e['garantias'].get(reserva_id)
            if garantia is None:
                return 'SIN_GARANTIA'
            if garantia.estado == 'COBRADA':
                if resultado in ('CANCELADA', 'ANULADA'):
                    self.pasarela.reembolsar('reembolso:' + reserva_id, garantia.monto)
                    garantia.reembolsar()
                elif resultado == 'NO_SHOW':
                    garantia.retener()
            print(f'  10b. Pagos: {reserva_id} -> {garantia.estado}')
            return garantia.estado

    def consultar(self, reserva_id, actor_id):
        with self.repositorio.transaccion() as e:
            g = e['garantias'].get(reserva_id)
            if not g:
                raise ErrorDominio('Garantia inexistente', 404)
            if actor_id != g.titular_id and actor_id != 'admin':
                raise ErrorDominio('Garantia ajena', 403)
            return {'reserva_id': reserva_id, 'estado': g.estado, 'centavos': g.monto.centavos}

