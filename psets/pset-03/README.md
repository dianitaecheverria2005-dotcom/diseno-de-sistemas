# PSet 3 – ReservaU a escala

## Ejecución

La implementación es una simulación en Python, con la biblioteca estándar. No necesita instalar paquetes, servidor HTTP, Redis ni un motor de base de datos externo. SQLite viene con Python.

Desde `psets/pset-03/implementacion/`:

```bash
python simulacion.py
python -m unittest -v test_dominio.py test_idempotencia.py
```

Con Docker, desde esa misma carpeta:

```bash
docker build -t reservau-v3 .
docker run --rm reservau-v3
```

La simulación ejecuta los 11 escenarios del enunciado y cuatro bloques adicionales de regresión. Cada operación de negocio se realiza mediante `SolicitudHTTP` al `BalanceadorRoundRobin`. Los endpoints `/sim/` permiten controlar el reloj, proveedores, trabajadores y métricas del entorno. La pérdida de respuestas y la caída de una API se simulan en el transporte. No forman parte de la API pública. El reloj inicial es 12/01/2027 a las 08:00; es una fecha de prueba, no la fecha de ejecución real.

## 1. Evolución del PSet 2

La antigua `ReservaFacade` se divide en `CasosDeUsoReservas` y `CasosDeUsoPagos`. La API es el adaptador de entrada, mientras los casos de uso coordinan operaciones mediante los puertos de `puertos.py`. La lógica de las políticas de prioridad y cancelación se conserva, así como el conteo mensual de no-shows, la suspensión, el Builder de recurrencias, Prototype y la configuración Singleton. `ReservaFactory` usa un registro de creadores por rol en lugar de `isinstance`. `FabricaSede` es la abstracción común de las fábricas Norte y Sur; la composición selecciona las parejas correctas de validador y notificador. El notificador ya no se llama durante la confirmación.

`CalendarioDeRecurso` reemplaza el calendario global del PSet 2 y protege las reservas de cada recurso. Las dos mitades de la cancha principal tienen calendarios separados, pero se modifican en la misma transacción; comparten un identificador lógico para una reserva completa. La garantía es única por ese identificador. Las recurrencias y equipos asociados se validan en un estado provisional y se confirman todos juntos. Se mantienen los identificadores RF y RNF de los documentos actualizados.

## 2. Estimación de tráfico y balanceo

- Consultas: 12.000 × 20 = 240.000 solicitudes/hora.
- Reservas: 12.000 × 1,5 = 18.000 solicitudes/hora.
- Total: 258.000 solicitudes/hora.
- Minuto pico: 258.000 × 0,10 = 25.800 solicitudes/minuto.
- Carga media durante ese minuto: 25.800 / 60 = **430 solicitudes/s**.
- Cada servidor soporta 500 solicitudes/s. Para soportar la carga con un servidor caído: techo(430/500) + 1 = **2 servidores como mínimo**. Implementamos tres instancias, como pide el PSet. Con una caída quedan dos, con capacidad teórica conjunta de 1.000 solicitudes/s.

Se usa round robin con health checks (`BalanceadorRoundRobin.enviar`, `health_checks`, `ApiHttp.salud`). La mayoría del tráfico son consultas breves; repartir por turno es suficiente para la simulación. Least connections sería útil si la duración fuera muy desigual, pero requiere mantener contadores activos. Las API no guardan reservas ni claves propias: todas comparten los adaptadores de estado. En producción propongo un balanceador administrado redundante o dos balanceadores activo-pasivo con dirección virtual y failover; de otro modo, la entrada seguiría siendo un punto único de falla. La capacidad calculada es una estimación, no una medición de rendimiento del programa local.

## 3. Datos: clave de partición y réplicas

