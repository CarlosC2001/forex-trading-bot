# Tarea 61 — Resultados Shadow y seguimiento M15

**GBPUSD y USDJPY descartaron la misma vela por distancia a la EMA20.** GBPUSD cerró a −2,528 ATR y USDJPY a −1,728 ATR de su EMA20, frente al máximo absoluto de 1,25 en ambos. Los archivos registran el rechazo explícito de la estrategia. El seguimiento de futuros cierres quedó preparado y probado con mocks. Ningún símbolo queda autorizado para una operación DEMO.

## Evidencia de la ejecución Shadow

Se leyeron los seis archivos del directorio `20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237`. El resumen y los dos informes coinciden con las etapas de apertura, evaluación y desconexión de la API. `stdout.txt` y `stderr.txt` están vacíos. El snapshot registró USD 1.000 de equity y margen libre, y USD 0 de margen usado. La lista de posiciones no se consultó ni se guardó en este diagnóstico. Se registraron cero órdenes, cero mensajes de Telegram y el estado de entrada de producción como `not_accessed`. [Resumen](backtesting/diagnostics/tarea60_runs/20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237/summary.json) · [Etapas](backtesting/diagnostics/tarea60_runs/20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237/initialize.jsonl)

La vela evaluada abrió el **19 de noviembre de 2026 a las 17:00 UTC y cerró a las 17:15 UTC** en ambos símbolos. El epoch bruto de apertura fue `1795114800`. Se observó un desfase de +2 horas entre el reloj bruto y la referencia independiente en esta sesión. El flujo aceptó la ventana de 250 velas, verificó el alineamiento de la última cerrada y la barra en formación y recibió precios finitos y positivos. Los ticks, tras calibración, precedían a su observación independiente unos 132 ms en GBPUSD y 100 ms en USDJPY. El desfase queda documentado para esta observación en vivo. [GBPUSD](backtesting/diagnostics/tarea60_runs/20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237/GBPUSD.json) · [USDJPY](backtesting/diagnostics/tarea60_runs/20261119T171624Z_cd253be9c1954f0cbfc2499b91bb2237/USDJPY.json) · [Validación M15](backtesting/diagnostics/tarea58_missing_readonly.py)

| Dato | GBPUSD | USDJPY |
|---|---:|---:|
| Apertura / cierre | 1,31128 / 1,31044 | 159,764 / 159,674 |
| ADX / mínimo | 31,9180 / 25 | 31,2968 / 27 |
| RSI / intervalo permitido | 29,8307 / 25–70 | 38,8219 / 25–70 |
| EMA20 | 1,3129499765 | 159,8355249662 |
| EMA50 | 1,3139908813 | 159,7752853456 |
| ATR | 0,0009928767 | 0,0934857450 |
| MACD / señal MACD | −0,0011705800 / −0,0008087190 | −0,0121007566 / +0,0121452447 |
| MACD de la vela cerrada anterior | −0,0010903725 | +0,0018436337 |
| Distancia `(cierre − EMA20) / ATR` / máximo absoluto | **−2,527984 / 1,25** | **−1,727803 / 1,25** |
| Mensaje exacto guardado | `precio a -2.53 ATR de EMA20 (máximo 1.25)` | `precio a -1.73 ATR de EMA20 (máximo 1.25)` |
| Bid / Ask de observación | 1,31025 / 1,31035 | 159,649 / 159,659 |
| Spread de observación | 10 puntos | 10 puntos |

Los dos símbolos aprobaron configuración, disponibilidad de vela, columnas requeridas, datos numéricos y finitos, precios y ATR positivos, rango válido del RSI, umbral de ADX y límites de RSI. El filtro de sesión estaba desactivado. El primer rechazo fue el filtro EMA20/ATR. La puntuación por dirección, la confirmación e impulso del MACD, el SL/TP y la valoración de riesgo de una entrada quedaron sin evaluar. Que el informe contenga los valores de MACD permite auditarlos como insumos y el trazo no registra una decisión de MACD para esta vela. [Reglas de estrategia](strategy.py)

