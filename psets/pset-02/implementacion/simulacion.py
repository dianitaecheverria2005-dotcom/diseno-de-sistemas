from datetime import datetime, timedelta, time
from threading import Thread, Barrier

from reservau import (Configuracion, Estudiante, Capitan, Administrador,
                     Sede, Cancha, FabricaCampusNorte, FabricaCampusSur,
                     ReservaFacade, PlantillaBloqueo)


print('=== SIMULACION RESERVAU - PSET 2 ===')
print()

hoy = datetime.now().date()
sistema = ReservaFacade()

norte = Sede('Campus Norte', FabricaCampusNorte())
sur = Sede('Campus Sur', FabricaCampusSur())

cancha_1 = Cancha('Cancha 1', norte)
cancha_2 = Cancha('Cancha 2', norte)
cancha_3 = Cancha('Cancha 3', sur)

estudiante = Estudiante('Diana')
capitan = Capitan('Carlos')
administrador = Administrador('Laura')

# ..............................................................................
print('=== Caso 1: Reservas en Campus Norte y Campus Sur ===')

inicio_norte = datetime.combine(hoy + timedelta(days=10), time(6))
fin_norte = inicio_norte + timedelta(hours=1)

print('1. Diana solicita una reserva en Campus Norte a las 06:00.')
reserva_norte = sistema.reservar(estudiante, cancha_1, inicio_norte, fin_norte)
print('2. Resultado:', reserva_norte.mensaje)
print('3. Notificacion:', reserva_norte.notificaciones)

inicio_sur = datetime.combine(hoy + timedelta(days=10), time(22))
fin_sur = inicio_sur + timedelta(hours=1)

print('4. Carlos solicita una reserva en Campus Sur a las 22:00.')
reserva_sur = sistema.reservar(capitan, cancha_3, inicio_sur, fin_sur)
print('5. Resultado:', reserva_sur.mensaje)
print('6. Notificacion:', reserva_sur.notificaciones)
print()

# ..............................................................................
print('=== Caso 2: Reserva fuera del horario permitido ===')

inicio = datetime.combine(hoy + timedelta(days=11), time(5))
fin = inicio + timedelta(hours=1)

print('1. Diana intenta reservar en Campus Norte a las 05:00.')
resultado = sistema.reservar(estudiante, cancha_1, inicio, fin)
print('2. Resultado:', resultado.mensaje)
print('3. Reserva rechazada:', not resultado.exito)
print()

# ..............................................................................
print('=== Caso 3: Reserva recurrente y conflicto de horario ===')

inicio = datetime.combine(hoy + timedelta(days=20), time(10))
fin = inicio + timedelta(hours=1)

print('1. Carlos solicita la misma cancha durante tres semanas.')
resultado = sistema.reservar_recurrente(capitan, cancha_1, inicio, fin,
                                      semanas=3, equipo=['Balones', 'Chalecos'],
                                      notas='Preparar la cancha')
print('2. Resultado:', resultado.mensaje)
if resultado.exito:
    print('3. Reservas creadas:', len(resultado.serie.reservas))

print('4. Carlos intenta crear otra serie que coincide en la segunda semana.')
inicio_conflicto = inicio - timedelta(weeks=1)
fin_conflicto = inicio_conflicto + timedelta(hours=1)
antes = len(sistema.calendario.reservas)
resultado = sistema.reservar_recurrente(capitan, cancha_1,
                                      inicio_conflicto, fin_conflicto, semanas=3)
despues = len(sistema.calendario.reservas)
print('5. Resultado:', resultado.mensaje)
print('6. Semana con conflicto:', resultado.semanaConflicto)
print('7. Reservas guardadas de la serie rechazada:', despues - antes)
print()

# ..............................................................................
print('=== Caso 4: Cancelacion normal, no-show y anulacion administrativa ===')

inicio = datetime.combine(hoy + timedelta(days=15), time(12))
fin = inicio + timedelta(hours=1)

print('1. Diana reserva y cancela con mas de dos horas de anticipacion.')
reserva_estudiante = sistema.reservar(estudiante, cancha_2, inicio, fin)
resultado = sistema.cancelar(reserva_estudiante.reserva, estudiante,
                            inicio - timedelta(hours=3))
print('2. Estado:', resultado.mensaje)

inicio = datetime.combine(hoy + timedelta(days=16), time(12))
fin = inicio + timedelta(hours=1)

print('3. Carlos cancela con menos de 24 horas de anticipacion.')
reserva_capitan = sistema.reservar(capitan, cancha_3, inicio, fin)
resultado = sistema.cancelar(reserva_capitan.reserva, capitan,
                            inicio - timedelta(hours=23))
print('4. Estado:', resultado.mensaje)