En producción propongo particionar la tabla de reservas por `grupo_recurso_id` (hash del identificador lógico del grupo de conflicto). Una cancha simple, una sala o un equipo independiente tienen su propio grupo; una cancha divisible y sus mitades comparten grupo. Así la reserva completa no requiere transacciones entre shards solo por sus dos mitades. El hash distribuye numerosos recursos mejor que un shard por campus, aunque un recurso muy demandado puede seguir siendo un hotspot. El grupo permanece estable al añadir las dos sedes. Usaría hashing consistente o un directorio de particiones para asignar recursos nuevos y redistribuir solo los grupos necesarios cuando se añadan servidores de datos, sin cambiar los identificadores ni mover todo el historial de cinco años.

| Consulta | Dirección con esa clave | Lectura propuesta |
|---|---|---|
| Disponibilidad de un recurso y fecha | Dirigida a un shard, si es recurso reservable; un campus/edificio con varios grupos requiere scatter-gather | Réplica si su retraso es verificable y queda dentro del presupuesto de frescura; si no, primaria. Caché en lecturas repetidas. |
| Mis reservas | Scatter-gather (o índice por estudiante en una fase futura) | Primarias de los shards relevantes para read-your-writes; así la reserva recién confirmada aparece sin esperar replicación. |
| Ocupación semanal por sede | Scatter-gather, consolidar por sede y deduplicar id lógico | Réplicas; el reporte tolera consistencia eventual. |
| Verificación previa a confirmar | Dirigida al grupo de conflicto; recurrencias con equipos pueden tocar varios grupos | Siempre primaria, dentro de la transacción de escritura. |

Cada shard tendría una primaria y réplicas, con failover coordinado y prevención de dos primarias simultáneas. Replicación asíncrona para escalar lecturas no asegura por sí misma cero pérdida tras fallo de primaria; para las operaciones financieras y reservas confirmadas usaría confirmación durable replicada (quórum o réplica síncrona) antes de reconocer el commit. La aplicación debe comprobar el retraso de las réplicas usadas para disponibilidad. Una transacción local protege el calendario y la cancha divisible; en producción las series con equipos de otros shards necesitan coordinación transaccional entre participantes, y el registro de no-shows y las suspensiones requieren consistencia por solicitante. No se implementa sharding ni replicación en la simulación.

## 4. Caché y CDN

Cache-aside: clave `(nodo_id, FranjaHoraria)`; TTL de 30 segundos (RNF-14). En un miss se consulta el repositorio, se guarda la respuesta y se devuelve. Las 50 consultas repetidas del escenario 5 provocan una consulta de disponibilidad y 49 aciertos. El Observer invalida las entradas cuyo intervalo coincide o se solapa, incluyendo ancestros y recursos relacionados; la simulación invalida conservadoramente todas las claves temporales afectadas, aunque pertenezcan a otros recursos. En producción usaría índices por dependencia para invalidar solo las claves necesarias y controlar la carrera entre lectura e invalidación mediante versiones del calendario. El TTL limita el dato viejo aun si falla la invalidación. Si se lee de una réplica, el TTL efectivo debe restar el retraso de origen; si no se puede verificar, se consulta la primaria. La confirmación nunca depende del caché. Si el caché no responde, se lee la fuente de verdad.

El CDN sirve fotos y mapas estáticos, iguales para todos los usuarios, desde puntos cercanos. No almacena decisiones de disponibilidad ni datos personales de reservas. El endpoint de contenido de la simulación devuelve referencias a los archivos; no contiene imágenes reales ni implementa un CDN. En producción el CDN tendría un almacenamiento de origen para esos archivos.

## 5. Observer, colas y outbox

