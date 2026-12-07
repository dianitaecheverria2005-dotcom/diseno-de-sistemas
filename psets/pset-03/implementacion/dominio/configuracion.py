class Configuracion:
    _instancia = None
    hora_prioridad = 18
    horas_cancelacion_estudiante = 2
    horas_cancelacion_capitan = 24
    max_no_shows = 3
    dias_suspension = 7
    max_reservas_dia = 2
    minutos_oferta = 15
    garantia_centavos = 500

    def __new__(cls):
        if cls._instancia is None:
            cls._instancia = super().__new__(cls)
        return cls._instancia
