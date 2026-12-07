"""Único lugar que conecta adaptadores concretos y puertos."""
from datetime import datetime
from dominio.reservas import (GrupoDeRecursos, EspacioSimple, SalaEstudio, CanchaDivisible,
    MitadCancha, Sede, Estudiante, Capitan, Administrador, PlantillaBloqueo, ErrorDominio)
from adaptadores.repositorios import RepositorioEnMemoria, RepositorioSqlite, RepositorioPagosEnMemoria
from adaptadores.infraestructura import (RelojSimulado, CacheDeDisponibilidad, ColaEnMemoria,
    FabricaCampusNorte, FabricaCampusSur, PasarelaSimulada)
from adaptadores.pagos import AdaptadorPagosLocal
from adaptadores.http import ApiHttp, BalanceadorRoundRobin
from adaptadores.trabajadores import TrabajadorNotificaciones, ConsumidorPagos
from casos_de_uso.reservas import CasosDeUsoReservas
from casos_de_uso.pagos import CasosDeUsoPagos


def estado_inicial(fabricas):
    raiz = GrupoDeRecursos('universidad', 'ReservaU')
    for sede_id in ('norte', 'sur'):
        campus = GrupoDeRecursos(sede_id, 'Campus ' + sede_id.title())
        deportivo = GrupoDeRecursos('deportivo-' + sede_id, 'Complejo deportivo')
        biblioteca = GrupoDeRecursos('biblioteca-' + sede_id, 'Biblioteca')
        piso = GrupoDeRecursos('piso1-' + sede_id, 'Piso 1')
        piso2 = GrupoDeRecursos('piso2-' + sede_id, 'Piso 2')
        sala = SalaEstudio('sala101-' + sede_id, 'Sala 101', sede_id)
        sala.agregar(EspacioSimple('proyector-' + sede_id, 'Proyector', 'equipo', sede_id))
        piso.agregar(sala)
        piso.agregar(SalaEstudio('sala102-' + sede_id, 'Sala 102', sede_id))
        piso2.agregar(SalaEstudio('sala201-' + sede_id, 'Sala 201', sede_id))
        biblioteca.agregar(piso)
        biblioteca.agregar(piso2)
        deportivo.agregar(EspacioSimple('cancha1-' + sede_id, 'Cancha 1', 'cancha', sede_id))
        deportivo.agregar(CanchaDivisible('principal-' + sede_id, 'Cancha principal',
            MitadCancha('mitad-a-' + sede_id, 'Mitad A', sede_id), MitadCancha('mitad-b-' + sede_id, 'Mitad B', sede_id)))
        for equipo in ('balon', 'red', 'chaleco'):
            deportivo.agregar(EspacioSimple(equipo + '-' + sede_id, equipo.title(), 'equipo', sede_id))
        campus.agregar(deportivo)
        campus.agregar(biblioteca)
        raiz.agregar(campus)
    return {'catalogo': raiz, 'sedes': {k: Sede(k, 'Campus ' + k.title(), f.crearValidador()) for k, f in fabricas.items()},
        'solicitantes': {**{n: Estudiante(n) for n in ('ana', 'beto', 'dani', 'eva', 'luis', 'maria')}, 'capitan': Capitan('capitan')},
        'administradores': {'admin': Administrador('admin')}, 'series': {}, 'espera': {}, 'idempotencia': {}, 'outbox': [],
        'colas': {'avisos': [], 'pagos': []}, 'dlq': []}


class ControlesSimulacion:
    """Control del entorno de laboratorio a través de HTTP simulado /sim.
    No forma parte del contrato REST público en producción.
    """
    def __init__(self, repo, reloj, cache, notificadores, pasarela, reservas, trabajador, consumidor):
        self.repo, self.reloj, self.cache, self.notificadores, self.pasarela = repo, reloj, cache, notificadores, pasarela
        self.reservas, self.trabajador, self.consumidor = reservas, trabajador, consumidor

    def ejecutar(self, metodo, ruta, b):
        if metodo == 'POST' and ruta == '/sim/reloj':
            if 'ahora' in b:
                self.reloj.fijar(datetime.fromisoformat(b['ahora']))
                self.cache.limpiar()
            else:
                self.reloj.avanzar(b['minutos'])
            self.reservas.revisar_vencidas()
            return {'ahora': self.reloj.ahora().isoformat()}
        if metodo == 'POST' and ruta == '/sim/proveedor':
            self.notificadores[b['sede']].disponible = b['disponible']
            return {'disponible': b['disponible']}
        if metodo == 'POST' and ruta == '/sim/pasarela':
            self.pasarela.perder_respuestas = b.get('perder_respuestas', 0)
            return {'configurado': True}
        if metodo == 'POST' and ruta == '/sim/trabajador':
            return {'resultado': self.trabajador.procesar() if b['canal'] == 'avisos' else self.consumidor.procesar()}
        if metodo == 'GET' and ruta == '/sim/metricas':
            with self.repo.transaccion() as e:
                return {'consultas_repositorio': self.repo.consultas, 'hits': self.cache.aciertos, 'misses': self.cache.fallos,
                    'avisos_pendientes': len(e['colas']['avisos']), 'pagos_pendientes': len(e['colas']['pagos']), 'dlq': len(e['dlq']),
                    'cargos': len(self.pasarela.cargos), 'reembolsos': len(self.pasarela.reembolsos),
                    'entregados': [m for n in self.notificadores.values() for m in n.entregados],
                    'reservas': len(self.reservas._reservas(e))}
        if metodo == 'POST' and ruta == '/sim/prototype':
            from datetime import time, date
            plantilla = PlantillaBloqueo('Torneo', time(18), time(19), ['red'])
            clon = plantilla.clonar('cancha1-norte', date(2027, 1, 12))
            clon.equipo.append('balon')
            return {'plantilla': plantilla.equipo, 'clon': clon.equipo}
        raise ErrorDominio('Ruta de simulacion inexistente', 404)


def construir(tipo='memoria', ruta=':memory:'):
    fabricas = {'norte': FabricaCampusNorte(), 'sur': FabricaCampusSur()}
    inicial = estado_inicial(fabricas)
    repo = RepositorioEnMemoria(inicial) if tipo == 'memoria' else RepositorioSqlite(ruta, inicial)
    reloj = RelojSimulado(datetime(2027, 1, 12, 8))
    cache, cola, pasarela = CacheDeDisponibilidad(30), ColaEnMemoria(), PasarelaSimulada()
    notificadores = {k: f.crearNotificador() for k, f in fabricas.items()}
    pagos = CasosDeUsoPagos(RepositorioPagosEnMemoria(), pasarela)
    reservas = CasosDeUsoReservas(repo, reloj, cache, cola, AdaptadorPagosLocal(pagos))
    trabajador = TrabajadorNotificaciones(repo, cola, notificadores)
    consumidor = ConsumidorPagos(repo, cola, pagos)
    controles = ControlesSimulacion(repo, reloj, cache, notificadores, pasarela, reservas, trabajador, consumidor)
    # Tres instancias distintas, mismas dependencias compartidas.
    instancias = [ApiHttp(f'API-{i}', reservas, pagos, controles) for i in range(1, 4)]
    return BalanceadorRoundRobin(instancias)