| Evento | Mecanismo | Motivo y comportamiento ante fallo |
|---|---|---|
| `ocupada` | Observer local | Caché invalida y lista de espera cierra ofertas incompatibles, exceptuando la aceptada. Solo después de confirmar el cambio. |
| `liberada` | Observer local | Lista ofrece al siguiente si la franja realmente está libre; después se invalida caché. |
| Vencimiento de oferta | Caso de uso invocado por reloj/tarea periódica | Cambia el estado a VENCIDA y avanza FIFO. No depende de que el estudiante abra la aplicación. |
| Aviso de confirmación, cancelación, oferta, vencimiento, cierre o anulación | Cola `avisos` | El productor no espera al proveedor. `TrabajadorNotificaciones.procesar` confirma después de enviar; ante fallo conserva el mensaje y al tercer intento lo transfiere a DLQ antes de confirmar. |
| Resultado de cancelación `reserva_id` + `resultado` | Cola `pagos` | `ConsumidorPagos.procesar` invoca el contexto de Pagos, que reembolsa o retiene. Un mensaje repetido no altera un estado final. |

Los observadores se suscriben únicamente a eventos relevantes: caché y lista de espera usan ambos. El calendario no conoce las clases concretas. El outbox guarda los eventos y los avisos junto con el estado de reserva en la transacción; después del commit `procesar_eventos` los despacha. Si falla el despacho, la entrada no se elimina y se puede reintentar. En producción, un relay persistente y un broker redundante permiten distribución entre servidores; Observer por sí solo no cruza procesos y un receptor lento o fallido puede afectar al emisor. Se usarían identificadores de mensaje e idempotencia de consumidores, reintentos y confirmación posterior a entrega. Un proveedor de SMS o correo caído no impide confirmar. La notificación puede esperar; la comprobación de disponibilidad y el cobro requerido no.

En la simulación la cola se guarda en el repositorio compartido y los trabajadores se disparan mediante `/sim/trabajador`; el repositorio SQLite persiste el snapshot con outbox y mensajes. Las colas y proveedores reales no se despliegan. La simulación conserva operaciones financieras pendientes y, al reintentar una creación que ya no es válida, consulta el cargo original y lo compensa sin generar uno nuevo. Para producción, Pagos necesita persistencia durable y una tarea periódica de reconciliación de pendientes que el cliente no vuelva a intentar, además de identificadores de operación y un procedimiento de recuperación ante caídas de procesos. La simulación prueba pérdidas de respuesta, reintentos y caída de una instancia después de procesar, no un fallo físico simultáneo de todas las dependencias.

## 6. Contrato REST

El adaptador `ApiHttp` interpreta las rutas, traduce formatos y devuelve códigos. La identidad se simula con `Actor-Id`. No se implementa autenticación real. Para la simulación los parámetros de GET se pasan en `SolicitudHTTP.cuerpo`; en HTTP real serían parámetros de consulta. `F1` significa `{fecha: YYYY-MM-DD, hora: int}`; `F2` significa `{fecha: YYYY-MM-DD, inicio: HH:MM, duracion_min: int}`. `R1/R2` añaden `recurso_id` a F1/F2. La versión 1 crea una hora completa y conserva `hora` como entero. En v1, al leer una reserva creada en v2, se añaden los campos opcionales `minuto_inicio` y `duracion_min` cuando hacen falta, sin quitar el campo antiguo. Una app antigua que ignore los campos nuevos no mostrará todos los detalles de una franja de 90 minutos; el dato completo permanece en el repositorio. El cambio incompatible del formato de entrada justifica v2. No se duplican los datos y se mantiene v1 hasta fin de semestre.