La reejecución de las reglas con los valores de indicadores guardados reprodujo exactamente ambos trazos y motivos, incluyendo los filtros aprobados. Es una comprobación de la decisión con los insumos observados. Los informes no guardan las 250 velas completas para recalcular los indicadores de forma independiente. En los archivos revisados no aparece un error de datos o IPC tratado como `no_signal`. Los bloqueos económicos se registraron por separado para BUY y SELL. [Prueba de reproducibilidad local](backtesting/test_task61_watch.py)

## Preparación económica conjunta

El 0,25 % de USD 1.000 son **USD 2,50** para los escenarios del snapshot. El lote mínimo y paso observados eran de 0,01. El informe de la Tarea 60 conserva la sensibilidad de los nueve candidatos archivados. El sondeo reciente no aportó un candidato para comprobar el riesgo y margen de una entrada concreta. [Nueve candidatos y sus SL](FOREX_BOT_TASK60_REPORT.md)

| Rubro | Evidencia disponible | Pendiente para DEMO |
|---|---|---|
| Comisión y fees | IC Markets Standard publica USD 0 por lote y lado. El ledger anterior registró fees en cero en su muestra. Los campos de verificación económica del Shadow quedaron vacíos. | Confirmar los cargos separados de entrada y salida aplicables por símbolo en la cuenta DEMO Standard/USD, con moneda, fuente y vigencia. Acreditar cualquier cargo de conversión. |
| Bid/Ask y deslizamiento | En esta sesión ambos spreads fueron 10 puntos. Los 5+5 puntos de los ejercicios previos son un supuesto de sensibilidad. | Usar Bid/Ask vigente y justificar márgenes adversos para entrada y SL con evidencia vinculada de cotización y fill. El spread se incorpora una vez. |
| Conversión | GBPUSD liquida beneficio en USD. USDJPY en JPY, con conversión a USD ya incorporada en la valoración de su snapshot. | Obtener la valoración monetaria vigente de MT5 para pérdidas y margen. Acreditar también la conversión de los débitos de swap de USDJPY. |
| Swap BUY y SELL | GBPUSD −3,872 / −4,136 puntos. USDJPY +8,460 / −17,292 puntos. Son tasas observadas anteriormente. El bróker publica rollover triple de Forex el miércoles. | Confirmar tasas y débito adverso por lado en USD. Acreditar la hora efectiva en UTC, el calendario, el triple real, excepciones, vigencia y reserva. El crédito observado del BUY de USDJPY se excluye del presupuesto. |
| Cobertura temporal | La Tarea 60 describió una política intradía y una de 12 horas. La estrategia original puede mantener una posición abierta al superar ambos cortes. | Aprobar una política y documentar quién interviene si vence la cobertura, con un plan para rollover triple, desconexión y mercado cerrado. El seguimiento solo observa. |
| Riesgo y margen del mínimo | GBPUSD, seis casos con USD 1,016–1,734 de pérdida adversa y triple observado, antes de fees. USDJPY, tres BUY con USD 1,809–1,990 en sensibilidad, sin descontar el crédito observado y antes de fees. Márgenes nominales previos USD 13,12 y 10,00. | Comprobar la pérdida total y margen adverso para el SL real con equity y precios vigentes, cargos completos y reserva validada. Los márgenes previos no acreditan los futuros. |

