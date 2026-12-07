"""HTTP simulado, siguiendo el contrato de los laboratorios (sin servidor real)."""
from dataclasses import dataclass, field
from datetime import datetime, date, time, timedelta
from dominio.reservas import FranjaHoraria, ErrorDominio, PlantillaBloqueo


@dataclass(frozen=True)
class SolicitudHTTP:
    metodo: str
    ruta: str
    cuerpo: dict = field(default_factory=dict)
    cabeceras: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RespuestaHTTP:
    codigo: int
    cuerpo: object


def franja_de(datos, version):
    fecha = date.fromisoformat(datos['fecha'])
    if version == 'v1':
        if type(datos['hora']) is not int or not 0 <= datos['hora'] < 24:
            raise ErrorDominio('Hora v1 invalida', 422)
        inicio = datetime.combine(fecha, time(datos['hora']))
        duracion = 60
    else:
        hora = datos['inicio']
        if not isinstance(hora, str) or len(hora) != 5 or hora[2] != ':':
            raise ErrorDominio('Inicio debe ser HH:MM', 422)
        inicio = datetime.combine(fecha, time.fromisoformat(hora))
        duracion = datos['duracion_min']
        if type(duracion) is not int or duracion <= 0:
            raise ErrorDominio('Duracion invalida', 422)
    return FranjaHoraria(inicio, inicio + timedelta(minutes=duracion))


def representar(r, version):
    respuesta = {'id': r.id, 'solicitante_id': r.solicitante_id, 'recurso_id': r.recurso_id,
                 'fecha': r.franja.inicio.date().isoformat(), 'estado': r.estado, 'prioridad': r.prioridad}
    if version == 'v1':
        respuesta['hora'] = r.franja.inicio.hour
        if r.franja.inicio.minute or r.franja.duracion_min() != 60:
            respuesta['minuto_inicio'] = r.franja.inicio.minute
            respuesta['duracion_min'] = r.franja.duracion_min()
    else:
        respuesta['inicio'] = r.franja.inicio.strftime('%H:%M')
        respuesta['duracion_min'] = r.franja.duracion_min()
    return respuesta


