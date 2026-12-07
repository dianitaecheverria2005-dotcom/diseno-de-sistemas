from copy import deepcopy
from datetime import timedelta, time
from threading import RLock
from uuid import uuid4
from dominio.reservas import ValidadorHorario, ObservadorDeReservas
from puertos import PuertoReloj, PuertoNotificador, PuertoPasarelaPagos, PuertoCache, PuertoCola


class RelojSimulado(PuertoReloj):
    def __init__(self, ahora):
        self._ahora = ahora
    def ahora(self):
        return self._ahora
    def avanzar(self, minutos):
        if type(minutos) is not int or minutos < 0:
            raise ValueError('Minutos invalidos')
        self._ahora += timedelta(minutes=minutos)
    def fijar(self, ahora):
        self._ahora = ahora


class CacheDeDisponibilidad(PuertoCache, ObservadorDeReservas):
    def __init__(self, ttl=30):
        self.ttl = ttl
        self._datos = {}
        self.aciertos = self.fallos = 0
        self.disponible = True

    def obtener(self, clave, ahora):
        dato = self._datos.get(clave) if self.disponible else None
        if dato and ahora < dato[1]:
            self.aciertos += 1
            return deepcopy(dato[0])
        self.fallos += 1
        self._datos.pop(clave, None)
        return None

    def guardar(self, clave, resultado, ahora):
        if self.disponible:
            self._datos[clave] = (deepcopy(resultado), ahora + timedelta(seconds=self.ttl))

    def invalidar(self, recurso_id, franja):
        # Invalidar toda entrada cuyo intervalo se solapa. Es conservador:
        # cubre ancestros, ambas mitades y salas con equipos, sin datos viejos.
        claves = [k for k in self._datos if k[1].se_solapa_con(franja)]
        for k in claves:
            self._datos.pop(k, None)
        print(f'      Cache invalidada: {len(claves)} consultas afectadas')

    def al_ocuparse(self, recurso_id, franja, oferta_id):
        self.invalidar(recurso_id, franja)
    def al_liberarse(self, recurso_id, franja):
        self.invalidar(recurso_id, franja)
    def limpiar(self):
        self._datos.clear()


class ColaEnMemoria(PuertoCola):
    """El estado de la cola vive en el almacén compartido, no en el API.
    En SQLite los mensajes y el outbox también quedan en el snapshot.
    """
    def publicar(self, estado, canal, cuerpo):
        estado['colas'][canal].append({'id': str(uuid4()), 'cuerpo': deepcopy(cuerpo), 'intentos': 0})
    def recibir(self, estado, canal):
        cola = estado['colas'][canal]
        return deepcopy(cola[0]) if cola else None
    def confirmar(self, estado, canal, mensaje_id):
        estado['colas'][canal] = [m for m in estado['colas'][canal] if m['id'] != mensaje_id]
    def fallar(self, estado, canal, mensaje_id):
        for mensaje in estado['colas'][canal]:
            if mensaje['id'] == mensaje_id:
                mensaje['intentos'] += 1
                if mensaje['intentos'] >= 3:
                    estado['dlq'].append(deepcopy(mensaje) | {'canal': canal})
                    self.confirmar(estado, canal, mensaje_id)
                    return 'DLQ + ACK'
                return f'Reintento pendiente ({mensaje["intentos"]}/3)'


class NotificadorSimulado(PuertoNotificador):
    canal = ''
    def __init__(self):
        self.disponible = True
        self.entregados = []
        self._ids = set()
    def notificar(self, destinatario_id, mensaje, mensaje_id=None):
        if not self.disponible:
            return False
        if mensaje_id not in self._ids or mensaje_id is None:
            self.entregados.append({'destinatario': destinatario_id, 'mensaje': mensaje, 'canal': self.canal})
            if mensaje_id is not None:
                self._ids.add(mensaje_id)
            print(f'  {self.canal} a {destinatario_id}: {mensaje}')
        return True


class NotificadorCorreo(NotificadorSimulado):
    canal = 'EMAIL'


class NotificadorSMS(NotificadorSimulado):
    canal = 'SMS'


class FabricaSede:
    def crearValidador(self):
        raise NotImplementedError
    def crearNotificador(self):
        raise NotImplementedError


class FabricaCampusNorte(FabricaSede):
    def crearValidador(self):
        return ValidadorHorario(time(6), time(22))
    def crearNotificador(self):
        return NotificadorCorreo()


class FabricaCampusSur(FabricaSede):
    def crearValidador(self):
        return ValidadorHorario(time(7), time(23))
    def crearNotificador(self):
        return NotificadorSMS()


class PasarelaSimulada(PuertoPasarelaPagos):
    def __init__(self):
        self.cargos = {}
        self.reembolsos = {}
        self.perder_respuestas = 0
        self.disponible = True
        self._lock = RLock()
    def cobrar(self, clave, titular_id, monto):
        with self._lock:
            if not self.disponible:
                raise ConnectionError('Pasarela no disponible')
            datos = (titular_id, monto)
            if clave in self.cargos and self.cargos[clave] != datos:
                raise ValueError('Conflicto de clave en pasarela')
            if clave not in self.cargos:
                self.cargos[clave] = datos
                print(f'  Pasarela: cargo real {monto.texto()} a {titular_id}')
            else:
                print('  Pasarela: reintento, no se repite el cargo')
            if self.perder_respuestas:
                self.perder_respuestas -= 1
                raise TimeoutError('Respuesta de pasarela perdida')
            return True
    def consultar_cargo(self, clave):
        with self._lock:
            if not self.disponible:
                raise ConnectionError('Pasarela no disponible')
            return self.cargos.get(clave)

    def reembolsar(self, clave, monto):
        with self._lock:
            if not self.disponible:
                raise ConnectionError('Pasarela no disponible')
            if clave not in self.reembolsos:
                self.reembolsos[clave] = monto
                print(f'  Pasarela: reembolso real {monto.texto()}')
            return True
