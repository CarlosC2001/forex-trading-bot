# Tarea 55 — Confirmación de IC Markets SC y diagnóstico multisinstrumento

**19 de noviembre de 2026. Ningún instrumento está listo para un backtest de ejecución Standard.** El sondeo de la Tarea 54 se detuvo antes de consultar la cuenta o los símbolos. La respuesta de IC Markets SC aclara el origen de los ticks EURUSD y su reloj de servidor. Quedan por demostrar el desglose del markup por lado y periodo, la cotización que construye las velas de la estrategia en Standard, y la completitud y los costes del historial.

## 1. Resultado de la Tarea 54

El [resumen del sondeo](backtesting/diagnostics/tarea54_runs/20261119T035002Z_c8a4dab13c4b4376b82bff2d7811d734/summary.json) contiene **initialize_failed, −10005**. El [registro de inicio](backtesting/diagnostics/tarea54_runs/20261119T035002Z_c8a4dab13c4b4376b82bff2d7811d734/initialize.jsonl) sitúa el comienzo de initialize() el 19 de noviembre a las 03:50:07.003714 UTC. Los archivos stdout.txt y stderr.txt están vacíos. No se generaron stages.jsonl ni archivos JSON por símbolo. El código falla antes de validar identidad y servidor, leer equity o margen, tomar la referencia UTC y llamar a las APIs de símbolos. El −10005 significa timeout interno de IPC en la API Python. Los archivos no identifican su causa concreta. [MetaQuotes, códigos de last_error()](https://www.mql5.com/en/docs/python_metatrader5/mt5lasterror_py)

Así queda la separación entre ese sondeo y la evidencia archivada. Las cotizaciones, tasas y propiedades de contrato de la tabla proceden del [snapshot anterior de ICMarketsSC-Demo](backtesting/current_symbol_specs_demo_2026-11-15.json) y del [análisis local de la muestra](FOREX_BOT_MULTI_SYMBOL_READINESS.md). La base de precios de esas muestras sigue abierta.

| Instrumento | Resultado del sondeo | Contrato y spread observados anteriormente | Histórico y controles pendientes |
|---|---|---|---|
| GBPUSD | Sin lectura de identidad, contrato, ticks vivos, coincidencias, offset, swap, margen o riesgo del mínimo | Mínimo/paso 0,01/0,01, contrato 100.000, point y tick size 0,00001. Beneficio USD y margen GBP. Spread de snapshot 10 puntos, mediana histórica 0,00002. Swap bruto BUY −3,916 / SELL −4,092, modo 1 | 576 M15 y 98.667 ticks. 95/96 velas coinciden con Bid y un cierre difiere 0,00002. Offset, tarifas, margen y valoración vigentes pendientes |
| USDJPY | Sin lectura de identidad, contrato, ticks vivos, coincidencias, offset, swap, margen o riesgo del mínimo | 0,01/0,01, contrato 100.000, point y tick size 0,001. Beneficio JPY y margen USD. Spread de snapshot 9 puntos, mediana histórica 0,001. Swap BUY +8,379 / SELL −17,204, modo 1 | 576 M15 y 122.535 ticks. 93/96 velas coinciden, cierres con diferencias de hasta 0,013. Falta verificar la conversión histórica JPY→USD, además de precios, tiempo y costes |
| XAUUSD | Sin lectura de identidad, contrato, ticks vivos, coincidencias, offset, swap, margen o riesgo del mínimo | 0,01/0,01, contrato 100, point y tick size 0,01. Beneficio USD y margen XAU. Spread de snapshot 18 puntos. Swap BUY −52,657 / SELL +35,946, modo 1 | 542 M15, archivo de ticks vacío. Sin spread histórico ejecutable. Las cuatro respuestas vacías no demuestran por qué faltan ticks |
| BTCUSD | Sin lectura de identidad, contrato, ticks vivos, coincidencias, offset, swap, margen o riesgo del mínimo | 0,01/0,01, contrato 1, point y tick size 0,01. Beneficio y margen USD. Spread de snapshot 500 puntos, mediana histórica 5,00 en precio. Swap BUY −20 / SELL 0, modo 5 | 765 M15 y 1.257.824 ticks. 74/96 velas coinciden con Bid. Cierres con diferencias de hasta 22,63 y un máximo con diferencia de 5,33. Base OHLC, offset y calendario de financiación pendientes |

Las tasas de swap son registros brutos del snapshot. Ninguna se convierte en cargo confirmado del periodo ni en valor vigente de la cuenta. No hay comprobación nueva de la moneda, equity, margen libre, posiciones, órdenes ni lote mínimo bajo costes completos.

## 2. Qué confirmó IC Markets SC para EURUSD

El [registro de evidencia](backtesting/verified_replay_evidence.json) incorpora el resumen de la respuesta del caso **06494053**, fechado el **19 de noviembre de 2026** y suministrado por el titular. El mensaje original no estaba disponible en los archivos revisados.

- copy_ticks_range() devuelve ticks históricos **Raw** y symbol_info_tick() refleja cotizaciones **Standard** de la cuenta. El markup publicado de **0,8 pip** equivale a 8 puntos con point 0,00001 en EURUSD. Esto explica por qué las tres coincidencias de la Tarea 50 tuvieron un spread histórico 8 puntos menor. La FAQ también describe ese markup Standard. [IC Markets SC, FAQ](https://www.icmarkets.sc/en/help-resources/help-centre)
- Los timestamps del caso corresponden a la hora del servidor con GMT+2/GMT+3. Esto explica el desfase de +2 h observado en noviembre y que los tres epochs aparecieran en la ventana centrada en los valores brutos. La documentación pública de MetaQuotes describe timestamps UTC. En estos datos, la aplicación de offsets sigue el caso y su alcance concreto. [IC Markets SC, hora de servidor y sesiones](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [MetaQuotes, copy_ticks_range](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py)
- Caché y sincronización progresiva pueden cambiar la cantidad de filas entre consultas idénticas. Es compatible con las 6 y 13 filas observadas. La primera consulta solo conservó el conteo, así que no hay manera de verificar si sus seis filas forman un subconjunto de las trece posteriores.

Quedan sin confirmar el reparto Bid/Ask a lo largo del histórico, la vigencia exacta del markup en cada periodo, la base de las barras M15 que usa la estrategia en la cuenta Standard, la causa del tick que cayó 9 ms antes de la ventana literal y la semántica de precios y tiempo de los otros símbolos. Los tres pares con ±4 puntos documentan lo ocurrido en ese instante. No se extrapolaron.

## 3. Correcciones experimentales

### Eje UTC y riesgo diario

replay_utc_axis comprueba los epochs originales en segundos y milisegundos y conserva la etiqueta original. Para el reloj documentado del caso, aplica el calendario de **EURUSD, ICMarketsSC-Demo, 2026**. Interpreta el epoch como etiqueta de pared del servidor y resta 3 h en los días inequívocos del 9 de marzo al 31 de octubre y 2 h antes del 8 de marzo y después del 1 de noviembre. Rechaza ambos días de transición enteros por falta de hora intradía verificada, años fuera de alcance, discrepancias entre epochs y etiquetas, desorden y marcas de una derivación previa. El lote admite un epoch UTC directo solo cuando la convención ha sido verificada y registrada para ese conjunto. [IC Markets, cambio a GMT+3](https://www.icmarkets.com.au/blog/us-daylight-savings-server-time-changing-to-gmt3-2026/) · [IC Markets, cambio a GMT+2](https://www.icmarkets.com.au/blog/us-daylight-savings-server-time-changing-to-gmt2-2026/)

El lote separa el calentamiento de M15 de las cotizaciones ejecutables mediante límites UTC con fin exclusivo. El motor usa la fecha UTC del instante corregido para imputar comisiones y fees de entrada, cierres y cálculo del límite diario. Por ejemplo, el 1 de octubre a las 02:59:59.900 de servidor aún pertenece al 30 de septiembre en UTC y las 03:00:00 marcan el cambio de día. En el modo estricto, si el control rechaza una entrada por pérdida diaria, conserva el bloqueo simulado hasta el siguiente día UTC. Esto no cambia el rollover del bróker, que pertenece al modelo separado de swap.

### Vista de ejecución Standard

standard_price_view acepta precios Standard nativos con procedencia verificada o genera una vista desde Raw cuando una evidencia específica del símbolo y periodo acredita el decremento del Bid y el incremento del Ask. Ambos importes deben sumar el markup acreditado y respetar la rejilla del símbolo. Un total conocido sin desglose, una vigencia que no cubra la ventana o un cargo adicional de spread distinto de cero hacen que el lote rechace el trabajo. Si se verifican regímenes distintos, se deben documentar y evaluar por sus intervalos. Para continuidad de posiciones, se requiere una serie coherente que cubra el cambio de régimen.

La vista conserva las cotizaciones Raw como columnas de referencia. El motor puede usar Raw Bid para comprobar la coherencia OHLC si la base de esas velas fue verificada para la estrategia Standard. Las cotizaciones ejecutables se usan para entradas, salidas, filtros, riesgo y gestión. La pérdida monetaria se calcula desde el precio ejecutado hasta el stop adverso en USD, con slippage, comisión, fees y reserva de carry certificada. La reserva se usa para dimensionar y no es un segundo cargo en el P/L. El swap realizado procede del modelo de swap. El modo estricto compara margen en la cotización y en el escenario adverso, rechaza el lote mínimo si excede el presupuesto y conserva los límites originales de riesgo. Los parámetros de señal y protección se conservan.

## 4. Completitud de los históricos

| Conjunto | Qué demuestra la evidencia local | Límite de esa evidencia |
|---|---|---|
| EURUSD, septiembre a noviembre disponible | El [manifiesto de la vista anterior](backtesting/experimental_utc_view_eurusd_2026-08-25_2026-11-14/normalization_manifest.json) registró 3.795.240 ticks y 5.664 barras, 480 de calentamiento. Las 5.184 barras comparadas cuadraron con Bid y se registraron 54 repeticiones de timestamp. Hay 10 gaps de más de 15 min compatibles con cierre de sesión y uno intradía sin explicar | El gap intradía es del 27 de octubre de **21:31:47.817 a 21:54:53.049 UTC**, 1.385,232 s. En el archivo bruto aparece el día 28 a las 00:31–00:54. OHLC exacto y hashes no demuestran que estén todos los ticks intrabar. Un gap con posición abierta sigue dejando el escenario indeterminado |
| GBPUSD y USDJPY, 8 de septiembre | Ningún gap interno mayor de 15 min. Máximos de 59,727 s y 59,372 s. El análisis de la Tarea 54 detectó 5 y 3 repeticiones de milisegundo y 1 y 0 filas idénticas respectivamente, excluyendo la secuencia de origen | El día archivado carece de un contraste independiente de sincronización, y los cierres M15 discrepantes impiden validarlo como base completa de ejecución |
| XAUUSD, 8 de septiembre | Se guardaron velas y cuatro resultados vacíos de ticks | Sin cobertura para ejecución. No se puede atribuir el vacío a caché, cierre de mercado o falta de archivo con la evidencia guardada |
| BTCUSD, 8 de septiembre | Gap máximo de 5,273 s, 12.599 repeticiones de milisegundo y 75 filas con campos idénticos excluyendo secuencia. Todos los Last archivados están en cero | No se verificó que los fragmentos estén completos y sincronizados ni qué fuente reconstruye los cierres. Repetir un milisegundo no implica duplicar un evento |

Los manifiestos y registros de descarga prueban qué se guardó. La completitud exige evidencia adicional por intervalo y tipo de consulta. Conviene contrastar ventanas pequeñas sobre gaps, bordes de fragmentos y velas discrepantes con un historial ya sincronizado o con una fuente independiente. Conservar conteos, orden, filas repetidas, Bid/Ask/flags, rango cubierto, horarios de sesión y hashes. Los registros repetidos no se eliminan automáticamente.

## 5. Elegibilidad y reejecución

| Símbolo | Trabajo útil ahora | Condición para ejecución Standard |
|---|---|---|
| EURUSD | Validar el eje UTC y la coherencia M15 con los datos Raw | Confirmar base M15 Standard, reparto y vigencia del markup, cobertura y costes. Mantiene su exclusión de pruebas de entrada |
| GBPUSD | Priorizar comparación de precios y tiempo para los cuatro símbolos de la Tarea 54 | Obtener sondeo local válido y explicar el cierre discrepante, con costes y cobertura por intervalo |
| USDJPY | Revisar velas discrepantes y preparar valoración histórica en USD | Verificar base temporal y de precios, conversión JPY→USD, cobertura y costes |
| XAUUSD | Revisar barras y obtener evidencia de una ventana pequeña negociable | Conseguir ticks Bid/Ask con cobertura comprobable |
| BTCUSD | Investigar fuente M15, orden de eventos y financiación | Explicar discrepancias OHLC y verificar precios ejecutables, cobertura, reloj y carry |

**Repetir cuando se verifiquen los datos.** Los resultados monetarios de EURUSD de julio–agosto, septiembre, septiembre–octubre y noviembre, incluidas sus variantes de salidas y lotes, necesitan una nueva ejecución para medir Standard. Lo mismo aplica a los escenarios de un día con posiciones simuladas. Deben revisarse las fronteras de muestra, cortes mensuales, pérdida diaria, swap, spread, señales admitidas, tamaños y salidas. El cambio de reloj puede mover ticks al día o mes anterior. Los resultados antiguos se mantienen como experimentos Raw con las convenciones de su manifiesto.

**Conservar como referencia.** Los archivos de origen, controles estructurales y pruebas de regresión siguen disponibles. El replay técnico de señales del 8 de septiembre no simuló operaciones. Se conserva como control de indicadores, señales y OHLC sobre su propia muestra. Las etiquetas de sesión, fecha y los resultados dentro de ventanas UTC estrictas deben regenerarse si se necesitan para comparaciones temporales. No hay resultados monetarios fiables nuevos para los otros cuatro instrumentos.

## 6. Procedimiento conjunto

1. En la próxima sesión de lectura autorizada, comprobar la respuesta de la instancia de MT5 en el mismo escritorio y repetir el diagnóstico completo de cuatro símbolos en un directorio nuevo. El registro del intento fallido permite centrar la revisión en IPC antes de interpretar datos del bróker. Cuando el diagnóstico funcione, guardar identidad validada sin exponer el login, margen, equity, cotizaciones y la evidencia por símbolo.
2. En paralelo, solicitar confirmación técnica del reparto y vigencia del markup y de la base de las barras de EURUSD, y aclarar para cada instrumento la semántica de ticks, barras, reloj y costes. Resolver las ventanas faltantes de oro y comprobar las discrepancias de BTCUSD en ventanas acotadas.
3. En el registro de evidencia, preparar entradas con símbolo, servidor, perfil, fuente, fecha de observación y rango UTC efectivo. Vincular cada revisión a los hashes de barras y ticks, al método de sincronización y revisión de gaps, y al modelo histórico de P/L bruto, margen, swap y reserva en USD. Incluir comisión, fees y slippage explícitos.
4. Construir un ReplayJob por conjunto con rutas originales, SymbolSpec, ExecutionModels, identificador del modelo, equity inicial de investigación y límites UTC. Entregar el mapa de trabajos a run_verified_batch con un directorio de salida nuevo. El lote devuelve un estado por símbolo, despacha solo los trabajos con evidencia suficiente y guarda los parámetros junto al resultado. Cada trabajo simula su propio capital. No se combinaron los resultados como una cartera conjunta.

Las fichas actuales permanecen bloqueadas. Para EURUSD, el caso se registra por separado de la acreditación de una serie concreta. El motor de producción sigue fuera de este flujo.

## 7. Archivos y comprobaciones

| Archivo | Cambio |
|---|---|
| backtesting/historical_time_normalization.py | Eje UTC estricto para replay que reutiliza las fechas históricas y conserva epochs |
| backtesting/engine.py | Referencia Raw Bid independiente del precio ejecutable, día de riesgo UTC y opción de replay estricto |
| backtesting/risk_sizing.py | Reserva de carry, margen en escenarios de precio y comparación estricta para replay |
| backtesting/verified_replay.py | Vista Standard y lote offline con validación de procedencia y costes |
| backtesting/verified_replay_evidence.json | Confirmación del caso EURUSD y estado de evidencia de cada instrumento |
| backtesting/test_verified_replay.py | Pruebas dirigidas con muestras locales, series sintéticas y mocks de despacho |
| FOREX_BOT_TASK55_REPORT.md | Informe consolidado |

**53 pruebas dirigidas aprobadas en Python 3.10.** La primera batería pasó 40 pruebas de vista Standard, sizing, OHLC y gaps, cuenta equivocada y modo signals. Incluyó la lectura de 32 filas locales de barras y 32 de ticks para contrastar el eje UTC, y una operación sintética que imputó costes de entrada y de cierre a días UTC diferentes. Las otras 13 pruebas cubrieron offsets estacionales, continuidad y conservación de las fuentes.

Se verificaron las tres banderas de configuración. TRADING_MODE="signals", ALLOW_REAL_TRADING=False y ENABLE_CONSERVATIVE_RISK=False. El trabajo se ejecutó con datos locales, sin abrir una sesión MT5 ni realizar un backtest histórico de rentabilidad.
