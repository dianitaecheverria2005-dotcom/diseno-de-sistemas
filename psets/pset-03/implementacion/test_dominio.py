import unittest
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
from dominio.reservas import (CalendarioDeRecurso, FranjaHoraria, Estudiante, ReservaFactory,
                              ErrorDominio, CancelacionEstudiante, CancelacionCapitan)
from dominio.espera import Oferta
from dominio.pagos import Dinero, GarantiaDeReserva


class TestDominio(unittest.TestCase):
    def setUp(self):
        self.inicio = datetime(2027, 1, 12, 18)
        self.franja = FranjaHoraria(self.inicio, self.inicio + timedelta(hours=1))

    def test_value_objects(self):
        with self.assertRaises(ValueError):
            FranjaHoraria(self.inicio, self.inicio)
        with self.assertRaises(ValueError):
            Dinero(-1)
        with self.assertRaises(FrozenInstanceError):
            self.franja.inicio = self.inicio
        with self.assertRaises(FrozenInstanceError):
            Dinero(500).centavos = 200

    def test_calendario_protegido(self):
        c = CalendarioDeRecurso('sala')
        f = ReservaFactory()
        a = f.crearReserva(Estudiante('a'), 'sala', self.franja)
        c.reservar(a)
        copia = c.obtener_reservas()[0]
        copia.estado = 'CANCELADA'
        self.assertEqual(c.obtener_reservas()[0].estado, 'CONFIRMADA')
        version = c.version
        with self.assertRaises(ErrorDominio):
            c.reservar(f.crearReserva(Estudiante('b'), 'sala', self.franja))
        self.assertEqual(c.version, version)
        self.assertEqual(len(c.obtener_reservas()), 1)

    def test_serie_sin_cambios(self):
        c = CalendarioDeRecurso('sala')
        f = ReservaFactory()
        s = Estudiante('a')
        a = f.crearReserva(s, 'sala', self.franja)
        c.reservar(a)
        nueva = FranjaHoraria(self.inicio - timedelta(hours=2), self.inicio - timedelta(hours=1))
        with self.assertRaises(ErrorDominio):
            c.reservar_serie([f.crearReserva(s, 'sala', nueva), a])
        self.assertEqual(len(c.obtener_reservas()), 1)
        self.assertTrue(c.esta_disponible(nueva))

    def test_limites_cancelacion(self):
        for politica, horas in [(CancelacionEstudiante(), 2), (CancelacionCapitan(), 24)]:
            self.assertEqual(politica.clasificarCancelacion(self.inicio - timedelta(hours=horas), self.inicio), 'CANCELADA')
            self.assertEqual(politica.clasificarCancelacion(self.inicio - timedelta(hours=horas) + timedelta(minutes=1), self.inicio), 'NO_SHOW')

    def test_oferta_terminal(self):
        o = Oferta('a', self.franja, self.inicio)
        with self.assertRaises(ErrorDominio):
            o.aceptar(self.inicio)
        o.vencer(self.inicio)
        with self.assertRaises(ErrorDominio):
            o.cerrar_por_ocupacion()
        self.assertEqual(o.estado, 'VENCIDA')

    def test_garantia_terminal(self):
        g = GarantiaDeReserva('g', 'r', 'a', Dinero(500))
        g.cobrar()
        g.reembolsar()
        g.retener()
        g.cobrar()
        self.assertEqual(g.estado, 'REEMBOLSADA')


if __name__ == '__main__':
    unittest.main()
