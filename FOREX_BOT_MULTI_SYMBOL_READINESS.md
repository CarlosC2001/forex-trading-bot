# Preparación de GBPUSD, USDJPY, XAUUSD y BTCUSD

Los cuatro símbolos tienen configuración M15 en la estrategia y un diagnóstico común preparado. **Ninguno está listo todavía para una entrada DEMO.** GBPUSD es el primer candidato para validar en el terminal. EURUSD queda fuera del diagnóstico, del registro de costes y del procedimiento de validación de entradas de esta tarea.

## Estado por instrumento

| Instrumento | Datos históricos | Timestamp | Spread | Costes | Swap | Margen | Riesgo | Estado |
|---|---|---|---|---|---|---|---|---|
| GBPUSD | 576 barras M15 y 98.667 ticks. 95/96 barras reconstruidas exactamente | Epoch preservado. UTC absoluto por verificar | Mediana 0,00002. Comparación Standard pendiente | Comisión pública Standard de referencia. Fees y slippage pendientes | Modo 1, BUY −3,916 / SELL −4,092 en snapshot. Reserva pendiente | GBP como moneda de margen. Cotizar BUY/SELL en USD | Lote mínimo y SL de una señal real pendientes de valoración | BLOQUEADO POR INCERTIDUMBRE DE PRECIOS/TIEMPO |
| USDJPY | 576 barras y 122.535 ticks. 93/96 barras exactas | Epoch preservado. UTC absoluto por verificar | Mediana 0,001. Comparación Standard pendiente | Comisión pública Standard de referencia. Fees, slippage y conversión histórica pendientes | Modo 1, BUY +8,379 / SELL −17,204 en snapshot. Valorar en USD | Moneda de margen USD. Requerimiento por calcular | Profit en JPY, presupuesto en USD. Lote mínimo pendiente | BLOQUEADO POR INCERTIDUMBRE DE PRECIOS/TIEMPO |
| XAUUSD | 542 barras. CSV de ticks vacío, cuatro tramos vacíos | Epoch de barras preservado. Sin pares de ticks para contrastar | Campo M15 disponible. Spread Bid/Ask histórico desconocido | Comisión pública Standard de referencia. Fees y slippage pendientes | Modo 1, BUY −52,657 / SELL +35,946 en snapshot. Reserva pendiente | Moneda de margen XAU. Requerimiento por calcular en USD | Lote mínimo pendiente. Considerar pausa diaria y gaps | PENDIENTE DE DATOS |
| BTCUSD | 765 barras y 1.257.824 ticks. 74/96 barras exactas | Epoch preservado. UTC absoluto por verificar | Mediana 5,00 en precio. Base de precios pendiente | Tarifa aplicable al CFD y slippage pendientes de confirmación específica | Modo 5, BUY −20 / SELL 0 en snapshot. Calendario y unidades pendientes | Modo de cálculo 2. Requerimiento por calcular | Lote mínimo y SL pendientes. El calendario incluye fin de semana | BLOQUEADO POR INCERTIDUMBRE DE PRECIOS/TIEMPO |

La clasificación indica el bloqueo principal. Los cuatro siguen pendientes también de los costes y del riesgo con equity vigente. Las pruebas sintéticas incluyen rechazos por riesgo, pero la evidencia actual no demuestra que algún instrumento sea inviable por capital en esta cuenta.

## Especificaciones disponibles

Estos son datos observados en el [snapshot local de MT5 del 16 de noviembre de 2026 a las 02:32 UTC](backtesting/current_symbol_specs_demo_2026-11-15.json). El servidor registrado es ICMarketsSC-Demo y el tipo registrado es DEMO. La identidad de la cuenta vinculada en la actualidad, las condiciones Standard y la vigencia de esos valores deben contrastarse antes de utilizarlos.

| Símbolo exacto | Vol. mín. / paso / máx. | Contrato por lote | Dígitos / point / tick size | Tick valor pérdida / ganancia por lote, tal como se informó | Moneda base / beneficio / margen | Spread snapshot, puntos | Stops / freeze, puntos |
|---|---|---:|---|---|---|---:|---|
| GBPUSD | 0,01 / 0,01 / 200 | 100.000 | 5 / 0,00001 / 0,00001 | 1 / 1 | GBP / USD / GBP | 10 | 0 / 0 |
| USDJPY | 0,01 / 0,01 / 200 | 100.000 | 3 / 0,001 / 0,001 | 0,625966 / 0,625931 | USD / JPY / USD | 9 | 0 / 0 |
| XAUUSD | 0,01 / 0,01 / 100 | 100 | 2 / 0,01 / 0,01 | 1 / 1 | XAU / USD / XAU | 18 | 0 / 0 |
| BTCUSD | 0,01 / 0,01 / 10 | 1 | 2 / 0,01 / 0,01 | 0,01 / 0,01 | USD / USD / USD | 500 | 0 / 0 |