| Método | Ruta | Cuerpo / parámetros | Respuestas posibles | Idempotente |
|---|---|---|---|---|
| POST | `/v1/reservas` | R1 | 201 reserva; 400/403/404/409/422/503 error | No |
| GET | `/v1/reservas` | Actor-Id | 200 lista; 403 | Sí |
| GET | `/v1/reservas/{id}` | Actor-Id | 200 reserva; 403/404 | Sí |
| DELETE | `/v1/reservas/{id}` | Actor-Id | 200 resultado; 403/404/409 | Sí, estado final no cambia |
| GET | `/v1/disponibilidad/{id}` | F1 | 200 libres; 400/404/422 | Sí |
| POST | `/v2/reservas` | R2; Idempotency-Key opcional | 201 reserva; 400/403/404/409/422/503 | Sí, con misma clave y cuerpo |
| GET | `/v2/reservas` | Actor-Id | 200 lista; 403 | Sí |
| GET | `/v2/reservas/{id}` | Actor-Id | 200 reserva; 403/404 | Sí |
| DELETE | `/v2/reservas/{id}` | Actor-Id | 200 resultado; 403/404/409 | Sí, estado final no cambia |
| GET | `/v2/disponibilidad/{id}` | F2 | 200 libres; 400/404/422 | Sí |
| POST | `/v2/pagos` | reserva_id, titular_id, centavos; Idempotency-Key obligatoria | 201 garantía; 400/422/503 | Sí, con misma clave y cuerpo |
| GET | `/v2/pagos/{reserva_id}` | Actor-Id | 200 estado; 403/404 | Sí |
| POST | `/v2/espera` | R2 | 201 inscripción (nueva o existente); 400/403/404/409/422 | Sí, no duplica la entrada |
| GET | `/v2/ofertas` | Actor-Id | 200 lista; 403 | Sí |
| POST | `/v2/ofertas/{id}/aceptacion` | Actor-Id | 201 reserva; 403/404/409/422/503 | Sí respecto al estado de la oferta, no repite la reserva |
| POST | `/v2/recurrentes` | R2, semanas, equipo[], notas | 201 serie; 400/403/404/409/422 | No |
| POST | `/v2/lotes` | solicitudes[] con R2 y solicitante_id; administrador | 200 resultados por solicitud; 400/403/404/422 | No |
| POST | `/v2/anulaciones/{id}` | motivo; administrador | 200 resultado; 403/404/409 | Sí respecto al estado final |
| POST | `/v2/inasistencias/{id}` | administrador | 200 resultado; 403/404/409 | Sí respecto al estado final |
| POST | `/v2/finalizaciones/{id}` | administrador | 200 resultado; 403/404/409 | Sí respecto al estado final |
| POST | `/v2/bloqueos` | motivo, inicio, fin, equipo[], canchas[], fechas[] | 201 bloqueos/anuladas; 400/403/404/409/422 | No por contrato |
| POST | `/v2/recursos` | padre_id, id, nombre, tipo, sede_id si reservable; o accion=habilitar, recurso_id, habilitado | 200 resultado; 400/403/404/422 | No por contrato |
| GET | `/v2/reportes/{sede}` | semana YYYY-MM-DD; administrador o deportes | 200 resumen; 400/403/404/422 | Sí |
| GET | `/v2/contenido/{id}` | — | 200 referencias; 404 | Sí |

La clave se vincula al endpoint, identidad y cuerpo JSON canónico antes de procesar el efecto externo. `registrar` persiste la firma con resultado pendiente; `guardar` conserva el resultado definitivo. El orden de propiedades no cambia la firma, pero sí los valores y sus tipos. El mismo cuerpo y clave devuelve la respuesta definitiva guardada; otro cuerpo devuelve 422 incluso mientras el resultado está pendiente. Los errores definitivos 4xx también se guardan si se proporcionó una clave válida (no se crea ninguna reserva por una solicitud inválida). El 503 por cobro incierto es transitorio: no se guarda como respuesta definitiva y únicamente se puede reintentar el mismo cuerpo con esa clave.

`ApiHttp` traduce y delega en `PuertoReservas.crear_idempotente` y `PuertoCobros.cobrar_solicitud`. No accede directamente al repositorio. La aplicación coordina el registro compartido y la exclusión mutua; en Reservas la confirmación, el resultado definitivo y el outbox se guardan en la misma transacción. En Pagos se registra la garantía PENDIENTE antes de llamar a la pasarela, y la clave externa se deriva del identificador de reserva. Una respuesta perdida no duplica el cargo. Si la reserva ya no puede confirmarse al reintentar, la aplicación registra la decisión de compensación, y `PuertoPagos.compensar_cobro` consulta y devuelve un cargo existente. No intenta cobrar para compensar. La compensación de una creación fallida no es la cancelación de una reserva confirmada; las cancelaciones siguen comunicándose mediante la cola. Sin clave, el POST de reservas no ofrece replay; ante un cobro incierto se intenta compensar de inmediato.

