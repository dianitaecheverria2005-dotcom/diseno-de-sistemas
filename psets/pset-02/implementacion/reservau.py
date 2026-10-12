from datetime import datetime, timedelta, time
from threading import RLock
from copy import deepcopy


# Configuracion compartida (Singleton)
class Configuracion:
    _instancia = None

    def __new__(cls):
        if cls._instancia is None:
            cls._instancia = super().__new__(cls)
            cls._instancia.hora_prioridad = 18
            cls._instancia.horas_cancelacion_estudiante = 2
            cls._instancia.horas_cancelacion_capitan = 24
            cls._instancia.max_no_shows = 3
            cls._instancia.dias_suspension = 7
        return cls._instancia


# Reglas de prioridad (Strategy)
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


class Suspension:
    def __init__(self, fechaInicio, fechaFin):
        self.fechaInicio = fechaInicio
        self.fechaFin = fechaFin

    def estaVigente(self, fecha):
        return self.fechaInicio <= fecha < self.fechaFin


class Solicitante:
    def __init__(self, nombre, regla_prioridad):
        self.nombre = nombre
        self.regla_prioridad = regla_prioridad
        self.reglaPrioridad = regla_prioridad
        self.noShows = []
        self.suspension = None

    def tiene_prioridad(self, hora):
        return self.regla_prioridad.aplica_prioridad(hora)

    def tienePrioridad(self, fechaHora):
        return self.regla_prioridad.aplicarPrioridad(fechaHora)

    def contarNoShows(self, mes, anio):
        return sum(1 for fecha in self.noShows
                   if fecha.month == mes and fecha.year == anio)

    def activarSuspension(self, fechaInicio, dias=None):
        if dias is None:
            dias = Configuracion().dias_suspension
        self.suspension = Suspension(fechaInicio, fechaInicio + timedelta(days=dias))

    def registrarNoShow(self, fecha):
        self.noShows.append(fecha)
        total = self.contarNoShows(fecha.month, fecha.year)
        if total >= Configuracion().max_no_shows and not self.estaSuspendido(fecha):
            self.activarSuspension(fecha)
        return total

    def estaSuspendido(self, fecha):
        return self.suspension is not None and self.suspension.estaVigente(fecha)

    def puedeReservar(self, fechaHora):
        return not self.estaSuspendido(fechaHora)


class Estudiante(Solicitante):
    def __init__(self, nombre):
        super().__init__(nombre, SinPrioridad())


class Capitan(Solicitante):
    def __init__(self, nombre):
        super().__init__(nombre, PrioridadAntes18())


# Familias de horarios y notificaciones (Abstract Factory)
class ValidadorHorario:
    def __init__(self, apertura, cierre):
        self.apertura = apertura
        self.cierre = cierre

    def estaEnHorario(self, inicio, fin):
        return (inicio.date() == fin.date() and inicio < fin
                and self.apertura <= inicio.time()
                and fin.time() <= self.cierre)


class NotificadorCorreo:
    def notificar(self, solicitante, mensaje):
        return 'EMAIL a ' + solicitante.nombre + ': ' + mensaje


class NotificadorSMS:
    def notificar(self, solicitante, mensaje):
        return 'SMS a ' + solicitante.nombre + ': ' + mensaje


class FabricaCampusNorte:
    def crearValidador(self):
        return ValidadorHorario(time(6), time(22))

    def crearNotificador(self):
        return NotificadorCorreo()


class FabricaCampusSur:
    def crearValidador(self):
        return ValidadorHorario(time(7), time(23))

    def crearNotificador(self):
        return NotificadorSMS()


class Sede:
    def __init__(self, nombre, fabrica):
        self.nombre = nombre
        self.validador = fabrica.crearValidador()
        self.notificador = fabrica.crearNotificador()
        self.canchas = []

    def estaEnHorario(self, inicio, fin):
        return self.validador.estaEnHorario(inicio, fin)

    def notificar(self, solicitante, mensaje):
        return self.notificador.notificar(solicitante, mensaje)


