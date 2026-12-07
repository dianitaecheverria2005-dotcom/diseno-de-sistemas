"""Contratos internos de la aplicación (puertos de entrada y salida)."""
class PuertoRepositorioReservas:
    def transaccion(self):
        raise NotImplementedError
    def operacion(self):
        raise NotImplementedError
    def hay_eventos(self):
        raise NotImplementedError
    def consultar_disponibilidad(self, estado, recurso, franja):
        raise NotImplementedError


class PuertoReloj:
    def ahora(self):
        raise NotImplementedError


class PuertoNotificador:
    def notificar(self, destinatario_id, mensaje):
        raise NotImplementedError


class PuertoPasarelaPagos:
    def consultar_cargo(self, clave):
        raise NotImplementedError
    def cobrar(self, clave, titular_id, monto):
        raise NotImplementedError
    def reembolsar(self, clave, monto):
        raise NotImplementedError


class PuertoRepositorioPagos:
    def operacion(self):
        raise NotImplementedError
    def transaccion(self):
        raise NotImplementedError


class PuertoPagos:
    def compensar_cobro(self, reserva_id):
        raise NotImplementedError
    def cobrar(self, reserva_id, titular_id, centavos, clave):
        raise NotImplementedError


class PuertoCache:
    def limpiar(self):
        raise NotImplementedError
    def obtener(self, clave, ahora):
        raise NotImplementedError
    def guardar(self, clave, resultado, ahora):
        raise NotImplementedError
    def al_ocuparse(self, recurso_id, franja, oferta_id):
        raise NotImplementedError
    def al_liberarse(self, recurso_id, franja):
        raise NotImplementedError


class PuertoCola:
    def publicar(self, estado, canal, cuerpo):
        raise NotImplementedError
    def recibir(self, estado, canal):
        raise NotImplementedError
    def confirmar(self, estado, canal, mensaje_id):
        raise NotImplementedError
    def fallar(self, estado, canal, mensaje_id):
        raise NotImplementedError


class PuertoReservas:
    def operacion(self):
        raise NotImplementedError
    def crear_idempotente(self, actor_id, clave, cuerpo, solicitud, error=None):
        raise NotImplementedError
    def reservar(self, solicitud):
        raise NotImplementedError
    def cancelar(self, reserva_id, actor_id, motivo=None):
        raise NotImplementedError


class PuertoCobros:
    def cobrar_solicitud(self, actor_id, clave, cuerpo):
        raise NotImplementedError
    def cobrar(self, reserva_id, titular_id, monto, clave):
        raise NotImplementedError


class PuertoResultadoCancelacion:
    def resolver_garantia(self, reserva_id, resultado):
        raise NotImplementedError


class PuertoProcesarAvisos:
    def procesar(self):
        raise NotImplementedError


class PuertoVencimientos:
    def revisar_vencidas(self):
        raise NotImplementedError
