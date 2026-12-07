"""Dos repositorios con el mismo contrato. SQLite almacena un snapshot local.
El lock del adaptador protege el acceso y BEGIN IMMEDIATE protege la escritura.
No es un esquema SQL de producción ni pretende implementar sharding.
"""
import sqlite3
import pickle
from copy import deepcopy
from contextlib import contextmanager
from threading import RLock
from puertos import PuertoRepositorioReservas, PuertoRepositorioPagos


class RepositorioBase:
    def __init__(self):
        self._lock = RLock()
        self._activo = None
        self.consultas = 0
        self._hay_eventos = False

    def operacion(self):
        return self._lock

    def hay_eventos(self):
        return self._hay_eventos

    @contextmanager
    def transaccion(self):
        with self._lock:
            if self._activo is not None:
                yield self._activo
                return
            estado = self._cargar()
            self._activo = estado
            try:
                yield estado
                self._guardar(estado)
                self._hay_eventos = bool(estado.get('outbox'))
            except BaseException:
                self._rollback()
                raise
            finally:
                self._activo = None

    def consultar_disponibilidad(self, estado, recurso, franja):
        self.consultas += 1
        return recurso.libres(franja)

    def _rollback(self):
        pass


class RepositorioEnMemoria(RepositorioBase, PuertoRepositorioReservas):
    def __init__(self, estado):
        super().__init__()
        self._estado = deepcopy(estado)
        self._hay_eventos = bool(estado.get('outbox'))

    def _cargar(self):
        return deepcopy(self._estado)

    def _guardar(self, estado):
        self._estado = deepcopy(estado)


class RepositorioSqlite(RepositorioBase, PuertoRepositorioReservas):
    def __init__(self, ruta, estado):
        super().__init__()
        self.conexion = sqlite3.connect(ruta, check_same_thread=False, isolation_level=None)
        self.conexion.execute('CREATE TABLE IF NOT EXISTS estado (id INTEGER PRIMARY KEY CHECK(id=1), datos BLOB NOT NULL)')
        self.conexion.execute('INSERT OR IGNORE INTO estado VALUES (1, ?)', (pickle.dumps(estado),))
        actual = pickle.loads(self.conexion.execute('SELECT datos FROM estado WHERE id=1').fetchone()[0])
        self._hay_eventos = bool(actual.get('outbox'))

    def _cargar(self):
        self.conexion.execute('BEGIN IMMEDIATE')
        return pickle.loads(self.conexion.execute('SELECT datos FROM estado WHERE id=1').fetchone()[0])

    def _guardar(self, estado):
        self.conexion.execute('UPDATE estado SET datos=? WHERE id=1', (pickle.dumps(estado),))
        self.conexion.execute('COMMIT')

    def _rollback(self):
        if self.conexion.in_transaction:
            self.conexion.execute('ROLLBACK')

    def cerrar(self):
        self.conexion.close()


class RepositorioPagosEnMemoria(RepositorioEnMemoria, PuertoRepositorioPagos):
    def __init__(self):
        super().__init__({'garantias': {}, 'idempotencia': {}})