La exclusión se simula mediante un lock compartido y, para SQLite, transacciones. La implementación no garantiza recuperación financiera después de perder todo el proceso, ya que el repositorio de Pagos y la pasarela son simulados en memoria. Tampoco ejecuta reconciliación periódica autónoma de cobros pendientes abandonados; el cliente puede reintentar la misma clave. En producción se requiere un registro financiero durable, un proceso de reconciliación y coordinación distribuida. Los endpoints de simulación se limitan a pruebas.

## 7. Tabla de decisiones

| Decisión | Requerimientos | Alternativa descartada | Qué se rompe sin ella | Clases y métodos |
|---|---|---|---|---|
| Hexagonal | RNF-18, RF-17 | SQL y notificaciones dentro del caso de uso | Cambio de proveedor o persistencia obliga a tocar reglas | `puertos.py`, `ApiHttp.manejar`, `CasosDeUsoReservas`, `CasosDeUsoPagos`, `construir` |
| Agregado Calendario | RF-02,24,27; RNF-05,08,16,22 | Validar contador solo desde el caso de uso | Doble reserva o tercera reserva simultánea | `CalendarioDeRecurso.validar`, `reservar`, `reservar_serie`, `cantidad_de`, `obtener_reservas` |
| Agregado Solicitante | RF-13,18 | Contar faltas en API | Inconsistencia de sanción | `registrarNoShow`, `contarNoShows`, `activarSuspension`, `puedeReservar` |
| Agregado Lista de espera | RF-28–33; RNF-26 | Variables dispersas por usuario | Dos ofertas activas o aceptación vencida | `ListaDeEsperaConPlazo.anotar`, `ofrecer_siguiente`, `aceptar`, `revisar_vencidas`; `Oferta` |
| Agregado catálogo | RF-19–22; RNF-23 | Relaciones sin dueño | Duplicados o ciclos | `GrupoDeRecursos.agregar`, `encontrar`; `gestionar_recursos` |
| Agregado Garantía | RF-34–39; RNF-09,25 | Modificar cobro desde Reservas | Doble cargo/reembolso o estado incompatible | `GarantiaDeReserva.cobrar`, `reembolsar`, `retener`; `CasosDeUsoPagos` |
| Value objects | RF-25,26,34; RNF-22 | Fechas y montos mutables dispersos | Franjas inválidas o dinero negativo | `FranjaHoraria`, `Dinero` (dataclass frozen) |
| Composite | RF-19–24; RNF-23 | Ciclo fijo por campus/edificio/piso | Agregar un ala obliga a reescribir búsqueda | `Recurso.libres`, `GrupoDeRecursos`, `EspacioSimple`, `SalaEstudio`, `CanchaDivisible`, `MitadCancha` |
| Observer | RF-29,32,33; RNF-24 | Polling o acoplar calendario a caché y lista | Avisos tardíos; invalidación olvidada | `CalendarioDeRecurso.suscribir`, `emitir`; `al_ocuparse`, `al_liberarse` |
| Caché | RF-40; RNF-12,14,15 | Consultar siempre base; caché como autoridad | Sobrecarga de lecturas o reservas conflictivas | `CacheDeDisponibilidad.obtener`, `guardar`, `invalidar`; `buscar_disponibilidad` |
| CDN | RF-43; RNF-12 | Servir fotos y mapas desde API | Tráfico estático compite con reservas | `contenido` devuelve referencias; CDN propuesto |
| Cola y outbox | RF-17,39,44–46; RNF-10,11,25 | Enviar SMS/correo o resolver pagos sincrónicamente al cancelar | Error de proveedor bloquea reserva o se pierde evento | `_outbox`, `procesar_eventos`, `ColaEnMemoria`, `TrabajadorNotificaciones.procesar`, `ConsumidorPagos.procesar` |
| Idempotencia | RF-50–52; RNF-09,19 | Repetir cada POST | Cargo/reserva duplicados | `CasosDeUsoReservas.crear_idempotente`, `CasosDeUsoPagos.cobrar_solicitud`, `registrar`, `guardar`, `PasarelaSimulada.cobrar` |
| Versionado | RF-47–49; RNF-17 | Cambiar v1 de manera incompatible | La app antigua no funciona | `franja_de`, `representar`, `ApiHttp.manejar` |
| Balanceo | RNF-12,13,19 | Una API más grande o afinidad de sesión | Caída deja sistema fuera; reintento pierde datos | `BalanceadorRoundRobin.enviar`, `health_checks`; tres `ApiHttp` |
| Clave de partición | RNF-21; RF-40–42 | Hash de estudiante o shard por sede | Disponibilidad requiere múltiples shards o sede caliente | Propuesta: hash de grupo de conflicto; no implementada |
| Réplicas | RNF-13,14,15,20 | Una primaria sin respaldo o leer siempre de réplica | Fallo único o lecturas viejas al confirmar | Propuesta: primarias y réplicas por shard; no implementada |
| Factory Method | RF-01,03,06 | `isinstance` para elegir creador | Creación acoplada al tipo y política | `CreadorReserva`, `ReservaFactory.crearReserva`, creadores concretos |
| Abstract Factory | RF-16,17; RNF-07 | Elegir validador y notificador por separado | Mezclar horario Norte con SMS Sur | `FabricaSede`, `FabricaCampusNorte`, `FabricaCampusSur`, `construir` |
| Strategy | RF-04,06,07 | Condicional por tipo en Reserva | Duplicación y acoplamiento de reglas | `ReglaPrioridad`, `PoliticaCancelacion`, políticas concretas, `Reserva.cancelar` |
| Builder | RF-10–12; RNF-06 | Constructor con muchos argumentos opcionales | Serie incompleta o inválida | `ReservaRecurrenteBuilder.conSemanas`, `conEquipo`, `conNotas`, `construir` |
| Prototype | RF-14,15 | Copia superficial | Cambiar equipo de un clon cambia plantilla | `PlantillaBloqueo.clonar`, `aplicarMultiples`; `deepcopy` |
| Singleton | RF-18 | Números repetidos en cada clase | Reglas contradictorias al cambiar valores | `Configuracion` |
| Concurrencia | RNF-05,06,08,16,26 | Leer y luego escribir sin exclusión | Dos operaciones confirmadas a partir del mismo estado | `RepositorioBase.operacion`, `transaccion`, `RepositorioSqlite` con `BEGIN IMMEDIATE` |

