from puertos import PuertoProcesarAvisos


class TrabajadorNotificaciones(PuertoProcesarAvisos):
    def __init__(self, repo, cola, notificadores):
        self.repo, self.cola, self.notificadores = repo, cola, notificadores

    def procesar(self):
        with self.repo.transaccion() as e:
            m = self.cola.recibir(e, 'avisos')
            if not m:
                return 'VACIA'
            b = m['cuerpo']
            print('  10a. Trabajador intenta entrega; ACK solo tras exito o DLQ')
            try:
                exito = self.notificadores[b['sede']].notificar(b['destinatario'], b['mensaje'], m['id'])
            except Exception:
                exito = False
            if exito:
                self.cola.confirmar(e, 'avisos', m['id'])
                return 'ENTREGADO + ACK'
            return self.cola.fallar(e, 'avisos', m['id'])


class ConsumidorPagos:
    def __init__(self, repo, cola, pagos):
        self.repo, self.cola, self.pagos = repo, cola, pagos
    def procesar(self):
        with self.repo.transaccion() as e:
            m = self.cola.recibir(e, 'pagos')
            if not m:
                return 'VACIA'
            try:
                b = m['cuerpo']
                print('  10b. Consumidor de Pagos procesa resultado de cancelacion')
                resultado = self.pagos.resolver_garantia(b['reserva_id'], b['resultado'])
                self.cola.confirmar(e, 'pagos', m['id'])
                return resultado + ' + ACK'
            except (ConnectionError, TimeoutError):
                return self.cola.fallar(e, 'pagos', m['id'])
