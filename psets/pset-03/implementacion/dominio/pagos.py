"""Contexto Pagos: no importa entidades de Reservas."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Dinero:
    centavos: int
    moneda: str = 'USD'

    def __post_init__(self):
        if type(self.centavos) is not int or self.centavos < 0 or not isinstance(self.moneda, str) or len(self.moneda) != 3 or not self.moneda.isascii() or not self.moneda.isalpha() or not self.moneda.isupper():
            raise ValueError('Dinero invalido')

    def sumar(self, otro):
        if self.moneda != otro.moneda:
            raise ValueError('Monedas diferentes')
        return Dinero(self.centavos + otro.centavos, self.moneda)

    def restar(self, otro):
        if self.moneda != otro.moneda:
            raise ValueError('Monedas diferentes')
        return Dinero(self.centavos - otro.centavos, self.moneda)

    def texto(self):
        return f'{self.moneda} {self.centavos / 100:.2f}'


@dataclass
class GarantiaDeReserva:
    id: str
    reserva_id: str
    titular_id: str
    monto: Dinero
    estado: str = 'PENDIENTE'

    def cobrar(self):
        if self.estado == 'PENDIENTE':
            self.estado = 'COBRADA'
        return self.estado

    def reembolsar(self):
        if self.estado == 'COBRADA':
            self.estado = 'REEMBOLSADA'
        return self.estado

    def retener(self):
        if self.estado == 'COBRADA':
            self.estado = 'RETENIDA'
        return self.estado