El locking es pesimista para la simulación. Un lock compartido protege lectura/validación/escritura y el repositorio SQLite utiliza una transacción de escritura. El costo es menor paralelismo; en producción se reduciría el alcance del lock al grupo de conflicto, y las lecturas de disponibilidad se escalarían por caché y réplicas. El repositorio SQLite local guarda un snapshot serializado (pickle de datos propios, no acepta archivos de origen desconocido); no pretende representar el esquema relacional de producción. SQLite permite comprobar persistencia y rollback con la misma interfaz que memoria. El estado de Pagos se almacena por separado en memoria durante la simulación. El failover probado es de una API, no de los almacenes. La configuración Singleton evita dispersión de parámetros, pero introduce estado global de configuración y exige controlarlo durante pruebas y despliegues. `deepcopy` evita compartir la lista mutable de equipos entre clones y plantilla.

## 8. Trazabilidad y validación

| Regla | Caso de uso / diagrama | Código | Evidencia en simulación |
|---|---|---|---|
| Prioridad RF-04 | CU 3.1 paso 5 | `tienePrioridad`, `reservar_con_prioridad` | Extra B: capitán gana lote antes de 18:00 |
| Tres no-shows RF-13 | CU 3.2 paso 4a, secuencia | `Solicitante.registrarNoShow` y `Configuracion` | Extra D: tres faltas, rechazo posterior |
| Dos reservas RF-27/RNF-08 | CU 3.1 y 3.11, agregado | `CalendarioDeRecurso.validar` y `cantidad_de` | Escenarios 3, 11, Extra A |
| Cancha completa RF-24/RNF-16 | CU 3.1, Composite y calendario | `CanchaDivisible.calendarios`, `_confirmar` | Escenario 2 |
| Recurrencia RF-10–12 | CU 3.5 | `ReservaRecurrenteBuilder`, `reservar_recurrente` | Extra C: conflicto semana 2, rollback |
| Bloqueo RF-14–15 | CU 3.6 y 3.7 | `PlantillaBloqueo.clonar`, `bloquear` | Extra C: clon independiente y anulación efectiva |
| Ofertas RF-28–33 | CU 3.9, 3.10, máquina de estados | `ListaDeEsperaConPlazo`, `Oferta` | Escenario 4 y Extra D |
| Garantía RF-34–39 | CU 3.1/3.2/3.7/3.10, secuencia | `CasosDeUsoPagos`, `GarantiaDeReserva`, `ConsumidorPagos` | Escenarios 7, 8, 10 |
| Caché RNF-14–15 | CU 3.8 y secuencia 3.2 | `buscar_disponibilidad`, `CacheDeDisponibilidad` | Escenario 5 |
| Notificaciones RNF-10–11 | Secuencia CU 3.2, arquitectura | `ColaEnMemoria`, `TrabajadorNotificaciones` | Escenario 6 |
| API RF-47–52 | CU 3.1, 3.11, 3.12 | `ApiHttp`, `franja_de`, `representar`, `crear_idempotente`, `cobrar_solicitud` | Escenarios 7, 9, 10, Extra B y `test_idempotencia.py` |
| Repositorio RNF-18 | Hexagonal | `RepositorioEnMemoria`, `RepositorioSqlite` | Escenario 11 y Extra A |

