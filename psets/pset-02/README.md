# ReservaU - PSet 2

## Descripción

En este PSet continué con ReservaU, el sistema para reservar canchas de la universidad que hice en el PSet 1. Agregué las funciones que pidieron Coordinación de Deportes y Dirección de Tecnología: reservas por varias semanas, nuevas reglas de cancelación, suspensión por no-shows, bloqueos administrativos y funcionamiento en Campus Norte y Campus Sur.

También corregí dos cosas que me habían observado en el PSet 1: ahora la prioridad del capitán sí puede influir en el resultado de solicitudes pendientes, y la intervención del administrador puede anular una reserva activa.

El proyecto está hecho en Python, sin base de datos ni interfaz gráfica. En `simulacion.py` se prueban los siete casos pedidos y uno adicional sobre la prioridad.

## Cómo ejecutar

Abrir una terminal en `psets/pset-02/implementacion/` y ejecutar:

```bash
python simulacion.py
```

También se puede correr con Docker:

```bash
docker build -t reservau-v2 .
docker run --rm reservau-v2
```

En ambos casos se muestran los ocho escenarios y al final aparece `=== Fin de la simulacion ===`.

## Patrones de diseño y concurrencia

En esta tabla resumo qué problema me ayudó a resolver cada patrón y dónde lo implementé. Los números de requerimientos deben coincidir con el documento de requerimientos que se entregue.

| Patrón o decisión | Requerimiento | ¿Para qué lo usé? | Clases y métodos |
| --- | --- | --- | --- |
| **Factory Method** | 1.2.1, 1.2.3, 1.2.6 | Para crear una reserva diferente según sea estudiante o capitán, con su política de cancelación correspondiente. | `ReservaFactory.crearReserva()`, `CreadorReservaEstudiante.crear()`, `CreadorReservaCapitan.crear()`, `ReservaRegular`, `ReservaEquipoOficial` |
| **Abstract Factory** | 1.2.16, 1.2.17; RNF 1.3.7 | Para que cada sede use su horario y su tipo de notificación, sin mezclar las reglas de Norte y Sur. | `FabricaCampusNorte`, `FabricaCampusSur`, `Sede`, `ValidadorHorario`, `NotificadorCorreo`, `NotificadorSMS` |
| **Builder** | 1.2.10, 1.2.11 | Para construir reservas recurrentes sin tener que enviar todos los datos opcionales de una vez. | `ReservaRecurrenteBuilder.conSemanas()`, `conEquipo()`, `conNotas()`, `construir()` |
| **Prototype** | 1.2.14, 1.2.15 | Para definir un bloqueo una vez y copiarlo a varias canchas y fechas. | `PlantillaBloqueo.clonar()`, `aplicarMultiples()`, `Bloqueo` |
| **Singleton** | 1.2.18 | Para guardar los valores de las reglas en una sola configuración. | `Configuracion.__new__()`, utilizada por las reglas de prioridad, cancelación y suspensión |
| **Strategy** | 1.2.4, 1.2.5, 1.2.6, 1.2.7 | Para aplicar distintas reglas de prioridad y cancelación sin poner todas las condiciones dentro de `Reserva`. | `ReglaPrioridad`, `SinPrioridad`, `PrioridadAntes18`, `PoliticaCancelacion`, `CancelacionEstudiante`, `CancelacionCapitan`, `AnulacionAdministrativa`, `Reserva.cancelar()` |
| **Facade** | 1.2.1, 1.2.5, 1.2.10, 1.2.14 | Para realizar las operaciones principales desde una sola clase, sin manejar el calendario y las notificaciones por separado en la simulación. | `ReservaFacade.reservar()`, `reservar_recurrente()`, `cancelar()`, `bloquear()` |
| **Locking pesimista (`RLock`)** | RNF 1.3.5, RNF 1.3.6; 1.2.2, 1.2.12 | Para que dos solicitudes simultáneas no confirmen la misma cancha y para guardar las reservas recurrentes completas o no guardar ninguna. | `CalendarioReservas.lock`, `estaDisponible()`, `guardarReserva()`, `guardarSerie()` y operaciones de `ReservaFacade` |

## Decisiones de diseño

### Prototype: por qué usé `deepcopy`

Usé `deepcopy` porque los bloqueos pueden tener una lista de equipos. Quería que cada copia fuera independiente. Por ejemplo, si cambio los equipos de un bloqueo, eso no debería cambiar la plantilla ni los demás bloqueos. Con `copy.copy` la lista podría seguir compartida, por eso preferí una copia profunda.