Los cuatro figuraban con modo de negociación 4. Los niveles cero de aquel snapshot no garantizan la aceptación de SL/TP hoy. Se deben comprobar la rejilla de precio, la distancia desde el lado ejecutable y el nivel de congelación. El margen inicial bruto de las especificaciones tampoco equivale al margen en USD para el lote mínimo. MT5 calcula margen y P/L hipotéticos en moneda de cuenta con las condiciones vigentes. Para USDJPY, el diagnóstico permite contrastar la conversión JPY → USD sin adoptar un valor por pip fijo. [MetaQuotes, propiedades del símbolo](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants) · [Cálculo de margen](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py) · [Cálculo de P/L](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py)

La estrategia tiene parámetros propios por instrumento. Los cuatro usan SL de 1,5 ATR y TP de 3 ATR en la configuración, con umbrales propios de Break Even y Trailing. Los cuatro archivos M15 incluyen calentamiento suficiente para el día de la muestra. Los límites de spread del bot, en unidades de precio, son 0,00030, 0,030, 0,50 y 100,00 respectivamente. Estos umbrales son filtros de entrada, no presupuestos de coste. El filtro de sesión de la estrategia está desactivado. Las ventanas negociables deberán comprobarse antes de una entrada futura.

## Qué publica el bróker

