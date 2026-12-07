from dataclasses import dataclass, field
from datetime import timedelta
from copy import deepcopy
from uuid import uuid4
from dominio.configuracion import Configuracion
from dominio.errores import ErrorDominio
from dominio.reservas import ObservadorDeReservas


@dataclass(frozen=True)
class EntradaEspera:
    estudiante_id: str
    orden: int


@dataclass
class Oferta:
    estudiante_id: str
    franja: object
    vence_en: object
    id: str = field(default_factory=lambda: str(uuid4()))
    estado: str = 'VIGENTE'

    def aceptar(self, ahora):
        if self.estado != 'VIGENTE' or ahora >= self.vence_en:
            raise ErrorDominio('Oferta no vigente')
        self.estado = 'ACEPTADA'

    def vencer(self, ahora):
        if self.estado != 'VIGENTE' or ahora < self.vence_en:
            raise ErrorDominio('Oferta no puede vencer')
        self.estado = 'VENCIDA'

    def cerrar_por_ocupacion(self):
        if self.estado != 'VIGENTE':
            raise ErrorDominio('Oferta en estado final')
        self.estado = 'CERRADA_POR_OCUPACION'


class ListaDeEsperaConPlazo(ObservadorDeReservas):
    def __init__(self, recurso_id, franja):
        self.recurso_id, self.franja = recurso_id, franja
        self._entradas, self._ofertas = [], []
        self._orden = 0

    def anotar(self, estudiante_id):
        if any(e.estudiante_id == estudiante_id for e in self._entradas) or any(o.estudiante_id == estudiante_id and o.estado == 'VIGENTE' for o in self._ofertas):
            return False
        self._orden += 1
        self._entradas.append(EntradaEspera(estudiante_id, self._orden))
        return True

    def siguiente(self):
        if not self._entradas or any(o.estado == 'VIGENTE' for o in self._ofertas):
            return None
        return self._entradas[0]

    def retirar_siguiente(self):
        if self.siguiente() is not None:
            return self._entradas.pop(0)
        return None

    def ofrecer_siguiente(self, ahora):
        if not self._entradas or any(o.estado == 'VIGENTE' for o in self._ofertas):
            return None
        entrada = self._entradas.pop(0)
        oferta = Oferta(entrada.estudiante_id, self.franja, ahora + timedelta(minutes=Configuracion().minutos_oferta))
        self._ofertas.append(oferta)
        return deepcopy(oferta)

    def obtener(self, oferta_id):
        for o in self._ofertas:
            if o.id == oferta_id:
                return deepcopy(o)
        return None

    def aceptar(self, oferta_id, estudiante_id, ahora):
        for o in self._ofertas:
            if o.id == oferta_id:
                if o.estudiante_id != estudiante_id:
                    raise ErrorDominio('Oferta ajena', 403)
                o.aceptar(ahora)
                return deepcopy(o)
        raise ErrorDominio('Oferta inexistente', 404)

    def revisar_vencidas(self, ahora):
        vencidas = []
        for o in self._ofertas:
            if o.estado == 'VIGENTE' and ahora >= o.vence_en:
                o.vencer(ahora)
                vencidas.append(deepcopy(o))
        return vencidas

    def al_ocuparse(self, recurso_id, franja, oferta_id):
        cerradas = []
        if self.franja.se_solapa_con(franja):
            for o in self._ofertas:
                if o.estado == 'VIGENTE' and o.id != oferta_id:
                    o.cerrar_por_ocupacion()
                    cerradas.append(deepcopy(o))
        return cerradas

    def al_liberarse(self, recurso_id, franja):
        return self.franja.se_solapa_con(franja)

    def ofertas(self):
        return tuple(deepcopy(self._ofertas))