GBPUSD sigue primero por la mayor holgura ilustrativa y porque su beneficio se valora directamente en USD. USDJPY requiere además confirmar la valoración JPY→USD. Ninguna de las políticas temporales quedó aprobada. [IC Markets SC, Standard](https://www.icmarkets.sc/en/trading-accounts/overview) · [Rollover](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Sesiones](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Valoración MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py)

## Seguimiento Shadow preparado

El lanzador anterior evaluaba solo una vez. La opción nueva reutiliza la conexión protegida, el evaluador, la valoración hipotética de solo lectura y la deduplicación Shadow. Espera **el primer cierre M15 posterior al inicio**, con una pausa de tres segundos para que aparezca la nueva barra en curso. Revalida el terminal y la identidad DEMO por ciclo y símbolo, y renueva NTP para cada cierre. Solo admite la vela esperada dentro de los 45 segundos siguientes al cierre. Hace un intento de observación por símbolo y cierre. Si la cotización o vela todavía no está disponible, pasa al siguiente cierre. Las ventanas perdidas, las cotizaciones ausentes u obsoletas y los errores de reloj quedan separados de `no_signal`. Tras una pausa o reinicio espera un cierre futuro y no rellena velas anteriores.

Se limita a GBPUSD y USDJPY. Cada evaluación guarda los filtros, el rechazo o candidato hipotético y, según corresponda, el cálculo de riesgo y margen del mínimo con sus bloqueos. Se comparte la base **exclusiva del diagnóstico** `shadow_m15.sqlite3` con la Tarea 60. Su marca de última vela por cuenta y símbolo previene duplicados entre las dos modalidades. El auxiliar solo consulta la DEMO autorizada y no accede al estado de entrada, a operaciones, a latches o a Telegram. [Seguimiento](backtesting/diagnostics/tarea61_shadow_watch.py) · [Evaluador](backtesting/diagnostics/tarea60_shadow_readonly.py)

El comando de abajo prepara una observación de **60 minutos**. Acepta de 1 a 240 minutos. El supervisor limita el auxiliar a 512 MiB y 4 MiB de salida total, con el registro de eventos limitado internamente a 3 MiB y un margen externo de tiempo de 30 segundos. Se imprimirá el directorio de ejecución al iniciar. Se guardan `shadow_events.jsonl`, `summary.json` y las etapas IPC en `backtesting/diagnostics/tarea60_runs/watch_*/`.

Para detenerse limpiamente, crear el archivo vacío `stop.request` en el directorio impreso. El auxiliar termina la consulta en curso, evita iniciar otro símbolo, guarda el resumen y desconecta la API en la ruta normal. Al pulsar Ctrl+C, el supervisor solicita la misma parada y concede hasta ocho segundos para salir. Si se bloquea la API o se rebasa un límite, el supervisor puede terminar el auxiliar. El proceso MetaTrader se conserva. La parada cooperativa se probó con mocks. La interacción real con Ctrl+C de la consola Windows queda por confirmar. [Lanzador](backtesting/diagnostics/run_tarea54_local.ps1) · [Límites del supervisor](backtesting/diagnostics/tarea54_launcher_helpers.ps1)

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1' -Task61Watch -WatchMinutes 60
```

## Pruebas y condiciones antes de una DEMO

**13 pruebas dirigidas aprobadas**, ocho nuevas y cinco regresiones seleccionadas. Cubren la reproducción de descartes, cierres futuros, deduplicación, registro del candidato hipotético y su bloqueo económico, ventanas perdidas, pérdida de NTP, cuenta equivocada, parada cooperativa y desconexión IPC, límites de log, cotización obsoleta, valoración en la moneda de cuenta, reserva insuficiente, y preservación del estado y ausencia de órdenes o mensajes. El parser de PowerShell y las comprobaciones de límites del supervisor con objetos simulados también pasaron. [Pruebas nuevas](backtesting/test_task61_watch.py) · [Pruebas Shadow](backtesting/test_task60_shadow.py) · [Pruebas de conexión](backtesting/diagnostics/test_tarea54_connection.py)

Antes de autorizar una operación hace falta cerrar la ficha económica de GBPUSD, acordar la política temporal y recabar una señal vigente con riesgo de SL, fees, slippage y reserva dentro del **0,25 %**. También deben comprobarse margen, posiciones y órdenes previas, límite agregado del 1 %, máximo de tres posiciones, pérdida diaria de 1 %, y estado de cuenta y latch para **una posición y un intento**. La autorización de esa orden debe ser explícita. La supervisión y reconciliación posterior al fill seguirían el procedimiento existente. [Controles de cuenta y orden](order_manager.py) · [Política económica previa](FOREX_BOT_TASK60_REPORT.md)

Esta tarea leyó los archivos guardados y ejecutó pruebas aisladas. Se mantiene `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. El seguimiento real no se ejecutó. La estrategia, SL/TP, Break Even, Trailing y los estados persistentes de operaciones se conservaron.
