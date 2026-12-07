"""Escenarios de aceptación del PSet 3.
Toda operación de negocio pasa por solicitudes HTTP simuladas al balanceador.
Cada escenario arranca con un entorno independiente para poder reproducirlo.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from adaptadores.composicion import construir
from adaptadores.http import SolicitudHTTP

FECHA = '2027-01-12'


def titulo(n, texto):
    print('\n' + '=' * 72 + f'\nESCENARIO {n}: {texto}\n' + '=' * 72)


def http(lb, metodo, ruta, cuerpo=None, actor=None, clave=None, esperado=None):
    cabeceras = {}
    if actor is not None:
        cabeceras['Actor-Id'] = actor
    if clave is not None:
        cabeceras['Idempotency-Key'] = clave
    respuesta = lb.enviar(SolicitudHTTP(metodo, ruta, cuerpo or {}, cabeceras))
    print(f'  Respuesta HTTP {respuesta.codigo}: {respuesta.cuerpo if ruta != "/sim/metricas" else "metricas obtenidas"}')
    if esperado is not None:
        assert respuesta.codigo == esperado, (ruta, esperado, respuesta)
    return respuesta


def datos(recurso, inicio='18:00', duracion=60, fecha=FECHA):
    return {'recurso_id': recurso, 'fecha': fecha, 'inicio': inicio, 'duracion_min': duracion}


def reservar(lb, actor, recurso, inicio='18:00', duracion=60, fecha=FECHA, clave=None, esperado=201):
    return http(lb, 'POST', '/v2/reservas', datos(recurso, inicio, duracion, fecha), actor, clave, esperado).cuerpo


def disponible(lb, recurso, inicio='18:00', duracion=60, fecha=FECHA):
    return http(lb, 'GET', '/v2/disponibilidad/' + recurso, datos(recurso, inicio, duracion, fecha), esperado=200).cuerpo['libres']


def metricas(lb):
    return http(lb, 'GET', '/sim/metricas', esperado=200).cuerpo


def cancelar(lb, actor, reserva_id, estado='CANCELADA'):
    respuesta = http(lb, 'DELETE', '/v2/reservas/' + reserva_id, actor=actor, esperado=200)
    assert respuesta.cuerpo['estado'] == estado
    return respuesta


def trabajador(lb, canal='avisos'):
    return http(lb, 'POST', '/sim/trabajador', {'canal': canal}, esperado=200).cuerpo['resultado']


def drenar(lb, canal='avisos'):
    for _ in range(100):
        if trabajador(lb, canal) == 'VACIA':
            return
    raise AssertionError('Cola no drenada')


def escenario_1():
    titulo(1, 'Composite: misma franja en cuatro niveles')
    lb = construir()
    resultados = [disponible(lb, r) for r in ('norte', 'biblioteca-norte', 'piso1-norte', 'sala101-norte')]
    for nodo, resultado in zip(('Campus', 'Biblioteca', 'Piso', 'Sala'), resultados):
        print(nodo, '->', resultado)
    assert len({tuple(x) for x in resultados}) == 4
    assert set(resultados[3]) < set(resultados[2]) < set(resultados[1]) < set(resultados[0])
    print('OK: cuatro resultados distintos; misma operacion recursiva.')


def escenario_2():
    titulo(2, 'Media cancha y reserva completa atomica')
    lb = construir()
    reservar(lb, 'ana', 'mitad-a-norte', clave='media')
    antes = metricas(lb)
    reservar(lb, 'beto', 'principal-norte', clave='completa', esperado=409)
    assert disponible(lb, 'mitad-b-norte') == ['mitad-b-norte']
    despues = metricas(lb)
    assert antes['reservas'] == despues['reservas'] == 1
    assert antes['cargos'] == despues['cargos'] == 1
    print('OK: la mitad B sigue libre, sin otro cobro ni reserva parcial.')


def cupo(tipo):
    lb = construir(tipo)
    codigos = []
    for i, inicio in enumerate(('09:00', '10:00', '11:00')):
        respuesta = http(lb, 'POST', '/v2/reservas', datos('sala101-norte', inicio), 'ana', f'cupo-{i}', 201 if i < 2 else 409)
        codigos.append(respuesta.codigo)
        if i == 2:
            assert 'Limite diario' in respuesta.cuerpo['error']
    cantidad = len(http(lb, 'GET', '/v2/reservas', actor='ana', esperado=200).cuerpo)
    assert cantidad == 2
    resumen = f'HTTP {codigos}; reservas activas: {cantidad}'
    print(resumen)
    return resumen


def escenario_3():
    titulo(3, 'Rechazar tercera reserva diaria desde el agregado')
    cupo('memoria')


def escenario_4():
    titulo(4, 'Lista FIFO, vencimiento a los 15 minutos y aceptacion')
    lb = construir()
    r = reservar(lb, 'ana', 'cancha1-norte', clave='espera-original')
    for actor in ('beto', 'dani'):
        http(lb, 'POST', '/v2/espera', datos('cancha1-norte'), actor, esperado=201)
    cancelar(lb, 'ana', r['id'])
    primera = http(lb, 'GET', '/v2/ofertas', actor='beto', esperado=200).cuerpo[0]
    assert primera['estado'] == 'VIGENTE'
    http(lb, 'POST', '/sim/reloj', {'minutos': 15}, esperado=200)
    assert http(lb, 'GET', '/v2/ofertas', actor='beto', esperado=200).cuerpo[0]['estado'] == 'VENCIDA'
    segunda = http(lb, 'GET', '/v2/ofertas', actor='dani', esperado=200).cuerpo[0]
    assert segunda['estado'] == 'VIGENTE'
    http(lb, 'POST', '/v2/ofertas/' + segunda['id'] + '/aceptacion', actor='dani', esperado=201)
    assert http(lb, 'GET', '/v2/ofertas', actor='dani', esperado=200).cuerpo[0]['estado'] == 'ACEPTADA'
    drenar(lb)
    avisos_dani = [x['mensaje'] for x in metricas(lb)['entregados'] if x['destinatario'] == 'dani']
    assert not any('ya no esta disponible' in m for m in avisos_dani)
    print('OK: Beto vencido, Dani aceptada; Dani no recibe aviso de perdida.')


def escenario_5():
    titulo(5, '50 consultas, cache-aside e invalidacion')
    lb = construir()
    for _ in range(50):
        assert disponible(lb, 'sala101-norte') == ['sala101-norte', 'proyector-norte']
    m = metricas(lb)
    assert m['consultas_repositorio'] == 1 and m['hits'] == 49
    print('50 consultas: 1 al repositorio, 49 aciertos (98%).')
    reservar(lb, 'ana', 'sala101-norte', clave='cache')
    assert disponible(lb, 'sala101-norte') == ['proyector-norte']
    assert metricas(lb)['consultas_repositorio'] == 2
    http(lb, 'POST', '/sim/reloj', {'minutos': 1}, esperado=200)
    disponible(lb, 'sala101-norte')
    assert metricas(lb)['consultas_repositorio'] == 3
    print('OK: invalidacion y vencimiento TTL consultan fuente autoritativa.')


def escenario_6():
    titulo(6, 'SMS caido: reserva confirmada, reintento y DLQ')
    lb = construir()
    http(lb, 'POST', '/sim/proveedor', {'sede': 'sur', 'disponible': False}, esperado=200)
    reservar(lb, 'ana', 'sala101-sur', clave='sms1')
    assert metricas(lb)['avisos_pendientes'] == 1
    assert 'Reintento' in trabajador(lb)
    http(lb, 'POST', '/sim/proveedor', {'sede': 'sur', 'disponible': True}, esperado=200)
    assert trabajador(lb) == 'ENTREGADO + ACK'
    reservar(lb, 'beto', 'sala102-sur', clave='sms2')
    http(lb, 'POST', '/sim/proveedor', {'sede': 'sur', 'disponible': False}, esperado=200)
    for _ in range(2):
        assert 'Reintento' in trabajador(lb)
    assert trabajador(lb) == 'DLQ + ACK'
    m = metricas(lb)
    assert m['dlq'] == 1 and m['avisos_pendientes'] == 0 and m['reservas'] == 2
    assert m['entregados'][0]['canal'] == 'SMS'
    print('OK: dos reservas confirmadas; un aviso entregado, otro en DLQ.')


def escenario_7():
    titulo(7, 'Cobro idempotente: dos respuestas perdidas y 422')
    lb = construir()
    http(lb, 'POST', '/sim/pasarela', {'perder_respuestas': 2}, esperado=200)
    cuerpo = {'reserva_id': 'r-pago-7', 'titular_id': 'ana', 'centavos': 500}
    # La pasarela pierde sus dos primeras respuestas. También se simula la red HTTP.
    lb.perder_respuestas = 2
    for _ in range(2):
        try:
            http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'pago-7')
        except TimeoutError:
            print('  Cliente reintenta con la MISMA clave.')
        else:
            raise AssertionError('Debia perderse respuesta')
    resultado = http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'pago-7', 201).cuerpo
    assert resultado['estado'] == 'COBRADA'
    http(lb, 'POST', '/v2/pagos', cuerpo | {'centavos': 600}, 'ana', 'pago-7', 422)
    assert metricas(lb)['cargos'] == 1
    print('OK: un cargo real, respuesta repetida, cuerpo diferente = 422.')


def escenario_8():
    titulo(8, 'Cancelacion a tiempo y no-show: reembolso y retencion por cola')
    lb = construir()
    a = reservar(lb, 'ana', 'cancha1-norte', '18:00', clave='reembolso')
    b = reservar(lb, 'beto', 'cancha1-sur', '18:00', clave='retencion')
    cancelar(lb, 'ana', a['id'])
    http(lb, 'POST', '/sim/reloj', {'ahora': FECHA + 'T17:00:00'}, esperado=200)
    cancelar(lb, 'beto', b['id'], 'NO_SHOW')
    assert http(lb, 'GET', '/v2/pagos/' + a['id'], actor='ana', esperado=200).cuerpo['estado'] == 'COBRADA'
    assert metricas(lb)['pagos_pendientes'] == 2
    drenar(lb, 'pagos')
    assert http(lb, 'GET', '/v2/pagos/' + a['id'], actor='ana', esperado=200).cuerpo['estado'] == 'REEMBOLSADA'
    assert http(lb, 'GET', '/v2/pagos/' + b['id'], actor='beto', esperado=200).cuerpo['estado'] == 'RETENIDA'
    assert metricas(lb)['reembolsos'] == 1
    print('OK: Pagos cambia estados solo despues de consumir la cola.')


def escenario_9():
    titulo(9, 'API v1 y v2 sobre los mismos datos')
    lb = construir()
    a = http(lb, 'POST', '/v1/reservas', {'recurso_id': 'cancha1-norte', 'fecha': FECHA, 'hora': 18}, 'ana', esperado=201).cuerpo
    b = reservar(lb, 'ana', 'sala101-norte', '18:30', 90, clave='v2')
    en_v2 = http(lb, 'GET', '/v2/reservas/' + a['id'], actor='ana', esperado=200).cuerpo
    en_v1 = http(lb, 'GET', '/v1/reservas/' + b['id'], actor='ana', esperado=200).cuerpo
    assert en_v2['inicio'] == '18:00' and en_v2['duracion_min'] == 60
    assert en_v1['hora'] == 18 and en_v1['minuto_inicio'] == 30 and en_v1['duracion_min'] == 90
    print('OK: ambas representaciones conservan el mismo identificador.')


def escenario_10():
    titulo(10, 'Caida de una instancia durante reintento de cobro')
    lb = construir()
    cuerpo = {'reserva_id': 'r-pago-10', 'titular_id': 'ana', 'centavos': 500}
    lb.perder_respuestas = 1
    try:
        http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'pago-10')
    except TimeoutError:
        pass
    lb.caer_despues = True
    try:
        http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'pago-10')
    except TimeoutError:
        caida = lb.ultimo
        print('  Instancia caida:', caida)
    else:
        raise AssertionError('No se simulo caida')
    assert caida not in lb.health_checks() and len(lb.health_checks()) == 2
    http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'pago-10', 201)
    assert lb.ultimo != caida and metricas(lb)['cargos'] == 1
    print('OK: health checks excluyen la API caida; un unico cargo.')


def escenario_11():
    titulo(11, 'Mismo escenario de cupo con memoria y SQLite')
    a = cupo('memoria')
    b = cupo('sqlite')
    assert a == b
    print('OK: salida de negocio identica en ambos adaptadores:', a)


def regresiones():
    titulo('EXTRA A', 'Concurrencia real con dos hilos: solapamiento y limite diario')
    for tipo in ('memoria', 'sqlite'):
        lb = construir(tipo)
        barrera = Barrier(2)
        def competir(actor):
            barrera.wait()
            return http(lb, 'POST', '/v2/reservas', datos('cancha1-norte'), actor, 'hilo-' + actor).codigo
        with ThreadPoolExecutor(max_workers=2) as pool:
            codigos = list(pool.map(competir, ('ana', 'beto')))
        assert sorted(codigos) == [201, 409]
        reservar(lb, 'ana', 'sala101-norte', '09:00', clave='base')
        barrera = Barrier(2)
        def cupos(inicio):
            barrera.wait()
            return http(lb, 'POST', '/v2/reservas', datos('sala101-norte', inicio), 'ana', 'hilo-' + inicio).codigo
        with ThreadPoolExecutor(max_workers=2) as pool:
            codigos = list(pool.map(cupos, ('10:00', '11:00')))
        assert sorted(codigos) == [201, 409]
        print(f'OK {tipo}: exactamente una confirmacion en cada carrera.')

    titulo('EXTRA B', 'Prioridad efectiva y POST reservas idempotente')
    lb = construir()
    cuerpo = datos('cancha1-norte', '16:00')
    lote = [cuerpo | {'solicitante_id': 'ana'}, cuerpo | {'solicitante_id': 'capitan'}]
    r = http(lb, 'POST', '/v2/lotes', {'solicitudes': lote}, 'admin', esperado=200).cuerpo
    assert r[0]['solicitante_id'] == 'capitan' and r[0]['codigo'] == 201 and r[1]['codigo'] == 409
    a = reservar(lb, 'ana', 'cancha1-norte', '18:00', clave='misma')
    b = reservar(lb, 'ana', 'cancha1-norte', '18:00', clave='misma')
    assert a == b and metricas(lb)['cargos'] == 1
    reservar(lb, 'ana', 'cancha1-norte', '19:00', clave='misma', esperado=422)
    print('OK: prioridad cambia ganador y el reintento no duplica reservas ni cobros.')

    titulo('EXTRA C', 'Builder, Prototype, sedes y anulacion real')
    lb = construir()
    reservar(lb, 'ana', 'cancha1-sur', '06:00', clave='horario', esperado=422)
    serie = datos('cancha1-norte', '10:00') | {'semanas': 2, 'equipo': ['balon-norte'], 'notas': 'Entrenamiento'}
    http(lb, 'POST', '/v2/recurrentes', serie, 'capitan', esperado=201)
    antes = metricas(lb)['reservas']
    conflicto = datos('cancha1-norte', '10:00', fecha='2027-01-05') | {'semanas': 2}
    # Inicio anterior al reloj no demuestra choque semana 2; usar otro recurso y fecha futura.
    reservar(lb, 'ana', 'mitad-a-sur', '15:00', fecha='2027-01-19', clave='choque')
    antes = metricas(lb)['reservas']
    conflicto = datos('principal-sur', '15:00') | {'semanas': 2}
    rechazada = http(lb, 'POST', '/v2/recurrentes', conflicto, 'capitan', esperado=409)
    assert 'Semana 2' in rechazada.cuerpo['error'] and metricas(lb)['reservas'] == antes
    assert 'principal-sur' in disponible(lb, 'principal-sur', '15:00')
    clone = http(lb, 'POST', '/sim/prototype', esperado=200).cuerpo
    assert clone == {'plantilla': ['red'], 'clon': ['red', 'balon']}
    a = reservar(lb, 'ana', 'cancha1-norte', '18:00', clave='bloqueo')
    http(lb, 'POST', '/v2/bloqueos', {'motivo': 'Torneo', 'inicio': '18:00', 'fin': '19:00', 'equipo': ['red'], 'canchas': ['cancha1-norte', 'cancha1-sur'], 'fechas': [FECHA]}, 'admin', esperado=201)
    assert http(lb, 'GET', '/v2/reservas/' + a['id'], actor='ana', esperado=200).cuerpo['estado'] == 'ANULADA'
    drenar(lb, 'pagos')
    assert http(lb, 'GET', '/v2/pagos/' + a['id'], actor='ana', esperado=200).cuerpo['estado'] == 'REEMBOLSADA'
    drenar(lb)
    canales = {m['canal'] for m in metricas(lb)['entregados']}
    assert canales == {'EMAIL', 'SMS'}
    print('OK: serie atomica, clon independiente, bloqueo anula y reembolsa, canales por sede.')

    titulo('EXTRA D', 'Politicas de cancelacion, suspension, oferta invalidada y permisos')
    lb = construir()
    c = reservar(lb, 'capitan', 'cancha1-norte', clave='capitan')
    cancelar(lb, 'capitan', c['id'], 'NO_SHOW')
    for i, recurso in enumerate(('sala101-norte', 'sala102-norte', 'sala201-norte')):
        r = reservar(lb, 'ana', recurso, '09:00', clave=f'ns{i}')
        cancelar(lb, 'ana', r['id'], 'NO_SHOW')
    reservar(lb, 'ana', 'sala101-norte', '12:00', clave='suspendida', esperado=409)
    r = reservar(lb, 'beto', 'sala101-sur', '18:00', clave='directa1')
    http(lb, 'DELETE', '/v2/reservas/' + r['id'], actor='dani', esperado=403)
    for actor in ('dani', 'eva'):
        http(lb, 'POST', '/v2/espera', datos('sala101-sur'), actor, esperado=201)
    cancelar(lb, 'beto', r['id'])
    oferta = http(lb, 'GET', '/v2/ofertas', actor='dani', esperado=200).cuerpo[0]
    directa = reservar(lb, 'luis', 'sala101-sur', clave='directa2')
    assert http(lb, 'GET', '/v2/ofertas', actor='dani', esperado=200).cuerpo[0]['estado'] == 'CERRADA_POR_OCUPACION'
    http(lb, 'POST', '/v2/ofertas/' + oferta['id'] + '/aceptacion', actor='dani', esperado=409)
    http(lb, 'POST', '/v2/anulaciones/' + directa['id'], {'motivo': 'Mantenimiento'}, 'admin', esperado=200)
    assert http(lb, 'GET', '/v2/ofertas', actor='eva', esperado=200).cuerpo[0]['estado'] == 'VIGENTE'
    print('OK: no-shows, suspension, permisos y cierre de oferta por reserva directa.')


if __name__ == '__main__':
    for escenario in (escenario_1, escenario_2, escenario_3, escenario_4, escenario_5, escenario_6, escenario_7, escenario_8, escenario_9, escenario_10, escenario_11):
        escenario()
    regresiones()
    print('\nVALIDACION COMPLETA: 11 escenarios obligatorios y 4 bloques de regresion superados.')
