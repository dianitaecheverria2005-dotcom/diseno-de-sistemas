"""Pruebas de integración: solicitudes HTTP al balanceador, sin tocar agregados."""
import unittest
from adaptadores.composicion import construir
from simulacion import http, datos, reservar, metricas


class TestIdempotencia(unittest.TestCase):
    def perder_tres(self, lb):
        http(lb, 'POST', '/sim/pasarela', {'perder_respuestas': 3}, esperado=200)

    def test_reserva_cobro_incierto_mismo_cuerpo(self):
        for tipo in ('memoria', 'sqlite'):
            with self.subTest(tipo=tipo):
                lb = construir(tipo)
                self.perder_tres(lb)
                cuerpo = datos('cancha1-norte')
                http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 503)
                self.assertEqual(metricas(lb)['cargos'], 1)
                self.assertEqual(metricas(lb)['reservas'], 0)
                http(lb, 'POST', '/v2/reservas', datos('sala101-norte'), 'ana', 'clave', 422)
                r = http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 201)
                replay = http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 201)
                self.assertEqual(r, replay)
                self.assertEqual(metricas(lb)['cargos'], 1)
                self.assertEqual(metricas(lb)['reservas'], 1)

    def test_pago_incierto_mismo_cuerpo(self):
        lb = construir()
        self.perder_tres(lb)
        cuerpo = {'reserva_id': 'r-1', 'titular_id': 'ana', 'centavos': 500}
        http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'clave', 503)
        http(lb, 'POST', '/v2/pagos', cuerpo | {'reserva_id': 'r-2'}, 'ana', 'clave', 422)
        self.assertEqual(http(lb, 'GET', '/v2/pagos/r-1', actor='ana', esperado=200).cuerpo['estado'], 'PENDIENTE')
        r = http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'clave', 201)
        self.assertEqual(r.cuerpo['estado'], 'COBRADA')
        self.assertEqual(r, http(lb, 'POST', '/v2/pagos', cuerpo, 'ana', 'clave', 201))
        self.assertEqual(metricas(lb)['cargos'], 1)

    def test_cuerpo_invalido_reserva(self):
        lb = construir()
        malo = datos('cancha1-norte', fecha='no-fecha')
        r = http(lb, 'POST', '/v2/reservas', malo, 'ana', 'clave', 400)
        self.assertEqual(r, http(lb, 'POST', '/v2/reservas', malo, 'ana', 'clave', 400))
        http(lb, 'POST', '/v2/reservas', datos('cancha1-norte'), 'ana', 'clave', 422)
        self.assertEqual(metricas(lb)['cargos'], 0)

    def test_cuerpo_invalido_pago(self):
        lb = construir()
        malo = {'reserva_id': 'r', 'titular_id': 'ana', 'centavos': '500'}
        r = http(lb, 'POST', '/v2/pagos', malo, 'ana', 'clave', 422)
        self.assertEqual(r, http(lb, 'POST', '/v2/pagos', malo, 'ana', 'clave', 422))
        http(lb, 'POST', '/v2/pagos', malo | {'centavos': 500}, 'ana', 'clave', 422)
        self.assertEqual(metricas(lb)['cargos'], 0)

    def test_compensacion_si_franja_ocupada(self):
        for tipo in ('memoria', 'sqlite'):
            with self.subTest(tipo=tipo):
                lb = construir(tipo)
                self.perder_tres(lb)
                cuerpo = datos('cancha1-norte')
                http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 503)
                reservar(lb, 'capitan', 'cancha1-norte', clave='otra')
                r = http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 409)
                self.assertEqual(r, http(lb, 'POST', '/v2/reservas', cuerpo, 'ana', 'clave', 409))
                self.assertEqual(metricas(lb)['cargos'], 1)
                self.assertEqual(metricas(lb)['reembolsos'], 1)
                self.assertEqual(metricas(lb)['reservas'], 1)

    def test_sin_clave_compensa_cobro_incierto(self):
        lb = construir()
        self.perder_tres(lb)
        http(lb, 'POST', '/v2/reservas', datos('cancha1-norte'), 'ana', esperado=503)
        self.assertEqual(metricas(lb)['cargos'], 1)
        self.assertEqual(metricas(lb)['reembolsos'], 1)
        self.assertEqual(metricas(lb)['reservas'], 0)


if __name__ == '__main__':
    unittest.main()
