from puertos import PuertoPagos
from dominio.pagos import Dinero


class AdaptadorPagosLocal(PuertoPagos):
    def __init__(self, pagos):
        self.pagos = pagos
    def cobrar(self, reserva_id, titular_id, centavos, clave):
        return self.pagos.cobrar(reserva_id, titular_id, Dinero(centavos), 'interno:' + clave)

    def compensar_cobro(self, reserva_id):
        return self.pagos.compensar_cobro(reserva_id)