class Cancha:
    def __init__(self, nombre, sede):
        self.nombre = nombre
        self.sede = sede
        self.disponible = True
        self.calendario = None
        sede.canchas.append(self)

    def estaDisponible(self, inicio, fin):
        if not self.disponible:
            return False
        if self.calendario is None:
            return True
        return self.calendario.estaDisponible(self, inicio, fin)

    def tieneConflicto(self, inicio, fin):
        return not self.estaDisponible(inicio, fin)


# Políticas de cancelación (Strategy)
class PoliticaCancelacion:
    def clasificarCancelacion(self, momentoActual, inicio):
        raise NotImplementedError


class CancelacionEstudiante(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        horas = Configuracion().horas_cancelacion_estudiante
        if inicio - momentoActual >= timedelta(hours=horas):
            return 'normal'
        return 'no-show'


class CancelacionCapitan(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        horas = Configuracion().horas_cancelacion_capitan
        if inicio - momentoActual >= timedelta(hours=horas):
            return 'normal'
        return 'no-show'


class AnulacionAdministrativa(PoliticaCancelacion):
    def clasificarCancelacion(self, momentoActual, inicio):
        return 'administrativa'


class Reserva:
    def __init__(self, solicitante, cancha, fechaHoraInicio, fechaHoraFin,
                 politicaCancelacion, prioridad=False):
        self.solicitante = solicitante
        self.cancha = cancha
        self.fechaHoraInicio = fechaHoraInicio
        self.fechaHoraFin = fechaHoraFin
        self.politicaCancelacion = politicaCancelacion
        self.prioridad = prioridad
        self.estado = 'ACTIVA'

    def perteneceASolicitante(self, solicitante):
        return self.solicitante is solicitante

    def superponeCon(self, inicio, fin):
        return self.fechaHoraInicio < fin and inicio < self.fechaHoraFin

    def cancelar(self, momentoActual):
        if self.estado != 'ACTIVA':
            raise ValueError('La reserva no está activa')
        tipo = self.politicaCancelacion.clasificarCancelacion(
            momentoActual, self.fechaHoraInicio)
        if tipo == 'no-show':
            self.estado = 'NO_SHOW'
            self.solicitante.registrarNoShow(momentoActual)
        else:
            self.estado = 'CANCELADA'
        return self.estado

    def anularPorAdmin(self, motivo=''):
        if self.estado != 'ACTIVA':
            raise ValueError('La reserva no está activa')
        self.estado = 'ANULADA'
        self.motivoAnulacion = motivo
        return self.estado

    def registrarInasistencia(self, fechaActual):
        if self.estado != 'ACTIVA':
            raise ValueError('La reserva no está activa')
        self.estado = 'NO_SHOW'
        self.solicitante.registrarNoShow(fechaActual)

    def finalizar(self, momentoActual):
        if self.estado != 'ACTIVA' or momentoActual < self.fechaHoraFin:
            raise ValueError('La reserva todavía no termina')
        self.estado = 'COMPLETADA'


class ReservaRegular(Reserva):
    pass


class ReservaEquipoOficial(Reserva):
    pass


# Factory Method: cada creador construye su tipo de reserva
class CreadorReservaEstudiante:
    def crear(self, solicitante, cancha, inicio, fin, prioridad=False):
        return ReservaRegular(solicitante, cancha, inicio, fin,
                              CancelacionEstudiante(), prioridad)


class CreadorReservaCapitan:
    def crear(self, solicitante, cancha, inicio, fin, prioridad=False):
        return ReservaEquipoOficial(solicitante, cancha, inicio, fin,
                                    CancelacionCapitan(), prioridad)


class ReservaFactory:
    def crearReserva(self, solicitante, cancha, inicio, fin, prioridad=False):
        if isinstance(solicitante, Estudiante):
            creador = CreadorReservaEstudiante()
        elif isinstance(solicitante, Capitan):
            creador = CreadorReservaCapitan()
        else:
            raise ValueError('Tipo de solicitante inválido')
        return creador.crear(solicitante, cancha, inicio, fin, prioridad)


class ReservaRecurrente:
    def __init__(self, solicitante, cancha, inicio, fin, semanas, equipo, notas):
        self.solicitante = solicitante
        self.cancha = cancha
        self.fechaInicio = inicio
        self.fechaFin = fin
        self.semanas = semanas
        self.equipoPrestado = equipo
        self.notas = notas
        self.reservas = []
        self.estado = 'PENDIENTE'

    def crearSerie(self, fabrica):
        self.reservas = []
        for i in range(self.semanas):
            inicio = self.fechaInicio + timedelta(weeks=i)
            fin = self.fechaFin + timedelta(weeks=i)
            prioridad = self.solicitante.tienePrioridad(inicio)
            reserva = fabrica.crearReserva(self.solicitante, self.cancha,
                                           inicio, fin, prioridad)
            self.reservas.append(reserva)
        return self.reservas


# Builder: datos obligatorios primero, opcionales después
class ReservaRecurrenteBuilder:
    def __init__(self, solicitante, cancha, inicio, fin):
        self.solicitante = solicitante
        self.cancha = cancha
        self.inicio = inicio
        self.fin = fin
        self.semanas = 2
        self.equipo = []
        self.notas = ''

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
        if not isinstance(self.solicitante, Capitan):
            raise ValueError('Solo los capitanes pueden reservar recurrentemente')
        if not 2 <= self.semanas <= 8:
            raise ValueError('La serie debe durar de 2 a 8 semanas')
        if self.inicio >= self.fin:
            raise ValueError('Horario inválido')
        return ReservaRecurrente(self.solicitante, self.cancha,
                                self.inicio, self.fin, self.semanas,
                                deepcopy(self.equipo), self.notas)


class Bloqueo:
    def __init__(self, cancha, inicio, fin, motivo, equipo):
        self.cancha = cancha
        self.fechaHoraInicio = inicio
        self.fechaHoraFin = fin
        self.motivo = motivo
        self.equipoRequerido = equipo

    def superponeCon(self, inicio, fin):
        return self.fechaHoraInicio < fin and inicio < self.fechaHoraFin


# Prototype: deepcopy evita compartir la lista de equipo
class PlantillaBloqueo:
    def __init__(self, motivo, horaInicio, horaFin, equipo=None):
        self.motivo = motivo
        self.horaInicio = horaInicio
        self.horaFin = horaFin
        self.equipoRequerido = equipo or []

    def clonar(self, cancha, fecha):
        copia = deepcopy(self)
        inicio = datetime.combine(fecha, copia.horaInicio)
        fin = datetime.combine(fecha, copia.horaFin)
        return Bloqueo(cancha, inicio, fin, copia.motivo, copia.equipoRequerido)

    def aplicarMultiples(self, canchas, fechas):
        bloqueos = []
        for cancha in canchas:
            for fecha in fechas:
                bloqueos.append(self.clonar(cancha, fecha))
        return bloqueos


class Administrador:
    def __init__(self, nombre):
        self.nombre = nombre

    def gestionar_cancha(self, cancha, disponible):
        cancha.disponible = disponible

    def intervenir_conflicto(self, reserva):
        if reserva.estado == 'ACTIVA':
            reserva.anularPorAdmin('Conflicto administrativo')
            return 'Reserva anulada por el administrador'
        else:
            return 'La reserva no está activa'

    def anularReserva(self, reserva, motivo):
        return reserva.anularPorAdmin(motivo)


class CalendarioReservas:
    def __init__(self):
        self.reservas = []
        self.bloqueos = []
        self.lock = RLock()

    def estaDisponible(self, cancha, inicio, fin):
        with self.lock:
            if not cancha.disponible:
                return False
            for reserva in self.reservas:
                if (reserva.cancha is cancha and reserva.estado == 'ACTIVA'
                        and reserva.superponeCon(inicio, fin)):
                    return False
            for bloqueo in self.bloqueos:
                if bloqueo.cancha is cancha and bloqueo.superponeCon(inicio, fin):
                    return False
            return True

    def guardarReserva(self, reserva):
        with self.lock:
            if not self.estaDisponible(reserva.cancha, reserva.fechaHoraInicio,
                                      reserva.fechaHoraFin):
                return False
            self.reservas.append(reserva)
            return True

    def guardarSerie(self, reservas):
        with self.lock:
            for reserva in reservas:
                if not self.estaDisponible(reserva.cancha, reserva.fechaHoraInicio,
                                          reserva.fechaHoraFin):
                    return False
            for i in range(len(reservas)):
                for otra in reservas[i + 1:]:
                    if reservas[i].cancha is otra.cancha and reservas[i].superponeCon(
                            otra.fechaHoraInicio, otra.fechaHoraFin):
                        return False
            self.reservas.extend(reservas)
            return True

    def obtenerReserva(self, reserva):
        with self.lock:
            if reserva in self.reservas:
                return reserva
            return None


class Resultado:
    def __init__(self, exito, mensaje, reserva=None, serie=None,
                 semanaConflicto=None, notificaciones=None):
        self.exito = exito
        self.mensaje = mensaje
        self.reserva = reserva
        self.serie = serie
        self.semanaConflicto = semanaConflicto
        self.notificaciones = notificaciones or []


# Facade: la simulación realiza las operaciones desde esta clase
class ReservaFacade:
    def __init__(self, calendario=None):
        self.calendario = calendario or CalendarioReservas()
        self.factory = ReservaFactory()
        self.notificaciones = []

    def notificar(self, reserva, mensaje):
        aviso = reserva.cancha.sede.notificar(reserva.solicitante, mensaje)
        self.notificaciones.append(aviso)
        return aviso

    def reservar(self, solicitante, cancha, inicio, fin, momentoActual=None):
        if momentoActual is None:
            momentoActual = datetime.now()
        if not solicitante.puedeReservar(momentoActual):
            return Resultado(False, 'Solicitante suspendido')
        if not cancha.sede.estaEnHorario(inicio, fin):
            return Resultado(False, 'Fuera del horario de la sede')
        with self.calendario.lock:
            if not self.calendario.estaDisponible(cancha, inicio, fin):
                return Resultado(False, 'Cancha no disponible')
            prioridad = solicitante.tienePrioridad(inicio)
            reserva = self.factory.crearReserva(solicitante, cancha, inicio,
                                                fin, prioridad)
            self.calendario.guardarReserva(reserva)
        aviso = self.notificar(reserva, 'Reserva confirmada')
        return Resultado(True, 'Reserva confirmada', reserva=reserva,
                         notificaciones=[aviso])

    def reservar_recurrente(self, solicitante, cancha, inicio, fin,
                            semanas=2, equipo=None, notas='', momentoActual=None):
        if momentoActual is None:
            momentoActual = datetime.now()
        if not solicitante.puedeReservar(momentoActual):
            return Resultado(False, 'Solicitante suspendido')
        try:
            serie = (ReservaRecurrenteBuilder(solicitante, cancha, inicio, fin)
                     .conSemanas(semanas).conEquipo(equipo or [])
                     .conNotas(notas).construir())
        except ValueError as error:
            return Resultado(False, str(error))
        for i in range(semanas):
            desde = inicio + timedelta(weeks=i)
            hasta = fin + timedelta(weeks=i)
            if not cancha.sede.estaEnHorario(desde, hasta):
                return Resultado(False, 'Horario inválido en semana ' + str(i + 1),
                                 semanaConflicto=i + 1)
        # Comprobar y guardar toda la serie bajo el mismo bloqueo.
        with self.calendario.lock:
            for i in range(semanas):
                desde = inicio + timedelta(weeks=i)
                hasta = fin + timedelta(weeks=i)
                if not self.calendario.estaDisponible(cancha, desde, hasta):
                    return Resultado(False, 'Conflicto en semana ' + str(i + 1),
                                     semanaConflicto=i + 1)
            reservas = serie.crearSerie(self.factory)
            if not self.calendario.guardarSerie(reservas):
                return Resultado(False, 'Serie rechazada, no se guardó ninguna')
            serie.estado = 'CONFIRMADA'
        avisos = []
        for reserva in reservas:
            avisos.append(self.notificar(reserva, 'Reserva recurrente confirmada'))
        return Resultado(True, 'Serie confirmada', serie=serie,
                         notificaciones=avisos)

    def cancelar(self, reserva, solicitante, momentoActual=None,
                 administrador=None, motivo=''):
        if momentoActual is None:
            momentoActual = datetime.now()
        with self.calendario.lock:
            if self.calendario.obtenerReserva(reserva) is None:
                return Resultado(False, 'Reserva inexistente')
            if reserva.estado != 'ACTIVA':
                return Resultado(False, 'Reserva no activa')
            if administrador is not None:
                if not isinstance(administrador, Administrador):
                    return Resultado(False, 'Administrador inválido')
                reserva.anularPorAdmin(motivo)
            else:
                if not reserva.perteneceASolicitante(solicitante):
                    return Resultado(False, 'La reserva no pertenece al solicitante')
                reserva.cancelar(momentoActual)
        aviso = self.notificar(reserva, reserva.estado)
        return Resultado(True, reserva.estado, reserva=reserva,
                         notificaciones=[aviso])

    def bloquear(self, administrador, plantilla, canchas, fechas):
        if not isinstance(administrador, Administrador):
            return Resultado(False, 'Solo el administrador puede bloquear')
        bloqueos = plantilla.aplicarMultiples(canchas, fechas)
        for bloqueo in bloqueos:
            if not bloqueo.cancha.sede.estaEnHorario(
                    bloqueo.fechaHoraInicio, bloqueo.fechaHoraFin):
                return Resultado(False, 'Bloqueo fuera de horario')
        anuladas = []
        with self.calendario.lock:
            for bloqueo in bloqueos:
                for existente in self.calendario.bloqueos:
                    if (existente.cancha is bloqueo.cancha and existente.superponeCon(
                            bloqueo.fechaHoraInicio, bloqueo.fechaHoraFin)):
                        return Resultado(False, 'Bloqueo duplicado')
            for bloqueo in bloqueos:
                for reserva in self.calendario.reservas:
                    if (reserva.estado == 'ACTIVA' and reserva.cancha is bloqueo.cancha
                            and reserva.superponeCon(bloqueo.fechaHoraInicio,
                                                    bloqueo.fechaHoraFin)):
                        reserva.anularPorAdmin(bloqueo.motivo)
                        anuladas.append(reserva)
            self.calendario.bloqueos.extend(bloqueos)
        avisos = []
        for reserva in anuladas:
            avisos.append(self.notificar(reserva, 'Anulada por bloqueo'))
        return Resultado(True, str(len(bloqueos)) + ' bloqueos creados',
                         notificaciones=avisos)
    
    def reservar_con_prioridad(self, solicitudes):
        solicitudes_ordenadas = sorted(
            solicitudes,
            key=lambda solicitud: solicitud[0].tienePrioridad(solicitud[2]),
            reverse=True
        )

        resultados = []

        for solicitante, cancha, inicio, fin in solicitudes_ordenadas:
            resultado = self.reservar(solicitante, cancha, inicio, fin)
            resultados.append((solicitante.nombre, resultado))

        return resultados