print('5. Laura anula una reserva por mantenimiento.')
resultado = sistema.cancelar(reserva_norte.reserva, estudiante,
                            administrador=administrador, motivo='Mantenimiento')
print('6. Estado:', resultado.mensaje)
print('7. No-shows de Diana:', len(estudiante.noShows))
print()

# ..............................................................................
print('=== Caso 5: Tres no-shows y suspension de 7 dias ===')

pedro = Estudiante('Pedro')

# Las tres fechas se eligen dentro del mismo mes.
mes_prueba = (hoy.replace(day=1) + timedelta(days=35)).replace(day=1)

for numero in range(3):
    inicio = datetime.combine(mes_prueba + timedelta(days=numero + 1), time(15))
    fin = inicio + timedelta(hours=1)
    reserva = sistema.reservar(pedro, cancha_2, inicio, fin)
    resultado = sistema.cancelar(reserva.reserva, pedro,
                                inicio - timedelta(minutes=30))
    print(str(numero + 1) + '. Cancelacion tardia:', resultado.mensaje)

momento = inicio - timedelta(minutes=30)
print('4. No-shows en el mes:', pedro.contarNoShows(momento.month, momento.year))
print('5. Suspension configurada:', Configuracion().dias_suspension, 'dias')

inicio_nuevo = inicio + timedelta(days=1)
fin_nuevo = inicio_nuevo + timedelta(hours=1)
resultado = sistema.reservar(pedro, cancha_3, inicio_nuevo, fin_nuevo,
                            momentoActual=momento)
print('6. Pedro intenta reservar estando suspendido.')
print('7. Resultado:', resultado.mensaje)
print()

# ..............................................................................
print('=== Caso 6: Bloqueos administrativos en dos canchas ===')

maria = Estudiante('Maria')
juan = Estudiante('Juan')

inicio = datetime.combine(hoy + timedelta(days=12), time(16))
fin = inicio + timedelta(hours=1)

reserva_maria = sistema.reservar(maria, cancha_1, inicio, fin)
reserva_juan = sistema.reservar(juan, cancha_2, inicio, fin)

print('1. Maria y Juan tienen reservas confirmadas.')
print('2. Laura crea una plantilla de mantenimiento.')
plantilla = PlantillaBloqueo('Mantenimiento', time(16), time(17), ['Red'])

print('3. La plantilla se aplica a dos canchas.')
resultado = sistema.bloquear(administrador, plantilla,
                            [cancha_1, cancha_2], [inicio.date()])
print('4. Resultado:', resultado.mensaje)
print('5. Estado de la reserva de Maria:', reserva_maria.reserva.estado)
print('6. Estado de la reserva de Juan:', reserva_juan.reserva.estado)
print('7. Notificaciones:', resultado.notificaciones)
print()

# ..............................................................................
print('=== Caso 7: Dos solicitudes simultaneas para la misma cancha ===')

cancha_4 = Cancha('Cancha 4', sur)
inicio = datetime.combine(hoy + timedelta(days=18), time(18))
fin = inicio + timedelta(hours=1)
resultados = []
barrera = Barrier(2)


def intentar_reservar(nombre):
    usuario = Estudiante(nombre)
    barrera.wait()
    resultado = sistema.reservar(usuario, cancha_4, inicio, fin)
    resultados.append(resultado)


print('1. Dos estudiantes intentan reservar la misma cancha y horario.')
hilo_1 = Thread(target=intentar_reservar, args=('Estudiante 1',))
hilo_2 = Thread(target=intentar_reservar, args=('Estudiante 2',))

hilo_1.start()
hilo_2.start()
hilo_1.join()
hilo_2.join()

confirmadas = 0
for resultado in resultados:
    print('2. Resultado de solicitud:', resultado.mensaje)
    if resultado.exito:
        confirmadas = confirmadas + 1

print('3. Total de reservas confirmadas:', confirmadas)
print('4. Se evita la doble reserva:', confirmadas == 1)
print()

print('=== Caso 8: Prioridad del capitan ===')

cancha_prioridad = Cancha('Cancha de prioridad', norte)

inicio = datetime.combine(hoy + timedelta(days=19), time(17))
fin = inicio + timedelta(hours=1)

diana = Estudiante('Diana')
carlos = Capitan('Carlos')

print('1. Diana y Carlos solicitan la misma cancha a las 17:00.')

solicitudes = [
    (diana, cancha_prioridad, inicio, fin),
    (carlos, cancha_prioridad, inicio, fin)
]

print('2. El sistema compara las reglas de prioridad.')

resultados = sistema.reservar_con_prioridad(solicitudes)

print('3. Resultados:')
for nombre, resultado in resultados:
    print(nombre + ':', resultado.mensaje)

print()

print('=== Fin de la simulacion ===')