class ApiHttp:
    """Instancia sin estado de cliente: solo dependencias y estado de salud."""
    def __init__(self, nombre, reservas, pagos, controles):
        self.nombre, self.reservas, self.pagos, self.controles = nombre, reservas, pagos, controles
        self.sana = True

    def salud(self):
        return self.sana

    def _crear(self, solicitud, version):
        b = solicitud.cuerpo
        print('  1. Solicitud de reserva')
        print('  2. Traducir version y verificar idempotencia')
        actor_id = solicitud.cabeceras.get('Actor-Id', '')
        clave = solicitud.cabeceras.get('Idempotency-Key') if version == 'v2' else None
        if clave is not None and (not isinstance(clave, str) or not clave.strip()):
            raise ErrorDominio('Clave invalida', 400)
        datos, error = None, None
        try:
            if b.get('solicitante_id', actor_id) != actor_id:
                raise ErrorDominio('Identidad no coincide', 403)
            if not isinstance(b['recurso_id'], str) or not b['recurso_id']:
                raise ErrorDominio('Identificador de recurso invalido', 400)
            datos = {'solicitante_id': actor_id, 'recurso_id': b['recurso_id'], 'franja': franja_de(b, version)}
        except ErrorDominio as exc:
            error = (exc.codigo, str(exc))
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as exc:
            error = (400, f'Solicitud invalida: {exc}')
        codigo, resultado, paso = self.reservas.crear_idempotente(actor_id, clave, b, datos, error)
        if codigo == 201:
            print(f'  {paso}. Responder HTTP 201')
            return RespuestaHTTP(codigo, representar(resultado, version))
        return RespuestaHTTP(codigo, resultado)

    def manejar(self, solicitud):
        if not self.sana:
            raise ConnectionError('API caida')
        try:
            with self.reservas.operacion():
                self.reservas.procesar_eventos()
                respuesta = self._manejar(solicitud)
                self.reservas.procesar_eventos()
                return respuesta
        except ErrorDominio as error:
            return RespuestaHTTP(error.codigo, {'error': str(error)})
        except (KeyError, TypeError, ValueError, OverflowError, AttributeError) as error:
            return RespuestaHTTP(400, {'error': f'Solicitud invalida: {error}'})
        except (ConnectionError, TimeoutError) as error:
            return RespuestaHTTP(503, {'error': str(error)})

    def _manejar(self, solicitud):
        metodo, ruta, b = solicitud.metodo, solicitud.ruta, solicitud.cuerpo
        actor_id = solicitud.cabeceras.get('Actor-Id', '')
        if ruta == '/salud':
            return RespuestaHTTP(200, {'sana': True})
        if ruta.startswith('/sim/'):
            return RespuestaHTTP(200, self.controles.ejecutar(metodo, ruta, b))
        partes = ruta.strip('/').split('/')
        if len(partes) < 2 or partes[0] not in ('v1', 'v2'):
            raise ErrorDominio('Ruta inexistente', 404)
        version, coleccion = partes[:2]
        resto = partes[2:]
        r = self.reservas
        if coleccion == 'reservas':
            if not resto and metodo == 'POST':
                return self._crear(solicitud, version)
            if not resto and metodo == 'GET':
                return RespuestaHTTP(200, [representar(x, version) for x in r.mis_reservas(actor_id)])
            if len(resto) == 1 and metodo == 'GET':
                return RespuestaHTTP(200, representar(r.obtener(resto[0], actor_id), version))
            if len(resto) == 1 and metodo == 'DELETE':
                print('  1. Solicitar cancelacion HTTP')
                respuesta = r.cancelar(resto[0], actor_id)
                r.procesar_eventos()
                print('  9. HTTP 200; trabajadores procesan despues')
                return RespuestaHTTP(200, respuesta)
        if coleccion == 'disponibilidad' and len(resto) == 1 and metodo == 'GET':
            print('  1. Solicitar disponibilidad por nodo y franja')
            franja = franja_de(b, version)
            print('  2. Construir FranjaHoraria e identificar nodo solicitado')
            return RespuestaHTTP(200, {'libres': r.buscar_disponibilidad(resto[0], franja)})
        if coleccion == 'pagos' and version == 'v2':
            if not resto and metodo == 'POST':
                clave = solicitud.cabeceras.get('Idempotency-Key')
                if not isinstance(clave, str) or not clave.strip():
                    raise ErrorDominio('Idempotency-Key obligatoria para cobros', 400)
                codigo, resultado = self.pagos.cobrar_solicitud(actor_id, clave, b)
                return RespuestaHTTP(codigo, resultado)
            if len(resto) == 1 and metodo == 'GET':
                return RespuestaHTTP(200, self.pagos.consultar(resto[0], actor_id))
        if version == 'v2':
            if coleccion == 'espera' and not resto and metodo == 'POST':
                print('  1. Solicitar ingreso a lista de espera')
                return RespuestaHTTP(201, r.unirse(actor_id, b['recurso_id'], franja_de(b, version)))
            if coleccion == 'ofertas' and not resto and metodo == 'GET':
                return RespuestaHTTP(200, r.consultar_ofertas(actor_id))
            if coleccion == 'ofertas' and len(resto) == 2 and resto[1] == 'aceptacion' and metodo == 'POST':
                print('  1. Solicitar aceptacion de oferta')
                resultado = r.aceptar(resto[0], actor_id)
                r.procesar_eventos()
                print('  7. Responder confirmacion')
                return RespuestaHTTP(201, representar(resultado, version))
            if coleccion == 'recurrentes' and not resto and metodo == 'POST':
                return RespuestaHTTP(201, r.reservar_recurrente({'solicitante_id': actor_id, 'recurso_id': b['recurso_id'], 'franja': franja_de(b, version)}, b['semanas'], b.get('equipo', []), b.get('notas', '')))
            if coleccion == 'lotes' and not resto and metodo == 'POST':
                # Entrada administrativa de inscripciones: los solicitantes vienen identificados en el lote.
                if actor_id != 'admin':
                    raise ErrorDominio('No autorizado', 403)
                solicitudes = [{'solicitante_id': x['solicitante_id'], 'recurso_id': x['recurso_id'], 'franja': franja_de(x, version)} for x in b['solicitudes']]
                return RespuestaHTTP(200, r.reservar_con_prioridad(solicitudes))
            if coleccion == 'anulaciones' and len(resto) == 1 and metodo == 'POST':
                return RespuestaHTTP(200, r.cancelar(resto[0], actor_id, b.get('motivo', 'Anulacion administrativa')))
            if coleccion == 'inasistencias' and len(resto) == 1 and metodo == 'POST':
                return RespuestaHTTP(200, r.registrar_inasistencia(resto[0], actor_id))
            if coleccion == 'finalizaciones' and len(resto) == 1 and metodo == 'POST':
                return RespuestaHTTP(200, r.finalizar(resto[0], actor_id))
            if coleccion == 'bloqueos' and not resto and metodo == 'POST':
                plantilla = PlantillaBloqueo(b['motivo'], time.fromisoformat(b['inicio']), time.fromisoformat(b['fin']), b.get('equipo', []))
                return RespuestaHTTP(201, r.bloquear(actor_id, plantilla, b['canchas'], [date.fromisoformat(x) for x in b['fechas']]))
            if coleccion == 'recursos' and not resto and metodo == 'POST':
                return RespuestaHTTP(200, r.gestionar_recursos(actor_id, b))
            if coleccion == 'reportes' and len(resto) == 1 and metodo == 'GET':
                return RespuestaHTTP(200, r.reporte(actor_id, resto[0], date.fromisoformat(b['semana'])))
            if coleccion == 'contenido' and len(resto) == 1 and metodo == 'GET':
                return RespuestaHTTP(200, r.contenido(resto[0]))
        raise ErrorDominio('Ruta inexistente', 404)


class BalanceadorRoundRobin:
    def __init__(self, instancias):
        self.instancias = list(instancias)
        self._indice = 0
        self.ultimo = None
        self.perder_respuestas = 0
        self.caer_despues = False
        from threading import Lock
        self._lock = Lock()

    def health_checks(self):
        return [api.nombre for api in self.instancias if api.salud()]

    def enviar(self, solicitud):
        with self._lock:
            api = None
            for _ in self.instancias:
                candidata = self.instancias[self._indice % len(self.instancias)]
                self._indice += 1
                if candidata.salud():
                    api = candidata
                    break
            if api is None:
                return RespuestaHTTP(503, {'error': 'No hay API sanas'})
            self.ultimo = api.nombre
        print(f'[{api.nombre}] {solicitud.metodo} {solicitud.ruta}')
        respuesta = api.manejar(solicitud)
        with self._lock:
            if self.caer_despues:
                api.sana = False
                self.caer_despues = False
                print(f'  {api.nombre} cae despues de procesar; respuesta perdida')
                raise TimeoutError('Respuesta perdida por caida de API')
            if self.perder_respuestas:
                self.perder_respuestas -= 1
                print('  Red: respuesta perdida')
                raise TimeoutError('Respuesta HTTP perdida')
        return respuesta
