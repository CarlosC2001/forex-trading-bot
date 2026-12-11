# Tarea 65 — Cierre por vencimiento de GBPUSD en DEMO

**Implementado e integrado. Permanece desactivado.** El controlador prepara un único cierre de la posición GBPUSD vinculada al intento DEMO autorizado cuando vence su plazo de 12 horas. Se usaron mocks y archivos temporales para las ejecuciones simuladas. La preparación económica y la activación de la primera operación DEMO siguen en **NO GO**.

## Arquitectura y configuración

| Archivo | Cambio |
|---|---|
| [demo_time_limit.py](demo_time_limit.py) | Autoriza y concilia la posición, valida reloj y sesión, controla el vencimiento y registra las decisiones y la solicitud. |
| [config.py](config.py) | Añade el interruptor independiente, una autorización explícita por namespace, un lugar para las evidencias y la ruta de estado aislada de la cuenta. |
| [order_manager.py](order_manager.py) | Aplica las comprobaciones temporales antes de reservar el intento, vincula la prueba al namespace y al reloj de los deals, y coordina el cierre temporal con el cierre de emergencia existente. El monitor de swap de GBPUSD usa el fill normalizado cuando el controlador está habilitado. |
| [main.py](main.py) | Reutiliza la supervisión habitual, registra indisponibilidad, vuelve a consultar el snapshot tras un posible cierre y conserva la reconciliación durante la parada controlada. Se revisó su sintaxis sin ejecutarlo. |
| [tests/test_demo_time_limit.py](tests/test_demo_time_limit.py) | Pruebas de vencimiento, identidad, persistencia, cierre, swap y fallos con un simulador de la API. |

Los valores finales son `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False`, `ENABLE_DEMO_TIME_LIMIT=False`, `DEMO_TIME_LIMIT_AUTHORIZED_NAMESPACE=None` y `DEMO_TIME_LIMIT_EVIDENCE=None`. La ruta futura es `demo_time_limit.acct-<namespace>.sqlite3`. Las protecciones y el límite de un intento DEMO existentes siguen en vigor. Con el controlador desactivado no crea esa base ni consulta al bróker para cerrar.

### Identidad, plazo y persistencia

Para operar, el controlador requiere modo DEMO, riesgo conservador activo, permiso real desactivado y autorización separada del namespace actual. Comprueba servidor ICMarketsSC-Demo, login configurado, exclusión del login DEMO anterior, tipo de cuenta, moneda USD y permisos del terminal y de la cuenta. La entrada queda limitada a GBPUSD cuando se habilite el controlador.

