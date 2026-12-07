"""Modelo de Reservas: evolución de reservau.py del PSet 2."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, time
from copy import deepcopy
from uuid import uuid4


from dominio.errores import ErrorDominio
from dominio.configuracion import Configuracion


@dataclass(frozen=True)
class FranjaHoraria:
    inicio: datetime
    fin: datetime

    def __post_init__(self):
        if (not isinstance(self.inicio, datetime) or not isinstance(self.fin, datetime)
                or self.inicio >= self.fin or self.inicio.date() != self.fin.date()
                or self.inicio.tzinfo is not None or self.fin.tzinfo is not None
                or self.inicio.second or self.fin.second or self.inicio.microsecond or self.fin.microsecond):
            raise ErrorDominio('Franja invalida', 422)

    def se_solapa_con(self, otra):
        return self.inicio < otra.fin and otra.inicio < self.fin

    def duracion_min(self):
        return int((self.fin - self.inicio).total_seconds() // 60)


class ReglaPrioridad:
    def aplica_prioridad(self, hora):
        raise NotImplementedError

    def aplicarPrioridad(self, fechaHora):
        return self.aplica_prioridad(fechaHora.hour)


class SinPrioridad(ReglaPrioridad):
    def aplica_prioridad(self, hora):
        return False


class PrioridadAntes18(ReglaPrioridad):
    def aplica_prioridad(self, hora):
        return hora < Configuracion().hora_prioridad


@dataclass(frozen=True)
class Suspension:
    fechaInicio: datetime
    fechaFin: datetime

    def estaVigente(self, fecha):
        return self.fechaInicio <= fecha < self.fechaFin


class Solicitante:
    def __init__(self, id, nombre, reglaPrioridad):
        self.id, self.nombre, self.reglaPrioridad = id, nombre, reglaPrioridad
        self._noShows = []
        self._suspension = None

    def tienePrioridad(self, fechaHora):
        return self.reglaPrioridad.aplicarPrioridad(fechaHora)

    def contarNoShows(self, mes, anio):
        return sum(f.month == mes and f.year == anio for f in self._noShows)

    def activarSuspension(self, fechaInicio, dias=None):
        self._suspension = Suspension(fechaInicio, fechaInicio + timedelta(days=dias or Configuracion().dias_suspension))

    def registrarNoShow(self, fecha):
        self._noShows.append(fecha)
        total = self.contarNoShows(fecha.month, fecha.year)
        if total >= Configuracion().max_no_shows and not self.estaSuspendido(fecha):
            self.activarSuspension(fecha)
        return total

    def estaSuspendido(self, fecha):
        return self._suspension is not None and self._suspension.estaVigente(fecha)

    def puedeReservar(self, fechaHora):
        return not self.estaSuspendido(fechaHora)


class Estudiante(Solicitante):
    rol = 'estudiante'
    def __init__(self, id, nombre=None):
        super().__init__(id, nombre or id, SinPrioridad())


class Capitan(Solicitante):
    rol = 'capitan'
    def __init__(self, id, nombre=None):
        super().__init__(id, nombre or id, PrioridadAntes18())


class PoliticaCancelacion:
    def clasificarCancelacion(self, momentoActual, inicio):
        raise NotImplementedError


class CancelacionEstudiante(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        return 'CANCELADA' if inicio - momentoActual >= timedelta(hours=Configuracion().horas_cancelacion_estudiante) else 'NO_SHOW'


class CancelacionCapitan(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        return 'CANCELADA' if inicio - momentoActual >= timedelta(hours=Configuracion().horas_cancelacion_capitan) else 'NO_SHOW'


class AnulacionAdministrativa(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        return 'ANULADA'


@dataclass(eq=False)
class Reserva:
    solicitante_id: str
    recurso_id: str
    franja: FranjaHoraria
    politicaCancelacion: PoliticaCancelacion
    prioridad: bool = False
    id: str = field(default_factory=lambda: str(uuid4()))
    estado: str = 'CONFIRMADA'
    oferta_id: str = None
    rol: str = 'estudiante'
    motivo: str = ''

    def __eq__(self, otra):
        return isinstance(otra, Reserva) and self.id == otra.id

    def __hash__(self):
        return hash(self.id)

    def superponeCon(self, franja):
        return self.franja.se_solapa_con(franja)

    def perteneceASolicitante(self, solicitante_id):
        return self.solicitante_id == solicitante_id

    def _validar_activa(self):
        if self.estado != 'CONFIRMADA':
            raise ErrorDominio('Reserva en estado final')

    def cancelar(self, momentoActual):
        self._validar_activa()
        self.estado = self.politicaCancelacion.clasificarCancelacion(momentoActual, self.franja.inicio)
        return self.estado

    def anularPorAdmin(self, motivo):
        self._validar_activa()
        self.motivo = motivo
        self.estado = AnulacionAdministrativa().clasificarCancelacion(self.franja.inicio, self.franja.inicio)
        return self.estado

    def registrarInasistencia(self, fechaActual):
        self._validar_activa()
        if fechaActual < self.franja.inicio:
            raise ErrorDominio('La reserva aun no inicia')
        self.estado = 'NO_SHOW'
        return self.estado

    def finalizar(self, momentoActual):
        self._validar_activa()
        if momentoActual < self.franja.fin:
            raise ErrorDominio('La reserva aun no termina')
        self.estado = 'COMPLETADA'
        return self.estado


class ReservaRegular(Reserva):
    pass


class ReservaEquipoOficial(Reserva):
    pass


class CreadorReserva:
    def crear(self, solicitante, recurso_id, franja, prioridad):
        raise NotImplementedError


class CreadorReservaEstudiante(CreadorReserva):
    def crear(self, solicitante, recurso_id, franja, prioridad):
        return ReservaRegular(solicitante.id, recurso_id, franja, CancelacionEstudiante(), prioridad)


class CreadorReservaCapitan(CreadorReserva):
    def crear(self, solicitante, recurso_id, franja, prioridad):
        return ReservaEquipoOficial(solicitante.id, recurso_id, franja, CancelacionCapitan(), prioridad, rol='capitan')


class ReservaFactory:
    def __init__(self):
        self.creadores = {'estudiante': CreadorReservaEstudiante(), 'capitan': CreadorReservaCapitan()}

    def crearReserva(self, solicitante, recurso_id, franja, prioridad=False):
        return self.creadores[solicitante.rol].crear(solicitante, recurso_id, franja, prioridad)


@dataclass
class Bloqueo:
    recurso_id: str
    franja: FranjaHoraria
    motivo: str
    equipo: list = field(default_factory=list)
    id: str = field(default_factory=lambda: str(uuid4()))

    def superponeCon(self, franja):
        return self.franja.se_solapa_con(franja)


class ObservadorDeReservas:
    def al_ocuparse(self, recurso_id, franja, oferta_id):
        raise NotImplementedError

    def al_liberarse(self, recurso_id, franja):
        raise NotImplementedError


class CalendarioDeRecurso:
    def __init__(self, recurso_id):
        self.recurso_id = recurso_id
        self.version = 0
        self._reservas = []
        self._bloqueos = []
        self._observadores = {'ocupada': [], 'liberada': []}

    def __getstate__(self):
        # Las suscripciones se conectan al cargar, no se persisten.
        estado = self.__dict__.copy()
        estado['_observadores'] = {'ocupada': [], 'liberada': []}
        return estado

    def esta_disponible(self, franja):
        return not any(r.estado == 'CONFIRMADA' and r.superponeCon(franja) for r in self._reservas) and not any(b.superponeCon(franja) for b in self._bloqueos)

    def cantidad_de(self, estudiante_id, fecha):
        return len({r.id for r in self._reservas if r.estado == 'CONFIRMADA' and r.solicitante_id == estudiante_id and r.franja.inicio.date() == fecha})

    def validar(self, reserva):
        if not self.esta_disponible(reserva.franja):
            raise ErrorDominio('Franja ocupada o bloqueada')
        if reserva.rol == 'estudiante' and self.cantidad_de(reserva.solicitante_id, reserva.franja.inicio.date()) >= Configuracion().max_reservas_dia:
            raise ErrorDominio('Limite diario: maximo 2 reservas')

    def reservar(self, reserva):
        self.validar(reserva)
        self._reservas.append(deepcopy(reserva))
        self.version += 1
        return deepcopy(reserva)

    def reservar_serie(self, reservas):
        copia = deepcopy(self)
        for reserva in reservas:
            copia.reservar(reserva)
        self._reservas = copia._reservas
        self.version = copia.version
        return self.obtener_reservas()

    def _buscar(self, reserva_id):
        for r in self._reservas:
            if r.id == reserva_id:
                return r
        raise ErrorDominio('Reserva inexistente', 404)

    def cancelar(self, reserva_id, actor_id, momento, motivo=None):
        r = self._buscar(reserva_id)
        if motivo is None and not r.perteneceASolicitante(actor_id):
            raise ErrorDominio('Reserva ajena', 403)
        resultado = r.cancelar(momento) if motivo is None else r.anularPorAdmin(motivo)
        self.version += 1
        return resultado

    def registrarInasistencia(self, reserva_id, momento):
        resultado = self._buscar(reserva_id).registrarInasistencia(momento)
        self.version += 1
        return resultado

    def finalizar(self, reserva_id, momento):
        resultado = self._buscar(reserva_id).finalizar(momento)
        self.version += 1
        return resultado

    def bloquear(self, bloqueo):
        if any(b.superponeCon(bloqueo.franja) for b in self._bloqueos):
            raise ErrorDominio('Bloqueo duplicado')
        afectadas = []
        for r in self._reservas:
            if r.estado == 'CONFIRMADA' and r.superponeCon(bloqueo.franja):
                r.anularPorAdmin(bloqueo.motivo)
                afectadas.append(deepcopy(r))
        self._bloqueos.append(deepcopy(bloqueo))
        self.version += 1
        return afectadas

    def obtener_reservas(self):
        return tuple(deepcopy(self._reservas))

    def suscribir(self, evento, observador):
        if observador not in self._observadores[evento]:
            self._observadores[evento].append(observador)

    def emitir(self, evento, franja, oferta_id=None):
        # Se llama exclusivamente despues del commit por el caso de uso.
        for obs in self._observadores[evento]:
            if evento == 'ocupada':
                resultado = obs.al_ocuparse(self.recurso_id, franja, oferta_id)
            else:
                resultado = obs.al_liberarse(self.recurso_id, franja)
            yield obs, resultado


class ValidadorHorario:
    def __init__(self, apertura, cierre):
        self.apertura, self.cierre = apertura, cierre

    def estaEnHorario(self, inicio, fin):
        return inicio.date() == fin.date() and inicio < fin and self.apertura <= inicio.time() and fin.time() <= self.cierre


@dataclass
class Sede:
    id: str
    nombre: str
    validador: ValidadorHorario

    def estaEnHorario(self, inicio, fin):
        return self.validador.estaEnHorario(inicio, fin)


class Recurso:
    def __init__(self, id, nombre):
        self.id, self.nombre = id, nombre

    def libres(self, franja):
        raise NotImplementedError

    def encontrar(self, recurso_id):
        return self if self.id == recurso_id else None

    def nodos(self):
        return [self]

    def calendarios(self):
        return ()


class GrupoDeRecursos(Recurso):
    def __init__(self, id, nombre):
        super().__init__(id, nombre)
        self._hijos = []

    @property
    def hijos(self):
        return tuple(self._hijos)

    def agregar(self, hijo):
        existentes = {n.id for n in self.nodos()}
        ids = [n.id for n in hijo.nodos()]
        if len(ids) != len(set(ids)) or existentes.intersection(ids):
            raise ErrorDominio('Id repetido o ciclo', 422)
        self._hijos.append(hijo)

    def libres(self, franja):
        return [r for hijo in self._hijos for r in hijo.libres(franja)]

    def encontrar(self, recurso_id):
        if self.id == recurso_id:
            return self
        for hijo in self._hijos:
            resultado = hijo.encontrar(recurso_id)
            if resultado is not None:
                return resultado
        return None

    def nodos(self):
        return [self] + [r for h in self._hijos for r in h.nodos()]


class EspacioSimple(Recurso):
    def __init__(self, id, nombre, tipo, sede_id):
        super().__init__(id, nombre)
        self.tipo, self.sede_id = tipo, sede_id
        self.calendario_id = id
        self._calendario = CalendarioDeRecurso(id)
        self.habilitado = True

    def calendarios(self):
        return (self._calendario,)

    def libres(self, franja):
        return [self.id] if self.habilitado and self._calendario.esta_disponible(franja) else []


class MitadCancha(EspacioSimple):
    def __init__(self, id, nombre, sede_id):
        super().__init__(id, nombre, 'cancha', sede_id)


class SalaEstudio(EspacioSimple):
    def __init__(self, id, nombre, sede_id):
        super().__init__(id, nombre, 'sala', sede_id)
        self._hijos = []

    @property
    def hijos(self):
        return tuple(self._hijos)

    def agregar(self, hijo):
        existentes = {n.id for n in self.nodos()}
        ids = [n.id for n in hijo.nodos()]
        if len(ids) != len(set(ids)) or existentes.intersection(ids):
            raise ErrorDominio('Id repetido o ciclo', 422)
        if getattr(hijo, 'tipo', None) != 'equipo' or hijo.sede_id != self.sede_id:
            raise ErrorDominio('La sala admite equipos de su sede', 422)
        self._hijos.append(hijo)

    def libres(self, franja):
        return super().libres(franja) + [r for h in self._hijos for r in h.libres(franja)]

    def encontrar(self, recurso_id):
        if self.id == recurso_id:
            return self
        for hijo in self._hijos:
            resultado = hijo.encontrar(recurso_id)
            if resultado is not None:
                return resultado
        return None

    def nodos(self):
        return [self] + [n for h in self.hijos for n in h.nodos()]


class CanchaDivisible(Recurso):
    tipo = 'cancha'
    def __init__(self, id, nombre, mitad_a, mitad_b):
        super().__init__(id, nombre)
        if mitad_a.id == mitad_b.id or mitad_a.sede_id != mitad_b.sede_id:
            raise ErrorDominio('Mitades invalidas', 422)
        self.mitad_a, self.mitad_b = mitad_a, mitad_b
        self.sede_id = mitad_a.sede_id
        self.habilitado = True

    def calendarios(self):
        return self.mitad_a.calendarios() + self.mitad_b.calendarios()

    def libres(self, franja):
        a, b = self.mitad_a.libres(franja), self.mitad_b.libres(franja)
        return ([self.id] if self.habilitado and a and b else []) + a + b

    def encontrar(self, recurso_id):
        return super().encontrar(recurso_id) or self.mitad_a.encontrar(recurso_id) or self.mitad_b.encontrar(recurso_id)

    def nodos(self):
        return [self, self.mitad_a, self.mitad_b]


@dataclass
class ReservaRecurrente:
    solicitante: Solicitante
    recurso_id: str
    franja: FranjaHoraria
    semanas: int
    equipoPrestado: list
    notas: str
    id: str = field(default_factory=lambda: str(uuid4()))

    @property
    def solicitante_id(self):
        return self.solicitante.id

    def crearSerie(self, fabrica):
        return [fabrica.crearReserva(self.solicitante, self.recurso_id,
                FranjaHoraria(self.franja.inicio + timedelta(weeks=i), self.franja.fin + timedelta(weeks=i)),
                self.solicitante.tienePrioridad(self.franja.inicio + timedelta(weeks=i))) for i in range(self.semanas)]


class ReservaRecurrenteBuilder:
    def __init__(self, solicitante, recurso_id, franja):
        self.solicitante, self.recurso_id, self.franja = solicitante, recurso_id, franja
        self.semanas, self.equipo, self.notas = 2, [], ''

    def conSemanas(self, semanas):
        self.semanas = semanas
        return self

    def conEquipo(self, equipo):
        self.equipo = deepcopy(equipo)
        return self

    def conNotas(self, notas):
        self.notas = notas
        return self

    def construir(self):
        if type(self.semanas) is not int or not 2 <= self.semanas <= 8:
            raise ErrorDominio('Semanas fuera de 2 a 8', 422)
        return ReservaRecurrente(self.solicitante, self.recurso_id, self.franja, self.semanas, deepcopy(self.equipo), self.notas)


class PlantillaBloqueo:
    def __init__(self, motivo, horaInicio, horaFin, equipo=None):
        self.motivo, self.horaInicio, self.horaFin = motivo, horaInicio, horaFin
        self.equipo = deepcopy(equipo or [])

    def clonar(self, cancha, fecha):
        copia = deepcopy(self)
        return Bloqueo(cancha, FranjaHoraria(datetime.combine(fecha, copia.horaInicio), datetime.combine(fecha, copia.horaFin)), copia.motivo, copia.equipo)

    def aplicarMultiples(self, canchas, fechas):
        return [self.clonar(c, f) for c in canchas for f in fechas]


class Administrador:
    def __init__(self, id, nombre=None):
        self.id, self.nombre = id, nombre or id

    def gestionar_cancha(self, cancha, disponible):
        cancha.habilitado = disponible

    def intervenir_conflicto(self, reserva):
        return self.anularReserva(reserva, 'Conflicto administrativo')

    def anularReserva(self, reserva, motivo):
        return reserva.anularPorAdmin(motivo)
