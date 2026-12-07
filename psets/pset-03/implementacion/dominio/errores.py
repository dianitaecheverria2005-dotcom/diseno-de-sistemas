class ErrorDominio(ValueError):
    def __init__(self, mensaje, codigo=409):
        super().__init__(mensaje)
        self.codigo = codigo