El reclamo original debe vincular exactamente GBPUSD, dirección, magic, orden de entrada y, cuando esté registrado, deal confirmado. El controlador compara el ticket actual y el identificador de posición, verifica que todo incremento provenga de esa orden y comprueba el volumen neto. Rechaza incrementos ajenos, reversiones, historial incompleto o divergencias entre el libro de deals y la posición. Se aplica en hedging y netting. En netting o exchange exige además evidencia explícita de que el cierre dirigido al ticket está soportado en esa modalidad. Si el ticket cambia y queda sin poder atribuirse inequívocamente a la prueba, la gestión del vencimiento se bloquea para revisión manual. [MetaQuotes, ticket e identificador de posición](https://www.mql5.com/en/docs/constants/tradingconstants/positionproperties) · [Historial por posición](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py)

El plazo se fija con el primer deal de entrada confirmado que creó exposición. El controlador verifica `time` y `time_msc`, aplica únicamente el offset de **deals** acreditado y vinculado al reclamo, y exige una hora coherente con la ventana de envío. Se usa una ventana conservadora de hasta dos minutos tras reclamar la entrada. Una ejecución tardía o un reloj sin acreditar requiere intervención. La ventana de dos minutos no extiende el plazo después del fill. El vencimiento se calcula una vez como `fill_utc + 12 h` y se conserva tras reiniciar.

SQLite guarda ticket, identificador, orden y deals de apertura, dirección, volumen inicial y vigente, precio medio de apertura, plazo y evidencia temporal. También guarda avisos a 60 y 15 minutos, estado de cierre, solicitud y respuesta. El registro se confirma antes del único envío y se comparte con el cierre de emergencia para serializar ambos caminos del bot. Una interrupción después de registrar la intención mantiene el bloqueo del intento y obliga a conciliar. El controlador nunca desbloquea latches.

## Comportamiento al vencer

| Condición | Respuesta del controlador |
|---|---|
| SL, TP u otra salida confirmada antes del plazo | Registra el cierre cuando el historial y la ausencia de posición concuerdan. |
| Exposición abierta antes de 12 h | Actualiza volumen y emite los avisos que correspondan. La supervisión habitual continúa. |
| Exposición inequívoca al vencer | Verifica identidad, sesión vigente, cotización reciente, volumen, dirección y ausencia de orden pendiente. Requiere `order_check` correcto y política FOK o IOC. Registra la solicitud antes del envío y vuelve a verificar posición, cuenta, plazo y vigencia de la cotización. |
| Respuesta exitosa | Queda pendiente de conciliación hasta que posiciones e historial confirmen el cierre. |
| Parcial, rechazo, timeout, respuesta ambigua o interrupción | Conserva el intento, concilia el remanente y señala intervención manual si queda exposición. No inicia un segundo envío automático. |
| Mercado cerrado, cotización obsoleta o desconexión antes del envío | Registra la exposición vencida o el motivo de bloqueo. Mantiene la supervisión posible y puede volver a comprobar condiciones al recuperar servicio si aún no reservó un envío. |
| Posición mezclada, ajena o de identificación incierta | Bloquea el cierre automático y registra el motivo. |

La solicitud de vencimiento identifica la posición por ticket y usa la dirección contraria por el volumen vigente. No contiene una modificación de SL/TP. El sondeo y la reconciliación pueden solaparse con cambios del mercado o acciones externas. Las comprobaciones se repiten junto al envío y el bróker decide la ejecución final. No se garantiza un cierre exactamente a las 12 horas, una cotización concreta o financiación ilimitada tras vencer. [MetaQuotes, solicitud de mercado](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py) · [MetaQuotes, precomprobación](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)

## Reserva de swap y evidencias necesarias

Antes de reclamar una entrada, la función comprueba que el mercado esté abierto al inicio y que la sesión cubra el vencimiento proyectado incluso con la ventana de fill. Valora las tasas BUY/SELL en USD, coteja ambos débitos con los límites adversos aprobados y cuenta los eventos normales y triples de la ventana. Rechaza evidencia vencida, tasas distintas, cobertura insuficiente, rollover excepcional sin validar o un journal que no se puede escribir. Durante la posición, el monitor de swap conserva el bloqueo existente si las condiciones cambian o falta cobertura. El controlador de vencimiento mantiene la opción de reducir la exposición si se puede identificar y cerrar de forma segura.

La configuración futura exige tres objetos con `source`, `valid_from_utc` y `valid_until_utc` explícitos:

- `deal_clock` acredita `offset_hours` para los deals de la DEMO, separado de la calibración de ticks.
- `market` aporta `sessions_utc` ordenadas como intervalos de apertura inclusiva y cierre exclusivo. En netting, `netting_ticket_close_verified` exige evidencia adicional.
- `swap` aporta tasas `BUY` y `SELL`, `triple_day_mt5` y `schedule` concordante con los campos de reserva existentes. El esquema periódico requiere confirmar que el intervalo no tiene excepciones de rollover sin representar. Los débitos adversos, cobertura y reserva se cargan mediante la configuración económica conservadora de GBPUSD.

Los USD 0,12 BUY y USD 0,13 SELL por tres unidades a 0,01 lote son ejemplos del snapshot. Siguen pendientes los fees aplicables a la DEMO, la evidencia de deslizamiento adverso y los límites vigentes de swap, el calendario efectivo, la validez de la hora de los deals y las sesiones de ejecución. No se incorporaron cantidades provisionales a la configuración. [Bloqueos económicos](FOREX_BOT_TASK64_FINAL_BLOCKERS.md)

## Pruebas y decisión

Aprobaron **35 pruebas dirigidas** con Python 3.10, 29 del controlador y 6 regresiones del flujo existente. El análisis sintáctico de los cinco archivos Python modificados también pasó.

Las simulaciones verifican SL y TP antes de plazo, posición abierta a las 11 h, vencimiento exacto, desconexión y mercado cerrado, reinicios antes, durante y después del cierre, resultados completo, parcial, rechazado, ambiguo y timeout, bloqueo de cuenta, símbolo o ticket ajenos, netting mezclado, orden pendiente, deduplicación y evidencia de identidad y reloj ausente o inconsistente. Cubren cotización obsoleta, cobertura insuficiente, triple y excepciones de calendario. Las pruebas de integración seleccionadas ejercitan el flujo existente de signals, protección y conciliación con el controlador desactivado. [Pruebas del controlador](tests/test_demo_time_limit.py) · [Regresiones seleccionadas](tests/test_conservative_risk_integration.py)

Antes de la activación futura, completar y validar las evidencias, confirmar que las restricciones de sesión, reloj y tickets corresponden al servidor, ensayar el procedimiento ante exposición excedida y obtener autorización expresa para activar el controlador y para la única entrada GBPUSD. Revalidar con una señal M15 real el equity, la cotización, el margen, el riesgo máximo de 0,25 %, el límite agregado de 1 %, el límite diario de 1 %, el máximo general de tres posiciones y los latches de la prueba. Mantener disponible la supervisión hasta la conciliación.

No se conectó MT5 ni se ejecutó `main.py`. No hubo órdenes reales ni DEMO, activación, cambios de estrategia, SL/TP, Break Even, Trailing o latches de operación. Las llamadas simuladas al cierre quedaron en objetos mock.
