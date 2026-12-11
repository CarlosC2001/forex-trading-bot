# Tarea 60 — GBPUSD y USDJPY en sombra

**GBPUSD sigue siendo el primer candidato y USDJPY el segundo. Ninguno está listo para una orden DEMO.** La evaluación de los nueve casos archivados avanzó sin esperar una señal nueva. Sigue pendiente una valoración con costes completos y, en USDJPY, la validación de la conversión monetaria aplicable. XAUUSD y BTCUSD quedan fuera de este diagnóstico. [Evidencia anterior](FOREX_BOT_TASK59_REPORT.md)

## Nueve candidatos archivados

Se reprodujeron seis candidatos de GBPUSD y tres BUY de USDJPY con las reglas M15 existentes. Cada fila conserva el SL que generó la estrategia. **Las horas mostradas son aperturas de barra según el epoch del archivo, cuya equivalencia con UTC aún no está acreditada para septiembre.** El primer SELL de GBPUSD se evaluó al cierre de la barra de las 16:30, a las 16:45. El primer BUY de USDJPY se evaluó al cierre de la barra de las 13:00, a las 13:15 según ese mismo reloj. [Auditoría](backtesting/task58_readiness.py) · [Inventario histórico](FOREX_BOT_TASK58_READINESS.md)

La distancia del SL se trasladó al Bid del snapshot separado de noviembre. Se usaron el spread Bid/Ask de ese snapshot, el valor de pérdida por tick, el mínimo de 0,01 lote y el redondeo adverso en la rejilla de precios. BUY se valora desde Ask y SELL desde Bid. El caso adverso suma 5 puntos en el fill y 5 al ejecutar el SL. Son **supuestos de investigación**, con spread incorporado una sola vez. El presupuesto ilustrativo es **USD 2,50**, el 0,25 % de los USD 1.000 observados entonces. Los márgenes de la última columna los calculó MT5 en el sondeo anterior para el mínimo a la cotización nominal. El margen adverso y el equity aplicable a una entrada futura siguen pendientes. [Snapshot y sondeo](FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Valoración monetaria MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) · [Cálculo de margen MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py)

| Símbolo y lado | Apertura archivada | SL original | Lote mín. | Pérdida nominal / adversa 5+5, USD | Débito triple observado, USD | Adversa + débito antes de fees / holgura frente a 2,50, USD | Margen nominal observado, USD |
|---|---|---:|---:|---:|---:|---:|---:|
| GBPUSD SELL | 04 sep 16:30 | 1,3527279024 | 0,01 | 1,510 / 1,610 | 0,124 | 1,734 / 0,766 | 13,12 |
| GBPUSD BUY | 07 sep 18:00 | 1,3535904103 | 0,01 | 0,810 / 0,910 | 0,116 | 1,026 / 1,474 | 13,12 |
| GBPUSD BUY | 07 sep 18:15 | 1,3536143095 | 0,01 | 0,800 / 0,900 | 0,116 | 1,016 / 1,484 | 13,12 |
| GBPUSD BUY | 08 sep 16:45 | 1,3541111427 | 0,01 | 1,170 / 1,270 | 0,116 | 1,386 / 1,114 | 13,12 |
| GBPUSD BUY | 08 sep 17:15 | 1,3541188934 | 0,01 | 1,250 / 1,350 | 0,116 | 1,466 / 1,034 | 13,12 |
| GBPUSD BUY | 08 sep 17:30 | 1,3543307582 | 0,01 | 1,210 / 1,310 | 0,116 | 1,426 / 1,074 | 13,12 |
| USDJPY BUY | 08 sep 13:00 | 153,7457760435 | 0,01 | 1,928 / 1,990 | 0,000 observado | 1,990 / 0,510 | 10,00 |
| USDJPY BUY | 08 sep 13:15 | 153,8190063261 | 0,01 | 1,877 / 1,940 | 0,000 observado | 1,940 / 0,560 | 10,00 |
| USDJPY BUY | 08 sep 14:30 | 153,9869013214 | 0,01 | 1,746 / 1,809 | 0,000 observado | 1,809 / 0,691 | 10,00 |

