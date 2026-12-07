"""La antigua ReservaFacade se divide en casos de uso coordinados por este servicio.
Los puertos se inyectan: este archivo no conoce HTTP, SQLite ni proveedores.
"""
from datetime import datetime, timedelta, date, time
from copy import deepcopy
from uuid import uuid4, uuid5, NAMESPACE_URL
from dominio.reservas import (FranjaHoraria, ErrorDominio, ReservaFactory, Configuracion,
    ReservaRecurrenteBuilder, PlantillaBloqueo, GrupoDeRecursos, EspacioSimple,
    SalaEstudio, Administrador)
from dominio.espera import ListaDeEsperaConPlazo
from puertos import PuertoReservas, PuertoVencimientos
from casos_de_uso.idempotencia import firma_cuerpo, registrar, guardar


class CasosDeUsoReservas(PuertoReservas, PuertoVencimientos):
    def __init__(self, repositorio, reloj, cache, cola, pagos):
        self.repo, self.reloj, self.cache, self.cola, self.pagos = repositorio, reloj, cache, cola, pagos
        self.factory = ReservaFactory()

    def _recurso(self, e, recurso_id):
        r = e['catalogo'].encontrar(recurso_id)
        if r is None:
            raise ErrorDominio('Recurso inexistente', 404)
        return r

    def _solicitante(self, e, actor_id):
        if actor_id not in e['solicitantes']:
            raise ErrorDominio('Solicitante no autorizado', 403)
        return e['solicitantes'][actor_id]

    def _admin(self, e, actor_id):
        if actor_id not in e['administradores']:
            raise ErrorDominio('Administrador no autorizado', 403)
        return e['administradores'][actor_id]

    def _calendarios(self, e):
        return {c.recurso_id: c for nodo in e['catalogo'].nodos() for c in nodo.calendarios()}

    def _franja_valida(self, e, r, franja):
        if not r.calendarios() or not getattr(r, 'habilitado', False):
            raise ErrorDominio('Recurso no reservable')
        if not e['sedes'][r.sede_id].estaEnHorario(franja.inicio, franja.fin):
            raise ErrorDominio('Fuera de horario de sede', 422)
        if r.tipo == 'cancha' and (franja.inicio.minute or franja.fin.minute):
            raise ErrorDominio('Cancha: horas completas', 422)
        if r.tipo == 'sala' and (franja.inicio.minute not in (0, 30) or franja.duracion_min() not in (30, 60, 90)):
            raise ErrorDominio('Sala: inicio en punto/media y duracion 30/60/90', 422)
        if any(not getattr(self._recurso(e, c.recurso_id), 'habilitado', False) for c in r.calendarios()):
            raise ErrorDominio('Componente no habilitado')

    def _libre(self, e, recurso_id, franja):
        r = self._recurso(e, recurso_id)
        try:
            self._franja_valida(e, r, franja)
        except ErrorDominio:
            return False
        return all(c.esta_disponible(franja) for c in r.calendarios())

    def _validar(self, e, solicitante, r, franja, pasos=None):
        if pasos:
            print(f'  {pasos[0]}. Consultar puedeReservar')
        if not solicitante.puedeReservar(self.reloj.ahora()):
            raise ErrorDominio('Solicitante suspendido')
        if franja.inicio <= self.reloj.ahora():
            raise ErrorDominio('Franja ya iniciada', 422)
        if pasos:
            print(f'  {pasos[1]}. Validar horario y duracion')
        self._franja_valida(e, r, franja)
        if pasos and pasos[2] == '6':
            print('  5. Prioridad: solicitud individual, no revocar confirmadas')
        if pasos:
            print(f'  {pasos[2]}. Comprobar solapamiento, bloqueos y cupo en primaria')
        candidata = self.factory.crearReserva(solicitante, r.id, franja, solicitante.tienePrioridad(franja.inicio))
        for c in r.calendarios():
            c.validar(candidata)
        return candidata

    def _aviso(self, e, recurso_id, destinatario, mensaje):
        r = self._recurso(e, recurso_id)
        return {'sede': r.sede_id, 'destinatario': destinatario, 'mensaje': mensaje}

    def _outbox(self, e, eventos=(), avisos=(), pagos=(), flujo=None):
        e['outbox'].append({'eventos': list(eventos), 'avisos': list(avisos), 'pagos': list(pagos), 'flujo': flujo})

    def _eventos(self, r, franja, tipo, oferta_id=None):
        return [(tipo, c.recurso_id, franja, oferta_id) for c in r.calendarios()]

    def _confirmar(self, e, solicitante, r, franja, reserva_id=None, oferta_id=None, lista=None):
        es_oferta = lista is not None
        pasos = ('3', '3', '3') if es_oferta else ('3', '4', '6') if r.tipo == 'cancha' else ('2', '3', '4')
        candidata = self._validar(e, solicitante, r, franja, pasos)
        if reserva_id:
            candidata.id = reserva_id
        candidata.oferta_id = oferta_id
        paso_cobro = 4 if es_oferta else 7 if r.tipo == 'cancha' else 5
        print(f'  {paso_cobro}. Crear candidata y verificar garantia')
        if solicitante.rol == 'estudiante' and r.tipo == 'cancha':
            self.pagos.cobrar(candidata.id, solicitante.id, Configuracion().garantia_centavos, 'garantia:' + candidata.id)
        else:
            print(f'  {paso_cobro}. Exenta de garantia')
        for c in r.calendarios():
            c.reservar(candidata)
        if lista is not None:
            lista.aceptar(oferta_id, solicitante.id, self.reloj.ahora())
            print('  5. Oferta ACEPTADA antes del evento ocupada')
        print(f"  {5 if es_oferta or r.tipo != 'cancha' else 8}. Reserva registrada; preparar persistencia atomica y outbox")
        self._outbox(e, self._eventos(r, franja, 'ocupada', oferta_id),
                     [self._aviso(e, r.id, solicitante.id, 'Reserva confirmada ' + candidata.id)], flujo='3.10' if es_oferta else '3.1' if r.tipo == 'cancha' else '3.11')
        return candidata

    def operacion(self):
        # Serializa la solicitud y el despacho posterior; no expone el repositorio.
        return self.repo.operacion()

    def crear_idempotente(self, actor_id, clave, cuerpo, solicitud, error=None):
        """Devuelve código y datos de aplicación, sin depender de HTTP."""
        firma = firma_cuerpo(actor_id, cuerpo)
        rid = str(uuid5(NAMESPACE_URL, 'reservau:' + actor_id + ':' + clave)) if clave else str(uuid4())
        with self.repo.operacion():
            if clave is not None:
                anterior = registrar(self.repo, clave, firma)
                if anterior is not None:
                    print('  2b. Reintento: respuesta guardada')
                    return anterior
                with self.repo.transaccion() as e:
                    pendiente = e.setdefault('compensaciones', {}).get(clave)
                if pendiente is not None:
                    return self._cerrar_creacion(clave, firma, rid, pendiente)
            try:
                if error is not None:
                    raise ErrorDominio(error[1], error[0])
                with self.repo.transaccion() as e:
                    reserva = self.reservar(dict(solicitud, reserva_id=rid))
                    paso = 10 if self._recurso(e, reserva.recurso_id).tipo == 'cancha' else 7
                    resultado = (201, reserva, paso)
                    if clave is not None:
                        guardar(e, clave, firma, resultado)
            except ErrorDominio as exc:
                resultado = (exc.codigo, {'error': str(exc)}, None)
                if exc.codigo < 500 and clave is not None:
                    # Guardar decisión antes de compensar: nunca volver a intentar
                    # confirmar esta reserva después de iniciar un reembolso.
                    with self.repo.transaccion() as e:
                        e.setdefault('compensaciones', {})[clave] = resultado
                    return self._cerrar_creacion(clave, firma, rid, resultado)
                if exc.codigo >= 500 and clave is None:
                    # Sin clave de cliente no se promete replay. Intentar revertir
                    # el cargo incierto para evitar retener dinero sin reserva.
                    try:
                        self.pagos.compensar_cobro(rid)
                    except (ConnectionError, TimeoutError):
                        print('  Compensacion requiere reconciliacion de ' + rid)
            self.procesar_eventos()
            return resultado

    def _cerrar_creacion(self, clave, firma, rid, resultado):
        try:
            self.pagos.compensar_cobro(rid)
        except (ConnectionError, TimeoutError):
            return 503, {'error': 'Compensacion pendiente; reintentar misma clave'}, None
        with self.repo.transaccion() as e:
            guardar(e, clave, firma, resultado)
            e.setdefault('compensaciones', {}).pop(clave, None)
        return resultado

    def reservar(self, solicitud):
        with self.repo.transaccion() as e:
            s = self._solicitante(e, solicitud['solicitante_id'])
            r = self._recurso(e, solicitud['recurso_id'])
            return self._confirmar(e, s, r, solicitud['franja'], solicitud.get('reserva_id'))

    def reservar_con_prioridad(self, solicitudes):
        with self.repo.transaccion() as e:
            ordenadas = sorted(solicitudes, key=lambda s: self._solicitante(e, s['solicitante_id']).tienePrioridad(s['franja'].inicio), reverse=True)
        resultados = []
        # Cada solicitud es una operación independiente; las ya confirmadas no se revocan.
        with self.repo.operacion():
            for solicitud in ordenadas:
                try:
                    r = self.reservar(solicitud)
                    resultados.append({'solicitante_id': r.solicitante_id, 'codigo': 201, 'id': r.id})
                except ErrorDominio as exc:
                    resultados.append({'solicitante_id': solicitud['solicitante_id'], 'codigo': exc.codigo, 'error': str(exc)})
        return resultados

    def _reservas(self, e):
        por_id = {}
        for c in self._calendarios(e).values():
            for r in c.obtener_reservas():
                por_id[r.id] = r
        return list(por_id.values())

    def _buscar_reserva(self, e, reserva_id):
        for r in self._reservas(e):
            if r.id == reserva_id:
                return r
        raise ErrorDominio('Reserva inexistente', 404)

    def obtener(self, reserva_id, actor_id):
        with self.repo.transaccion() as e:
            r = self._buscar_reserva(e, reserva_id)
            if r.solicitante_id != actor_id and actor_id not in e['administradores']:
                raise ErrorDominio('Reserva ajena', 403)
            return r

    def mis_reservas(self, actor_id):
        with self.repo.transaccion() as e:
            self._solicitante(e, actor_id)
            return [r for r in self._reservas(e) if r.solicitante_id == actor_id]

    def _cancelar(self, e, reserva_id, actor_id, motivo=None, inasistencia=False):
        print('  2. Buscar reserva autoritativa y validar propietario/estado')
        r = self._buscar_reserva(e, reserva_id)
        if motivo is not None or inasistencia:
            self._admin(e, actor_id)
        elif not r.perteneceASolicitante(actor_id):
            raise ErrorDominio('Reserva ajena', 403)
        recurso = self._recurso(e, r.recurso_id)
        momento = self.reloj.ahora()
        resultados = []
        if r.estado != 'CONFIRMADA':
            raise ErrorDominio('Reserva en estado final')
        print('  3. Reserva delega clasificacion a PoliticaCancelacion')
        for c in recurso.calendarios():
            if inasistencia:
                resultados.append(c.registrarInasistencia(reserva_id, momento))
            else:
                resultados.append(c.cancelar(reserva_id, actor_id, momento, motivo))
        estado = resultados[0]
        print(f'  4. CalendarioDeRecurso actualizado: {estado}')
        if estado == 'NO_SHOW':
            s = self._solicitante(e, r.solicitante_id)
            total = s.registrarNoShow(momento)
            print(f'  4a. NO_SHOW {total}; suspendido={s.estaSuspendido(momento)}')
        eventos = [('liberada', c.recurso_id, r.franja, None) for c in recurso.calendarios() if c.esta_disponible(r.franja)]
        pagos = [{'reserva_id': r.id, 'resultado': estado}] if recurso.tipo == 'cancha' and r.rol == 'estudiante' else []
        self._outbox(e, eventos, [self._aviso(e, r.recurso_id, r.solicitante_id, 'Reserva ' + estado)], pagos, flujo='3.2')
        print('      Preparar persistencia atomica de cancelacion y outbox')
        return {'id': r.id, 'estado': estado}

    def cancelar(self, reserva_id, actor_id, motivo=None):
        with self.repo.transaccion() as e:
            return self._cancelar(e, reserva_id, actor_id, motivo)

    def registrar_inasistencia(self, reserva_id, actor_id):
        with self.repo.transaccion() as e:
            return self._cancelar(e, reserva_id, actor_id, inasistencia=True)

    def finalizar(self, reserva_id, actor_id):
        with self.repo.transaccion() as e:
            self._admin(e, actor_id)
            r = self._buscar_reserva(e, reserva_id)
            for c in self._recurso(e, r.recurso_id).calendarios():
                c.finalizar(r.id, self.reloj.ahora())
            return {'id': r.id, 'estado': 'COMPLETADA'}

    def buscar_disponibilidad(self, recurso_id, franja):
        clave = (recurso_id, franja)
        with self.repo.operacion():
            print('  3. Consultar cache-aside')
            resultado = self.cache.obtener(clave, self.reloj.ahora())
            if resultado is not None:
                print('  3a. HIT vigente: recuperar respuesta almacenada')
                print('  6. Mostrar disponibilidad')
                return resultado
            with self.repo.transaccion() as e:
                r = self._recurso(e, recurso_id)
                print('  4. MISS; recorrer Composite en repositorio')
                libres = self.repo.consultar_disponibilidad(e, r, franja)
                # El recorrido es polimórfico; el filtro aplica reglas de franja/sede.
                resultado = [rid for rid in libres if self._libre(e, rid, franja)]
            self.cache.guardar(clave, resultado, self.reloj.ahora())
            print('  5. Guardar resultado con TTL')
            print('  6. Mostrar disponibilidad')
            return resultado

    def unirse(self, actor_id, recurso_id, franja):
        with self.repo.transaccion() as e:
            self._solicitante(e, actor_id)
            r = self._recurso(e, recurso_id)
            self._franja_valida(e, r, franja)
            print('  2. Verificar franja y disponibilidad autoritativa')
            if self._libre(e, recurso_id, franja):
                raise ErrorDominio('Franja libre: reservar directamente')
            clave = (recurso_id, franja)
            lista = e['espera'].setdefault(clave, ListaDeEsperaConPlazo(recurso_id, franja))
            print('  3. Verificar que no exista entrada u oferta vigente')
            nueva = lista.anotar(actor_id)
            print('  4. Anotar FIFO' if nueva else '  3a. Inscripcion ya existente')
            print('  5. Informar ingreso a la lista')
            return {'inscrito': True, 'nuevo': nueva}

    def _ofrecer_siguiente(self, e, lista, avisos=None):
        if not self._libre(e, lista.recurso_id, lista.franja) or lista.franja.inicio <= self.reloj.ahora():
            return
        while True:
            entrada = lista.siguiente()
            if entrada is None:
                return
            try:
                s = self._solicitante(e, entrada.estudiante_id)
                self._validar(e, s, self._recurso(e, lista.recurso_id), lista.franja)
            except ErrorDominio:
                # No crear una oferta que no podría aceptarse; avanzar FIFO.
                lista.retirar_siguiente()
                aviso = self._aviso(e, lista.recurso_id, entrada.estudiante_id, 'No puedes tomar la franja: regla incumplida')
                if avisos is None:
                    self.cola.publicar(e, 'avisos', aviso)
                else:
                    avisos.append(aviso)
                continue
            oferta = lista.ofrecer_siguiente(self.reloj.ahora())
            print(f'      Oferta a {oferta.estudiante_id}; vence {oferta.vence_en:%H:%M}')
            aviso = self._aviso(e, lista.recurso_id, oferta.estudiante_id, f'Tienes 15 minutos para aceptar {oferta.id}')
            if avisos is None:
                self.cola.publicar(e, 'avisos', aviso)
            else:
                avisos.append(aviso)
            return

    def revisar_vencidas(self):
        with self.repo.transaccion() as e:
            for lista in e['espera'].values():
                for oferta in lista.revisar_vencidas(self.reloj.ahora()):
                    print(f'  Oferta de {oferta.estudiante_id}: VENCIDA')
                    self.cola.publicar(e, 'avisos', self._aviso(e, lista.recurso_id, oferta.estudiante_id, 'Vencio tu oferta'))
                self._ofrecer_siguiente(e, lista)

    def _buscar_oferta(self, e, oferta_id):
        for lista in e['espera'].values():
            oferta = lista.obtener(oferta_id)
            if oferta:
                return lista, oferta
        raise ErrorDominio('Oferta inexistente', 404)

    def consultar_ofertas(self, actor_id):
        with self.repo.transaccion() as e:
            self._solicitante(e, actor_id)
            return [{'id': o.id, 'estado': o.estado, 'recurso_id': l.recurso_id, 'vence_en': o.vence_en.isoformat()} for l in e['espera'].values() for o in l.ofertas() if o.estudiante_id == actor_id]

    def aceptar(self, oferta_id, actor_id):
        # Las transiciones por vencimiento se confirman aunque aceptar se rechace.
        with self.repo.operacion():
            with self.repo.transaccion() as e:
                lista, oferta = self._buscar_oferta(e, oferta_id)
                if oferta.estudiante_id != actor_id:
                    raise ErrorDominio('Oferta ajena', 403)
            self.revisar_vencidas()
            with self.repo.transaccion() as e:
                lista, oferta = self._buscar_oferta(e, oferta_id)
                if oferta.estado != 'VIGENTE':
                    raise ErrorDominio('Oferta no vigente')
                print('  2. Titular y plazo validos')
                return self._confirmar(e, self._solicitante(e, actor_id), self._recurso(e, lista.recurso_id), lista.franja,
                    str(uuid5(NAMESPACE_URL, 'oferta:' + oferta_id)), oferta_id, lista)

    def procesar_eventos(self):
        # Cada entrada de outbox se consume despues del commit de la reserva.
        # Observer funciona en el proceso; la cola transporta mensajes externos.
        with self.repo.operacion():
            while self.repo.hay_eventos():
                with self.repo.transaccion() as e:
                    if not e['outbox']:
                        return
                    entrada = e['outbox'][0]
                    calendarios = self._calendarios(e)
                    flujo = entrada.get('flujo')
                    eventos = entrada['eventos']
                    avisos_observadores = []
                    if flujo == '3.2':
                        print('  5. Commit OK; emitir liberada solo en calendarios libres')
                        print('  6. ListaDeEsperaConPlazo: ofrecer siguiente si corresponde')
                    elif flujo in ('3.1', '3.10', '3.11', '3.5', '3.6'):
                        print(f'  {9 if flujo == "3.1" else 6}. Commit OK; emitir eventos, actualizar observadores y encolar avisos')
                    else:
                        print('  Commit OK; despachar eventos')
                    # Primero todas las listas de espera; después toda la caché,
                    # incluso cuando una reserva lógica afecta dos calendarios.
                    for tipo, rid, franja, oferta_id in eventos:
                        c = deepcopy(calendarios[rid])
                        for lista in e['espera'].values():
                            if rid in [x.recurso_id for x in self._recurso(e, lista.recurso_id).calendarios()]:
                                c.suscribir(tipo, lista)
                        for obs, resultado in c.emitir(tipo, franja, oferta_id):
                            if tipo == 'liberada' and resultado:
                                self._ofrecer_siguiente(e, obs, avisos_observadores)
                            elif tipo == 'ocupada':
                                for oferta in resultado:
                                    avisos_observadores.append(self._aviso(e, obs.recurso_id, oferta.estudiante_id, 'La franja ya no esta disponible'))
                    if flujo == '3.2':
                        print('  7. CacheDeDisponibilidad: invalidar consultas afectadas')
                    for tipo, rid, franja, oferta_id in eventos:
                        c = deepcopy(calendarios[rid])
                        c.suscribir(tipo, self.cache)
                        for _ in c.emitir(tipo, franja, oferta_id):
                            pass
                    for aviso in avisos_observadores + entrada['avisos']:
                        self.cola.publicar(e, 'avisos', aviso)
                    for pago in entrada['pagos']:
                        self.cola.publicar(e, 'pagos', pago)
                    e['outbox'].pop(0)
                    print('  8. Avisos y resultado de cancelacion publicados en cola' if flujo == '3.2' else '      Avisos y resultados publicados en cola')

    def reservar_recurrente(self, solicitud, semanas, equipos, notas):
        with self.repo.transaccion() as e:
            s = self._solicitante(e, solicitud['solicitante_id'])
            if s.rol != 'capitan':
                raise ErrorDominio('Solo capitan', 403)
            r = self._recurso(e, solicitud['recurso_id'])
            if r.tipo != 'cancha':
                raise ErrorDominio('Recurrencia requiere cancha', 422)
            serie = ReservaRecurrenteBuilder(s, r.id, solicitud['franja']).conSemanas(semanas).conEquipo(equipos).conNotas(notas).construir()
            candidatas = serie.crearSerie(self.factory)
            resultado = []
            for numero, candidata in enumerate(candidatas, 1):
                print(f'  4. Verificar semana {numero}')
                for rid in [r.id] + serie.equipoPrestado:
                    try:
                        recurso = self._recurso(e, rid)
                        if rid != r.id and (recurso.tipo != 'equipo' or recurso.sede_id != r.sede_id):
                            raise ErrorDominio('Equipo invalido o de otra sede', 422)
                        reserva = self._validar(e, s, recurso, candidata.franja)
                        for c in recurso.calendarios():
                            c.reservar_serie([reserva])
                        resultado.append(reserva)
                        self._outbox(e, self._eventos(recurso, candidata.franja, 'ocupada'), [self._aviso(e, rid, s.id, 'Reserva recurrente confirmada')], flujo='3.5')
                    except ErrorDominio as error:
                        raise ErrorDominio(f'Semana {numero}, recurso {rid}: {error}', error.codigo)
            e['series'][serie.id] = {'serie': deepcopy(serie), 'reservas': [x.id for x in resultado]}
            print('  5. Confirmar toda la serie y equipos en un commit')
            return {'id': serie.id, 'reservas': [x.id for x in resultado], 'semanas': semanas, 'notas': serie.notas, 'equipo': serie.equipoPrestado}

    def bloquear(self, actor_id, plantilla, canchas, fechas):
        with self.repo.transaccion() as e:
            self._admin(e, actor_id)
            bloqueos = plantilla.aplicarMultiples(canchas, fechas)
            afectados = {}
            for bloqueo in bloqueos:
                r = self._recurso(e, bloqueo.recurso_id)
                self._franja_valida(e, r, bloqueo.franja)
                if r.tipo != 'cancha':
                    raise ErrorDominio('Bloqueo debe ser de cancha', 422)
                print(f'  3. Clon independiente: {r.id} {bloqueo.franja.inicio:%Y-%m-%d}')
                print('  4. Buscar reservas confirmadas superpuestas')
                print('  5. Aplicar bloqueo y anular afectadas')
                for c in r.calendarios():
                    for reserva in c.bloquear(bloqueo):
                        afectados[reserva.id] = reserva
                self._outbox(e, self._eventos(r, bloqueo.franja, 'ocupada'), flujo='3.6')
            for reserva in afectados.values():
                r = self._recurso(e, reserva.recurso_id)
                for c in r.calendarios():
                    if any(x.id == reserva.id and x.estado == 'CONFIRMADA' for x in c.obtener_reservas()):
                        c.cancelar(reserva.id, actor_id, self.reloj.ahora(), 'Bloqueo administrativo')
                eventos = [('liberada', c.recurso_id, reserva.franja, None) for c in r.calendarios() if c.esta_disponible(reserva.franja)]
                pagos = [{'reserva_id': reserva.id, 'resultado': 'ANULADA'}] if r.tipo == 'cancha' and reserva.rol == 'estudiante' else []
                self._outbox(e, eventos, [self._aviso(e, r.id, reserva.solicitante_id, 'Anulada por bloqueo')], pagos, flujo='3.6')
            return {'bloqueos': len(bloqueos), 'anuladas': list(afectados)}

    def gestionar_recursos(self, actor_id, datos):
        with self.repo.transaccion() as e:
            admin = self._admin(e, actor_id)
            if datos.get('accion') == 'habilitar':
                r = self._recurso(e, datos['recurso_id'])
                if not r.calendarios():
                    raise ErrorDominio('No reservable', 422)
                admin.gestionar_cancha(r, bool(datos['habilitado']))
            else:
                padre = self._recurso(e, datos['padre_id'])
                if e['catalogo'].encontrar(datos['id']):
                    raise ErrorDominio('Id repetido', 422)
                tipo = datos['tipo']
                if tipo == 'grupo':
                    r = GrupoDeRecursos(datos['id'], datos['nombre'])
                else:
                    if datos['sede_id'] not in e['sedes'] or tipo not in ('sala', 'cancha', 'equipo'):
                        raise ErrorDominio('Tipo o sede invalida', 422)
                    r = SalaEstudio(datos['id'], datos['nombre'], datos['sede_id']) if tipo == 'sala' else EspacioSimple(datos['id'], datos['nombre'], tipo, datos['sede_id'])
                if not hasattr(padre, 'agregar'):
                    raise ErrorDominio('Padre no admite hijos', 422)
                padre.agregar(r)
        self.cache.limpiar()
        return {'actualizado': True}

    def reporte(self, actor_id, sede_id, desde):
        with self.repo.transaccion() as e:
            if actor_id not in e['administradores'] and actor_id != 'deportes':
                raise ErrorDominio('No autorizado', 403)
            if sede_id not in e['sedes']:
                raise ErrorDominio('Sede inexistente', 404)
            reservas = [r for r in self._reservas(e) if self._recurso(e, r.recurso_id).sede_id == sede_id and desde <= r.franja.inicio.date() < desde + timedelta(days=7) and r.estado in ('CONFIRMADA', 'COMPLETADA')]
            return {'sede': sede_id, 'semana': desde.isoformat(), 'reservas': len(reservas), 'minutos_reservados': sum(r.franja.duracion_min() for r in reservas)}

    def contenido(self, recurso_id):
        with self.repo.transaccion() as e:
            r = self._recurso(e, recurso_id)
            return {'id': r.id, 'foto': f'/estaticos/{r.id}.jpg', 'mapa': f'/estaticos/mapa-{getattr(r, "sede_id", r.id)}.png'}
