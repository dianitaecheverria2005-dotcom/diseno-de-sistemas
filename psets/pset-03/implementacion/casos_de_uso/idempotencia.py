"""Registro compartido de operaciones: pendiente antes de efectos externos.
No importa HTTP ni adaptadores. El repositorio aporta la exclusión mutua.
"""
from copy import deepcopy
import json
from dominio.errores import ErrorDominio


def firma_cuerpo(actor, cuerpo):
    # JSON canónico: distingue tipos (true, 1), ignora orden de propiedades.
    return actor, json.dumps(cuerpo, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def registrar(repo, clave, firma):
    with repo.transaccion() as estado:
        registros = estado['idempotencia']
        if clave in registros:
            anterior, resultado = registros[clave]
            if anterior != firma:
                raise ErrorDominio('Clave reutilizada con otro cuerpo', 422)
            return deepcopy(resultado)
        registros[clave] = (deepcopy(firma), None)
    return None


def guardar(estado, clave, firma, resultado):
    estado['idempotencia'][clave] = (deepcopy(firma), deepcopy(resultado))