Los métodos técnicos del diagrama de secuencia se agrupan en `CasosDeUsoReservas.cancelar`, `_cancelar`, `_outbox`, `procesar_eventos`, `TrabajadorNotificaciones.procesar` y `ConsumidorPagos.procesar`. La clasificación se realiza dentro de `Reserva.cancelar`, por su `PoliticaCancelacion`. Los casos de uso conservan los nombres y las responsabilidades del dominio; los métodos de coordinación y de infraestructura adicionales no son entidades del modelo. La máquina de estados conserva VIGENTE, ACEPTADA, VENCIDA y CERRADA_POR_OCUPACION, con transiciones terminales y vencimiento al alcanzar los 15 minutos. Una oferta cerrada por reserva directa no vuelve a abrirse; el siguiente de la fila espera una liberación real.

Los once escenarios y los cuatro bloques de regresión se verifican con `assert`, además de seis pruebas unitarias de dominio y seis pruebas de integración de idempotencia (`test_idempotencia.py`). Estas últimas prueban tres respuestas perdidas, rechazo de cuerpo distinto con clave pendiente, replay de errores definitivos, reintento sin cargo duplicado, compensación si la franja se ocupa y compensación sin clave. Los casos de reserva con clave se comprueban en memoria y SQLite. La prueba de Docker debe ejecutarse en el equipo de entrega, ya que el entorno donde se preparó el código no dispone del comando docker. Las pruebas locales no prueban capacidad de 430 solicitudes/s ni disponibilidad de una infraestructura real.
