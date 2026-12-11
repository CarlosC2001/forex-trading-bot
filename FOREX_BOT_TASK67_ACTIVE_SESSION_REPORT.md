# Tarea 67 — GBPUSD DEMO durante sesiones activas

**Implementación y simulaciones completadas. Ejecución desactivada.** El launcher admite una entrada GBPUSD M15 durante una sesión efectiva abierta, aunque las 12 horas crucen un descanso diario. El vencimiento se mantiene en el primer fill confirmado UTC más 12 horas.

## Nueva política

| Situación | Comportamiento |
|---|---|
| GBPUSD abierto por la mañana o la tarde | El launcher comprueba identidad, permisos, reloj contrastado y cobertura del calendario. Una señal válida pasa por las validaciones habituales de cotización, SL/TP, spread, costes, margen y riesgo de 0,25 %. El volumen es 0,01 lote, con un único intento persistente. |
| Descanso antes del vencimiento | Conserva el plazo y sigue supervisando la posición. Una entrada nueva requiere mercado abierto. |
| Vencimiento durante un descanso, festivo o excepción confirmada | Persiste el estado de vencimiento y el motivo del cierre del mercado. El intento único sigue bloqueado. En la reapertura verificada, si el cierre aún no se solicitó, vuelve a comprobar posición, deals, volumen, permisos, cotización y `order_check`. |
| Mercado cierra entre la precomprobación y el envío del cierre | Registra que la solicitud quedó pendiente y admite reevaluación después de reabrir si el código pudo confirmar que aún no llamó a `order_send`. Una vez invocado el envío, el estado queda reservado y cualquier resultado parcial, rechazo o respuesta incierta requiere conciliación antes de otra actuación. |
| Fin de semana proyectado | Rechaza la entrada. El ensayo carece de cobertura para el gap de fin de semana. Una posición ya existente conserva la supervisión que el terminal permita. |
| Calendario sin cobertura, con huecos o caducado | Bloquea las entradas y cualquier cierre que dependa de una reapertura sin verificar. Si una posición sigue abierta, se mantiene pendiente de reconciliación. |

Las respuestas parciales o inciertas conservan el bloqueo de cierre. El supervisor registra un cierre completo solo cuando concuerdan el historial y la ausencia de la posición. Una desconexión, una sesión excepcional o la disponibilidad real de cotizaciones pueden aplazar la ejecución más allá de las 12 horas.

## Reserva económica

El cálculo cubre los rollovers fechados desde la entrada prevista hasta la salida proyectada. Mantiene el mínimo conservador de tres unidades y añade una unidad si el vencimiento puede quedar junto a una pausa que retrase el cierre. En ese caso cubre hasta la reapertura confirmada más 15 minutos, o hasta el extremo posterior del intervalo de fill y cierre si este es mayor. Por ejemplo, un rollover triple con vencimiento en la pausa reserva cuatro unidades. La valoración por dirección parte del doble del débito observado y redondea la reserva hacia arriba. El importe se incorpora al sizing antes de reservar el intento y queda persistido para recuperación. Si la reserva aumenta la pérdida estimada por encima del presupuesto, la señal se rechaza.

Se conservan los buffers de 20 puntos adversos por lado, la provisión de fees de USD 0,20 por operación de 0,01 y el spread implícito en Bid/Ask. Los límites generales permanecen en 1 % agregado, 3 posiciones y 1 % de pérdida diaria. La reserva cubre el coste modelado. El riesgo por gaps, cambios de tasa o falta de liquidez permanece. Las tasas y el cargo triple ordinario se verifican con las especificaciones vigentes. Las excepciones se consignan por fecha. [Swap de IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/swap-rates)

## Calendario y siguiente arranque