Para los nueve casos, **comisión publicada USD 0 por lote y lado**, fees adicionales sin verificar, reserva operativa sin validar. El débito de la tabla simula un evento triple con las tasas observadas. En USDJPY BUY, el cero refleja una tasa acreedora en el snapshot y el modelo excluye ese crédito. No se usó como reserva a favor del lote. Los valores de pérdida por tick y por lote del snapshot fueron USD 1,00 para GBPUSD y USD 0,625821 para USDJPY. En el segundo ya está incorporada la conversión del snapshot. La evaluación en sombra pide a MT5 un importe en moneda de cuenta en vez de reutilizar esa tasa. Ninguna de las nueve filas acredita viabilidad con costes completos. [IC Markets SC, cuenta Standard](https://www.icmarkets.sc/en/trading-accounts/overview) · [Evaluación económica anterior](FOREX_BOT_TASK58_READINESS.md)

## Costes que se pueden cerrar antes de una señal

| Rubro | Evidencia disponible | Pendiente |
|---|---|---|
| Comisión y fees | Tarifa publicada Standard de USD 0 por lote y lado. El ledger anterior recoge fees en cero para su muestra. | Confirmación aplicable a la DEMO por símbolo de cargos adicionales de apertura y cierre, incluidos los de conversión si los hubiera. Registrar importe, moneda, fuente y vigencia. |
| Spread | Bid/Ask vivo en el diagnóstico anterior. GBPUSD 9–10 puntos y USDJPY 9 puntos. | Usar la cotización viva para el caso futuro. La diferencia frente a ticks históricos no prueba el markup de estos símbolos ni la ejecución. |
| Slippage | Sensibilidad de 5+5 puntos de la tabla. | Presupuestos justificables de entrada y stop con condiciones de ejecución y pares trazables de cotización y fill, por instrumento. Los gaps pueden superar el escenario. |
| Swap | GBPUSD BUY −3,872 / SELL −4,136 puntos. USDJPY BUY +8,460 / SELL −17,292 puntos. | Confirmar tasas vigentes y débito adverso por dirección, en USD. Acreditar el calendario efectivo en UTC, miércoles triple, DST, festivos y excepciones, y aprobar una política de permanencia. |
| Conversión | GBPUSD tiene beneficio en USD. USDJPY tiene beneficio en JPY y margen en USD. | Para USDJPY, valoración JPY→USD vigente mediante MT5, también para el débito de swap, y cualquier cargo de conversión. Para ambos, registrar margen nominal y adverso con el contrato y el saldo de la nueva valoración. |

El registro de investigación sigue sin fichas verificadas para GBPUSD y USDJPY. El modo en sombra informa cada ausencia o dato vencido. Las tarifas y los límites de coste se pueden documentar y contrastar con los nueve stops sin esperar una señal. La autorización de una entrada requiere, además, el SL, el equity, el margen y la cotización del momento. [Registro](backtesting/multi_symbol_readiness.json) · [IC Markets SC, swap](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [IC Markets SC, sesiones](https://www.icmarkets.sc/en/trading-pricing/trading-hours)

## Dos políticas de permanencia para una DEMO futura

| Política | Cómo se aplicaría | Diferencia con la estrategia y fallo operativo |
|---|---|---|
| **A. Intradía, con salida antes del rollover** | Confirmar el corte aplicable en UTC y la última ventana realmente negociable. Admitir solo entradas con margen de tiempo suficiente. Definir aviso y quién está autorizado a cerrar manualmente antes del corte si SL/TP siguen abiertos. Si ese plan falla, se necesita una reserva de contingencia validada. | La estrategia original permite mantener posiciones tras ese corte. Una salida manual por horario altera la prueba y requiere autorización específica. Caídas de conexión, falta de liquidez y cierres pueden impedir salir a tiempo y generar swap. El controlador vigente exige reserva direccional documentada. Esta opción no justifica configurarla en cero. |
| **B. Horizonte experimental de 12 horas** | Reservar desde la hora hipotética de fill los débitos de todos los rollovers aplicables. Exigir cobertura de un evento y hasta tres unidades ponderadas para 12 h según el controlador. Acordar alerta previa, renovación de cobertura con datos vigentes y actuación manual autorizada si la posición sigue abierta. | Las 12 h acotan el cálculo de la reserva. Para convertirlas en duración máxima efectiva haría falta autorizar una intervención que la estrategia no ejecuta por sí sola. Si el mercado está cerrado o hay desconexión, el vencimiento no garantiza una salida. Mantener el bloqueo de nuevas entradas y conciliar la posición y el carry al recuperar servicio. |

En ambas políticas, SL/TP, Break Even y Trailing conservan sus reglas. Si el horizonte futuro no queda cubierto, mantener bloqueada la entrada. El mecanismo existente valida importe, moneda, edad de la fuente y cobertura normal y triple. El presupuesto no descuenta swap acreedor. [Contrato de reserva](conservative_risk.py) · [Supervisión existente](trade_manager.py)

## Diagnóstico de filtros y comando en sombra

La opción `diagnostic` de la estrategia registra símbolo, última apertura de vela cerrada, entradas de indicadores, condiciones y umbrales efectivamente comprobados, aprobaciones, primer rechazo y puntuaciones cuando el flujo llega a calcularlas. Las comprobaciones posteriores al rechazo quedan sin evaluar. El resultado y los umbrales de la estrategia se conservan. El informe en sombra incluye SL/TP solo con un candidato válido. [Estrategia](strategy.py)

Cada invocación evalúa una vez GBPUSD y USDJPY con la DEMO autorizada, Python 3.10 y el terminal local abierto. Se valida la identidad, el reloj respecto a NTP, el avance del tick y la correspondencia entre última M15 cerrada y barra en curso. La barra en curso sirve para ubicar la última cerrada. No participa en la decisión. La base `shadow_m15.sqlite3` mantiene la última barra por namespace de cuenta y símbolo con una transacción independiente. Un reinicio del comando conserva la deduplicación. La consulta puede volver a leer datos para identificar la vela, pero una vela repetida no vuelve a evaluarse como nueva.

Con candidato, el auxiliar pide una cotización y un snapshot de cuenta nuevos y compara la pérdida y el margen nominales y adversos del mínimo. Avisa si el reloj de la cotización no se puede calibrar, cambió la vela, la cotización caducó, la lectura de cuenta tardó más de cinco segundos, o expiraron los datos de costes y swap. MT5 no facilita un timestamp de origen para el snapshot de cuenta. Se controla el tiempo de lectura y de uso local, junto con revalidaciones de identidad. Con o sin señal se informan las faltas de evidencia económica que se puedan comprobar. El auxiliar no certifica puertas de ejecución de la cuenta como exposición, pérdida diaria o latch. No abre el estado de trading ni invoca órdenes, cambios de posiciones o Telegram.

Los informes por símbolo, resumen y etapas se guardan bajo `backtesting/diagnostics/tarea60_runs/` con el supervisor local existente. **Comando preparado y pendiente de ejecución real.**

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1' -Task60Shadow
```

## Pruebas, cambios y condiciones para una primera orden

**15 pruebas dirigidas aprobadas.** Las 12 nuevas cubren vela sin señal, filtro descartado, reproducción de un candidato archivado con el mismo SL y resultado con y sin diagnóstico, riesgo adverso, cargos completos e incompletos, conversión JPY→USD, swap insuficiente y vencido, cotización y cuenta obsoletas, cuenta equivocada, deduplicación entre invocaciones y preservación del estado simulado de trading. Se comprobaron las ausencias de órdenes y publicaciones de trading en los mocks. Tres regresiones verificaron reloj M15, cálculo sin duplicar spread y preservación de configuración y latches en el lanzador existente. El parser de PowerShell encontró cero errores y reconoció las opciones del wrapper. La sesión real en sombra queda pendiente. [Pruebas nuevas](backtesting/test_task60_shadow.py) · [Pruebas anteriores seleccionadas](backtesting/test_task58_readiness.py) · [Pruebas del lanzador](backtesting/diagnostics/test_tarea54_connection.py)

| Archivo | Cambio |
|---|---|
| [strategy.py](strategy.py) | Instrumentación opcional de las comprobaciones M15. |
| [backtesting/diagnostics/tarea60_shadow_readonly.py](backtesting/diagnostics/tarea60_shadow_readonly.py) | Diagnóstico aislado, validación económica de solo lectura y deduplicación. |
| [backtesting/diagnostics/tarea58_missing_readonly.py](backtesting/diagnostics/tarea58_missing_readonly.py) | Reutilización de ventana M15 verificada y cálculo del mínimo con buffers explícitos. Se conservan los valores por defecto de la Tarea 58. |
| [backtesting/diagnostics/tarea54_readonly.py](backtesting/diagnostics/tarea54_readonly.py) y [run_tarea54_local.ps1](backtesting/diagnostics/run_tarea54_local.ps1) | Opción de arranque en sombra sobre la conexión protegida y limitada existente. |
| [backtesting/task58_readiness.py](backtesting/task58_readiness.py) | Selección opcional de símbolos para limitar la auditoría offline. |
| [backtesting/test_task60_shadow.py](backtesting/test_task60_shadow.py) | Pruebas dirigidas de señales, costes, reloj, deduplicación y aislamiento. |

Antes de autorizar una primera orden, completar costes y reserva de GBPUSD, elegir y aprobar una de las políticas, y comprobar una señal M15 vigente en sombra con resultado económico completo. Para operar haría falta autorización explícita de una única entrada, verificar cuenta, ausencia de conflictos de exposición y estado del latch, y conservar 0,25 % por operación, 1 % agregado, tres posiciones generales y 1 % de pérdida diaria. La prueba sigue limitada a una posición y un intento. Después del fill se requiere reconciliación de volumen, SL/TP y riesgo, sin reintento ante un resultado incierto, y supervisión hasta cierre confirmado.

Se mantienen `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. El trabajo se hizo con datos archivados y mocks, sin ejecutar `main.py`, conectar a MT5, operar, activar cierres temporales ni modificar históricos o estados de trading.