- **Comisión y spread.** La cuenta MetaTrader Standard se publica con USD 0 de comisión por lote y lado, y la FAQ describe un markup Standard de 0,8 pip. La tabla de spreads distingue productos y cuentas. La referencia de comisión se mantiene separada de fees por instrumento, del spread ejecutable y de la representación de Bid/Ask en cada archivo histórico. El estudio no encontró confirmación suficiente para registrar fees adicionales de ejecución en cero para los cuatro símbolos ni para trasladar el markup de EURUSD a los CFDs. [IC Markets SC, cuentas](https://www.icmarkets.sc/en/trading-accounts/overview) · [FAQ](https://www.icmarkets.sc/en/help-resources/help-centre) · [Spreads por producto](https://www.icmarkets.sc/en/trading-pricing/spreads)
- **Forex.** GBPUSD y USDJPY tienen como referencia pública la sesión de divisas de 00:01 a 23:59 hora de servidor, con cierre 23:57 el viernes. El bróker publica triple swap el miércoles por la noche. [Horario de negociación](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Tasas de swap](https://www.icmarkets.sc/en/trading-pricing/swap-rates)
- **Oro.** La tabla de XAU/USD indica 01:02 a 23:59 y cierre 23:57 el viernes, mientras que el texto resumen indica 23:57 como cierre del oro. Confirmar en la especificación del terminal antes de programar la pausa. El bróker agrupa metales con triple swap el miércoles. [Horario de negociación](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Tasas de swap](https://www.icmarkets.sc/en/trading-pricing/swap-rates)
- **Bitcoin.** La tabla indica lunes a jueves 00:05–23:59, viernes 00:05–23:55, sábado 00:45–23:59 y domingo 00:05–23:59. La publicación de swap indica triple el viernes para criptomonedas. El snapshot muestra el valor bruto 7 en swap_rollover3days de BTCUSD. No se interpretó ese valor como viernes ni como confirmación de ausencia de triple. La política por instrumento requiere confirmar modo, unidad, multiplicadores diarios y hora de cobro. [Horario de negociación](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Tasas de swap](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Propiedades de símbolo MT5](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

El sitio del bróker publica GMT+2/GMT+3 para el reloj y los gráficos de servidor. Ese dato sirve para contrastar hipótesis y planificar sesiones, pero no establece qué representan los epochs de la API Python para cada histórico. Las sesiones y condiciones exactas prevalecen según la especificación de la cuenta. [IC Markets SC, horario](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [MetaQuotes, copy_ticks_range](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py)

## Históricos y calidad

Se revisaron los cuatro CSV M15 y los cuatro archivos de ticks ya archivados, sus manifiestos y el [informe de validación original](backtesting/historical_sample_validation_2026-09-01_2026-09-09.json). La ventana solicitada de M15 fue 1–9 de septiembre de 2026 y la de ticks 8–9 de septiembre, final exclusivo. El recolector usó COPY_TICKS_INFO. Todos los manifiestos identifican ICMarketsSC-Demo y tipo DEMO, sin evidencia suficiente de la tarifa aplicada a los precios archivados. Los CSV conservan el epoch en segundos y los ticks también en milisegundos. El campo time_utc se derivó del epoch sin compensación. Las horas de esta sección son las **etiquetas del archivo**.

| Símbolo | Cobertura M15 y ticks guardados | Gaps y duplicados observados | Coherencia y spread Bid/Ask en precio |
|---|---|---|---|
| GBPUSD | M15 1 sep. 00:00 a 8 sep. 23:45. Ticks 8 sep. 00:00:00.212–23:58:59.902 | Hueco M15 de fin de semana. Máximo gap interno de ticks 59,727 s. 5 repeticiones del milisegundo, 1 fila repetida al excluir source_sequence | 1 cierre difiere en 0,00002. Spread mediana 0,00002, P95 0,00003, máx. 0,00121. Cero en 0,46 % |
| USDJPY | M15 1 sep. 00:00 a 8 sep. 23:45. Ticks 8 sep. 00:00:00.150–23:58:59.498 | Hueco M15 de fin de semana. Máximo gap interno 59,372 s. 3 repeticiones del milisegundo, 0 filas repetidas al excluir source_sequence | 3 cierres difieren, hasta 0,013. Spread mediana 0,001, P95 0,002, máx. 0,120. Cero en 21,45 % |
| XAUUSD | M15 1 sep. 01:00 a 8 sep. 23:45. Sin observaciones de ticks | 92 barras el día de muestra. Huecos de fin de semana y pausas intradía en la rejilla. Los cuatro tramos de ticks de 6 h devolvieron vacío | OHLC internamente válido. Sin reconstrucción ni spread de ticks posible |
| BTCUSD | M15 1 sep. 00:00 a 8 sep. 23:45. Ticks 8 sep. 00:00:00.543–23:58:59.748 | Tres intervalos M15 ausentes el 5 sep. entre 00:00 y 00:45 en la rejilla de 24 h. Gap máximo interno 5,273 s. 12.599 repeticiones del milisegundo, 75 filas repetidas al excluir source_sequence | 22 barras difieren, con diferencias máximas de cierre 22,63 y máximo 5,33. Spread mediana 5,00, P95 6,00, máx. 60,01. Cero en 0 % |

No se detectaron barras con OHLC internamente inválido, valores de Bid/Ask negativos o cruzados ni desorden en las muestras. Se comparó la agregación de ticks por intervalos de 900.000 ms contra la barra publicada. Ask no reprodujo las barras exactas y Last no tuvo precios positivos en los tres CSV con ticks, por lo que cambiar la fuente a Last no resuelve las discrepancias. El recuento de registros repetidos conserva las filas originales y mide duplicación de campos, no identidad de eventos del bróker. La discrepancia de horarios o de markup observada en EURUSD queda como hipótesis para comprobar por símbolo.

## Costes, riesgo y mantenimiento

[El registro por símbolo](backtesting/multi_symbol_readiness.json) conserva fichas independientes para evidencia de ejecución, slippage, swap, conversión y Bid/Ask. [El validador](backtesting/multi_symbol_readiness.py) exige fuente, fecha de observación y vencimiento para datos vivos. La ficha requiere comisión y fee explícitos de entrada y salida en USD, buffers adversos en puntos propios del símbolo y un modelo monetario de valoración por MT5. Para spread únicamente admite el modelo incorporado en Bid/Ask. No existe una ruta de sustitución con valores de otro símbolo.

El cálculo reutiliza el contrato de [riesgo conservador](conservative_risk.py). Obtiene la pérdida por el tramo desde entrada adversa hasta stop adverso con order_calc_profit, añade comisión, fees y reserva de carry, redondea el volumen hacia abajo y consulta margen al precio de referencia y al adverso. El presupuesto es el menor entre 0,25 % del equity vigente y el riesgo agregado restante. El margen se compara con el libre. La evaluación de investigación, preview_sizing, rechaza cualquier exceso, incluso dentro de la tolerancia monetaria de redondeo del contrato original. Con USD 1.000, solo como referencia anterior, los presupuestos serían USD 2,50 por operación y USD 10 de riesgo agregado. La prueba local consultará la cifra actual y el cálculo después del fill deberá usar volumen y precio confirmados, SL/TP del bróker y exposición agregada. Los fills parciales, respuestas inciertas o excesos activan la reconciliación y el bloqueo existentes.

La política de carry requiere por dirección tasa, modo, fuente, fecha, vigencia, calendario y horizonte con cobertura comprobable. Para modo en puntos, el código existente valora un lote vía order_calc_profit y convierte a la moneda de cuenta. Si la tasa está en otra moneda, requiere conversión verificable por el lado correspondiente. El débito conservador excluye créditos y se multiplica por las unidades cubiertas del calendario, con peso 3 donde el triple esté confirmado. El contrato existente también exige una reserva positiva y una cota sobre el número de rollovers posibles durante el horizonte. Una tasa observada de cero o positiva por sí sola no satisface ese contrato.

GBPUSD y USDJPY comparten la referencia pública Forex, pero tienen tasas y conversiones distintas. XAUUSD tiene una pausa diaria más larga. BTCUSD necesita calendario de mantenimiento de fin de semana y confirmación específica de modo y multiplicadores. Si el modo no puede valorarse o la reserva no cubre exposición y rollovers, el cálculo debe rechazar la entrada. La supervisión existente cuenta rollovers y puede bloquear nuevas entradas si la reserva vence o se agota. Las 12 horas siguen siendo una hipótesis de investigación y esta preparación no incorpora un cierre automático por duración.

El flujo existente aplica 1 % de riesgo agregado, máximo de tres posiciones, 1 % de pérdida diaria, máximo de una posición del bot en la prueba, e intento único persistente de cuenta. Los mocks comprobaron que un intento reservado para GBPUSD bloquea BTCUSD después de reiniciar. El namespace de cuenta se verifica antes del diagnóstico. Se preservó todo el estado persistente local.

## Diagnóstico único desde PowerShell

Con el terminal autorizado abierto en la misma sesión del escritorio, ejecutar una sola vez cuando se decida hacer el sondeo de lectura:

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1'
```

El [wrapper](backtesting/diagnostics/run_tarea54_local.ps1) usa Python 3.10, exige un solo terminal existente en la sesión y arranca un único auxiliar en el directorio del proyecto. El [diagnóstico](backtesting/diagnostics/tarea54_readonly.py) comprueba servidor, identidad autorizada, DEMO, USD y namespace. Guarda equity, margen, número de posiciones y órdenes, build, especificaciones, tasas y valores brutos disponibles. La cuenta se vuelve a verificar entre instrumentos y antes de consultar históricos. Una discordancia de identidad aborta el lote.

El auxiliar intenta observar hasta tres ticks nuevos por símbolo dentro de seis segundos, fija un mínimo de dos avances para emitir una hipótesis temporal y usa una referencia NTP independiente. Contrasta 0, +2 y +3 h por instrumento y conserva time, time_msc y cotización originales. Solicita hasta dos ventanas COPY_TICKS_ALL de como máximo nueve segundos cada una, una alrededor del epoch literal y otra alrededor del candidato calibrado cuando son distintos. Registra filas, flags, diferencias Bid/Ask, spread, punto medio y posibles filas fuera del límite literal. Una coincidencia con precios diferentes identifica una discrepancia para investigar. No confirma por sí sola un markup ni valida los archivos de septiembre.

La valoración consulta margen y pérdida BUY/SELL al lote mínimo y con distancias hipotéticas de 10 y 100 ticks desde el lado de activación del stop, ampliadas en función de las restricciones del símbolo. Las cifras del sondeo representan precio y margen del momento. Los SL/TP de una futura señal, fees, slippage y swap deberán evaluarse aparte antes de considerar riesgo total.

Se crean un JSON por instrumento, un resumen y etapas en un directorio único bajo backtesting/diagnostics/tarea54_runs. Selección de símbolo y ajustes del terminal quedan a cargo del usuario. Un error recuperable de un símbolo se registra y el lote sigue con los demás. Un bloqueo de una llamada nativa puede interrumpir el auxiliar completo y deja disponibles los informes de los símbolos ya finalizados. Los límites son 90 s, 512 MiB de memoria supervisada, 4 MiB de salida, 512 KiB por informe y 1.024 filas por ventana. Una ventana que exceda el tope se marca como exceso, con su conteo, sin presentar filas truncadas como evidencia completa. El supervisor comprueba límites periódicamente y solo detiene el auxiliar.

## Backtesting por símbolo

La función run_ready_backtests en el validador permite pasar trabajos independientes. Para cada símbolo, primero exige evidencia temporal, base BID o LAST de barras, Bid/Ask ejecutable, cobertura y procedencia del modelo económico. Vincula la validación a los dos archivos por SHA-256. Después entrega al motor actual las barras, ticks, SymbolSpec, ExecutionModels y un equity explícito, con required_symbols configurado únicamente para ese símbolo. El motor vuelve a verificar correspondencia OHLC, metadatos y modelos de P/L, margen y swap. Los resultados se exportan por símbolo en un directorio nuevo y se conserva un resumen de los bloqueos.

Cuando haya evidencia suficiente, revisar las fichas históricas y registrar fuente, fecha, validación de las huellas de los dos archivos y alcance de los modelos. Proporcionar al llamador un trabajo por símbolo en forma de tupla con especificación, modelo económico y equity inicial declarado. Cada ejecución queda como experimento independiente. Hoy los cuatro trabajos se detienen en los controles de evidencia. Las muestras actuales sirven para inspeccionar M15 e investigar la procedencia de cotizaciones, pero no para simular ejecución Standard con confianza. No se ejecutó una simulación histórica.

## Cambios y comprobaciones

| Archivo | Cambio |
|---|---|
| backtesting/multi_symbol_readiness.json | Registro de cuatro símbolos y marcadores de verificación pendientes |
| backtesting/multi_symbol_readiness.py | Validación de costes y procedencia, y despacho por símbolo al motor de investigación |
| backtesting/diagnostics/tarea54_readonly.py | Diagnóstico de lectura con control de identidad, cotizaciones y cálculos |
| backtesting/diagnostics/run_tarea54_local.ps1 | Lanzador local y límites de ejecución |
| backtesting/test_multi_symbol_readiness.py | Pruebas dirigidas con mocks, snapshots ficticios y archivos temporales |
| FOREX_BOT_MULTI_SYMBOL_READINESS.md | Informe consolidado |

**32 pruebas dirigidas aprobadas en Python 3.10**. Se ejecutaron 18 pruebas nuevas y 14 comprobaciones de regresión ya existentes sobre riesgo e identidad. Las comprobaciones locales incluyeron lectura de CSV, reconstrucción OHLC y análisis de duplicados. La batería con mocks cubre los cuatro contratos, rejillas y monedas, margen, lotes mínimos, spread y markup, slippage, comisión y fees, financiación y rollover, horizonte ausente, datos vencidos, fallos de referencia temporal y API, controles de exposición, recuperación, fills, cuenta equivocada, aislamiento de estado, reinicio e intento único entre símbolos. El parser de PowerShell aprobó la sintaxis del wrapper.

## Prioridad y condiciones restantes

1. **GBPUSD primero para validar.** Es la muestra con menos divergencias entre barra y ticks y su moneda de beneficio es USD. Esto reduce trabajo de validación frente a USDJPY. USDJPY sería el segundo candidato si se explica su mayor discrepancia y se verifica la valoración JPY → USD.
2. **XAUUSD y BTCUSD requieren evidencia específica.** Para el oro, obtener evidencia Bid/Ask en una ventana pequeña negociable y confirmar una fuente histórica antes de simular ejecución. Para BTCUSD, confirmar de qué cotización salen las barras, por qué el Bid no reproduce 22 cierres y cuál es el calendario real de financiación.
3. **Antes de permitir una orden futura**, verificar identidad y equity libre actuales, sesiones del símbolo, spread ejecutable, costes completos, calendario y reserva justificada. Usar un SL/TP de la señal real M15 para demostrar que el lote mínimo cumple riesgo y margen, incluyendo el escenario adverso y la valoración posterior al fill. Revisar posiciones, órdenes y latches de esa cuenta y obtener autorización separada para exactamente un símbolo y un intento.
4. **Exclusión de EURUSD en una activación futura.** El diagnóstico y el procedimiento de investigación aplican la lista cerrada de cuatro símbolos. El flujo de señales de producción conserva EURUSD y su gestor no consume este registro. Antes de activar una prueba deberá existir una restricción efectiva en el punto de autorización de entradas DEMO para el único símbolo aprobado. El modo actual no autoriza órdenes.

La configuración verificada conserva TRADING_MODE="signals", ALLOW_REAL_TRADING=False y ENABLE_CONSERVATIVE_RISK=False. El diagnóstico real queda preparado para ejecución local posterior.