El launcher determina automáticamente si la sesión está abierta y hasta cuándo puede cubrir el vencimiento a partir de un **calendario fechado y vigente**. La API Python no expone un calendario efectivo por fecha con excepciones. La función nativa MQL5 documentada devuelve sesiones por día de la semana. IC Markets indica que el horario exacto puede cambiar y debe comprobarse en la plataforma. Por eso el launcher toma un solo archivo de calendario contrastado con la especificación GBPUSD y los avisos de excepción aplicables. [API Python de MT5](https://www.mql5.com/en/docs/python_metatrader5) · [Sesiones semanales de MQL5](https://www.mql5.com/en/docs/marketinformation/symbolinfosessiontrade) · [Horarios de IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/trading-hours)

El archivo operativo `GBPUSD_DEMO_CALENDAR.json` queda pendiente de evidencia para la fecha de prueba. Su formato es el siguiente.

| Campo | Contenido |
|---|---|
| `server`, `symbol` | `ICMarketsSC-Demo` y `GBPUSD`. |
| `source`, `verified_at_utc` | Referencia de la especificación de la cuenta y las excepciones de la fecha, y hora UTC de comprobación. La comprobación tiene una vigencia máxima de 24 horas. |
| `valid_from_utc`, `valid_until_utc` | Intervalo que está efectivamente cubierto. Debe cubrir la entrada, el vencimiento, una posible reapertura y el margen posterior de cierre. |
| `periods_utc` | Filas `[inicio, fin, tipo]`, ordenadas y contiguas desde el inicio hasta el fin de la cobertura. Tipos `open`, `daily_break`, `weekend`, `holiday` o `exception`. |
| `rollovers_utc` | Filas `[hora UTC, unidades]`, ordenadas y sin duplicados. Se declara cada rollover de la cobertura, con 1 unidad ordinaria, 3 para el triple ordinario y el multiplicador efectivo para las excepciones. El arreglo vacío solo corresponde a una cobertura sin cargos de rollover programados. |

Las fechas aceptan ISO 8601 con `Z` o `+00:00` en Python 3.10. Tras aportar ese archivo y autorizar expresamente la prueba, el comando único desde el PowerShell del escritorio donde está abierto MT5 es el siguiente.

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\run_demo_gbpusd_trial.ps1' -AuthorizeVirtualDemo -CalendarPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\GBPUSD_DEMO_CALENDAR.json'
```

Para una recuperación autorizada se usa el mismo comando con `-Recover`. Puede restaurar una posición atribuida durante un descanso verificado. Conserva el plazo y la reserva persistidos y carece de autorización para una segunda entrada. Si la reapertura real queda fuera de la evidencia vigente, se requiere un calendario actualizado para la recuperación o conciliación supervisada en MT5. La prueba sigue condicionada al preflight real de cuenta, reloj, permisos y ejecución.

## Archivos y verificación

| Archivo | Cambio |
|---|---|
| [demo_sessions.py](demo_sessions.py) | Valida periodos UTC fechados, cobertura, reapertura y rollovers ponderados. |
| [demo_gbpusd_trial.py](demo_gbpusd_trial.py) y [run_demo_gbpusd_trial.ps1](run_demo_gbpusd_trial.ps1) | Sustituyen los dos argumentos de sesión por un archivo de calendario. |
| [demo_time_limit.py](demo_time_limit.py) | Calcula la cobertura de salida y conserva el vencimiento durante la pausa. |
| [order_manager.py](order_manager.py) | Aplica y persiste el coste presupuestado por señal. Supervisa la cobertura hasta su fin y vuelve a comprobar el mercado antes de enviar. |
| [test_demo_gbpusd_trial.py](tests/test_demo_gbpusd_trial.py) y [test_task66_preflight.py](tests/test_task66_preflight.py) | Añaden casos de sesiones, bloqueo de calendario y el ciclo simulado con descanso. |
| [FOREX_BOT_GBPUSD_DEMO_SUPERVISED.md](FOREX_BOT_GBPUSD_DEMO_SUPERVISED.md) | Señala el procedimiento actualizado de la Tarea 67. |

**64 pruebas con mocks aprobadas**. Cubren sesiones abiertas de mañana y tarde, festivo y fin semanal, fechas inválidas y datos caducados, rollover normal y triple, riesgo del lote mínimo, ciclo de apertura, descanso, vencimiento, reapertura y cierre, desconexión, reinicio, respuesta parcial o incierta, identidad, exposición previa, intento único y banderas. La sintaxis de PowerShell y de los seis archivos Python revisados también pasó.

`TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False` y `ENABLE_DEMO_TIME_LIMIT=False`. Se preservaron la estrategia, SL/TP, Break Even, Trailing, los latches y los históricos. `main.py` y el launcher operativo quedaron sin ejecutar. Las llamadas de órdenes se simularon y MT5 quedó sin consultar.