### Singleton: ventaja y desventaja

La clase `Configuracion` guarda en un solo lugar valores como las 2 y 24 horas de cancelación, el límite de 3 no-shows y los 7 días de suspensión. Esto me facilita cambiar una regla sin modificar varias clases. La desventaja es que todas dependen de la misma configuración, así que un cambio afecta a todo el sistema.

### Concurrencia: por qué elegí `RLock`

Usé locking pesimista porque no basta con revisar que una cancha esté libre: también hay que impedir que otra solicitud la reserve antes de guardar la primera. Con `RLock`, esa parte del proceso queda protegida.

Sé que puede hacer que algunas solicitudes tengan que esperar, especialmente al inicio del semestre, cuando muchos estudiantes reservan al mismo tiempo. Para esta implementación en memoria me pareció una solución sencilla y segura. Además, `RLock` permite que un método protegido llame a otro que utiliza el mismo bloqueo.

En el caso 7 probé dos hilos intentando reservar la misma cancha y hora. Solo uno recibió la confirmación.

### Prioridad del capitán

En el PSet 1 calculaba si un capitán tenía prioridad, pero ese dato no cambiaba el resultado de la reserva. Para corregirlo, agregué `ReservaFacade.reservar_con_prioridad()`, que compara un grupo de solicitudes pendientes usando la estrategia de prioridad.

En el caso 8, Diana y Carlos solicitan la misma cancha a las 17:00. Aunque Diana aparece primero en la lista, Carlos obtiene la reserva porque tiene prioridad antes de las 18:00. Esto funciona cuando las solicitudes se comparan antes de confirmarlas; no cancela reservas que ya estaban confirmadas ni es una cola automática para todas las solicitudes.

### Intervención del administrador

También cambié `Administrador.intervenir_conflicto()`. Antes solo devolvía un mensaje; ahora puede anular una reserva activa y cambiar su estado a `ANULADA`. Cuando el administrador crea bloqueos desde `ReservaFacade.bloquear()`, las reservas afectadas también se anulan y se envían notificaciones. Estas anulaciones no cuentan como no-shows.

## Casos de simulación

| Caso | ¿Qué probé? | ¿Qué pasó? |
| --- | --- | --- |
| 1 | Una reserva en cada sede | Norte confirmó por EMAIL y Sur por SMS. |
| 2 | Una reserva fuera del horario de la sede | La solicitud fue rechazada. |
| 3 | Una reserva recurrente de tres semanas y otra con conflicto | La primera se guardó; la segunda fue rechazada por un conflicto en la semana 2 y no se guardó ninguna de sus reservas. |
| 4 | Cancelación de estudiante, cancelación tardía de capitán y anulación administrativa | Los estados fueron `CANCELADA`, `NO_SHOW` y `ANULADA`. |
| 5 | Tres no-shows en el mismo mes | Se aplicó una suspensión de 7 días y se rechazó otra reserva. |
| 6 | Bloqueos en dos canchas | Se crearon dos bloqueos, se anularon las reservas afectadas y se enviaron notificaciones. |
| 7 | Dos hilos reservando la misma cancha y hora | Una solicitud fue confirmada y la otra rechazada. |
| 8 (adicional) | Prioridad del capitán antes de las 18:00 | Carlos obtuvo la reserva y Diana recibió `Cancha no disponible`. |

## Trazabilidad: tres no-shows y suspensión

Para comprobar que esta regla está conectada desde el requerimiento hasta el código, seguí estos pasos:

1. **Requerimiento:** el 1.2.13 indica que, al acumular 3 no-shows en un mismo mes calendario, el solicitante queda suspendido durante 7 días.
2. **Caso de uso:** la regla comienza en `Cancelar una reserva`, cuando una cancelación tardía se registra como no-show. Después, al intentar reservar otra vez, el sistema comprueba si existe una suspensión vigente.
3. **Entidad:** `Solicitante` guarda los no-shows y la suspensión de cada persona.
4. **Código:** `Reserva.cancelar()` aplica la política correspondiente. Si el resultado es `NO_SHOW`, se llama a `Solicitante.registrarNoShow()`, que cuenta los no-shows con `contarNoShows()` y activa la suspensión con `activarSuspension()` cuando corresponde.
5. **Configuración:** los valores salen de `Configuracion().max_no_shows` (3) y `Configuracion().dias_suspension` (7).
6. **Simulación:** en el caso 5 aparecen las tres cancelaciones tardías, el conteo de 3 no-shows, la suspensión de 7 días y el mensaje `Solicitante suspendido` al intentar reservar de nuevo.