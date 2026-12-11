# Tarea 58 — Riesgo, costes y datos de los cuatro instrumentos

**Ninguno está listo para una entrada DEMO ni para un backtest de ejecución verificado. GBPUSD es la primera prioridad de validación, seguido por USDJPY.** La reproducción de la estrategia con velas M15 archivadas mostró que las sondas anteriores de 100 ticks se quedaban cortas para USDJPY y que gran parte de los stops de BTCUSD ya excede el presupuesto por precio. El registro anterior de XAUUSD también mostró stops demasiado amplios para 0,01 lote y un equity de 1.000 USD.

Todas las cifras monetarias están en USD. La referencia de equity y margen libre de 1.000 se observó el 19 de noviembre de 2026 en la DEMO autorizada ICMarketsSC-Demo Standard/USD. El presupuesto ilustrativo es **2,50 USD por entrada**. El equity, la exposición y el margen libre se deben volver a consultar para una valoración futura. [Informe del sondeo](FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Resumen guardado](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/summary.json)

| Símbolo | Spread vivo → histórico emparejado | Margen nominal de 0,01 | Riesgo de 0,01 con stops de la estrategia | Estado |
|---|---|---:|---|---|
| GBPUSD | 9–10 → 1–2 puntos | 13,12 BUY y SELL | Seis señales. 1,016–1,734 con 5+5 puntos y triple al valor del snapshot, antes de fees adicionales. | Primer candidato. Costes totales y exposición temporal pendientes. |
| USDJPY | 8–9 → 0–1 puntos | 10,00 BUY y SELL | Tres BUY. 1,809–1,990 con 5+5 puntos y tasa BUY observada acreedora sin contabilizar el crédito. Sin SELL en la muestra reproducida. | Segundo candidato. Faltan reserva, fees y conversión JPY→USD vigente. |
| XAUUSD | 15 → 5 puntos | 36,80 BUY y 36,79 SELL | Cero señales en el M15 de la muestra. 52 señales registradas anteriormente, 52 por encima de 2,50 solo por distancia de precio. | Bloqueado para esos stops y ese equity. También faltan ticks históricos y reserva BUY. |
| BTCUSD | Sin Bid/Ask reciente confirmado | Sin valoración | 44 de 58 señales superan 2,50 solo por distancia de precio, al valor de tick archivado. | Bloqueado por cotización, margen y financiación. Los otros 14 casos quedan sin determinar. |

## Stops que genera la estrategia M15

Se utilizaron las velas locales de los paquetes de septiembre y el cálculo existente de indicadores y señales. Cada evaluación usa 249 velas cerradas, la cantidad del flujo de 250 velas que aporta la ventana sin la barra en formación. Se conservan los SL y TP absolutos que devuelve la estrategia. Las fechas de barra emitidas por la auditoría reproducen la etiqueta del epoch archivado, cuya semántica UTC aún está pendiente por fuente. El filtro de sesión está desactivado en la configuración utilizada. El ejercicio produce señales y distancias, sin simular fills. [Auditoría reproducible](backtesting/task58_readiness.py)

| Símbolo | M15 disponibles / evaluadas | BUY / SELL | Distancia BUY, mínimo / mediana / máximo en ticks | Distancia SELL, mínimo / mediana / máximo en ticks |
|---|---:|---:|---:|---:|
| GBPUSD | 576 / 328 | 5 / 1 | 70,57 / 107,89 / 115,11 | 150,79 / 150,79 / 150,79 |
| USDJPY | 576 / 328 | 3 / 0 | 270,10 / 291,99 / 299,22 | — |
| XAUUSD | 542 / 294 | 0 / 0 | — | — |
| BTCUSD | 765 / 517 | 26 / 32 | 18.692,32 / 30.109,85 / 51.948,76 | 23.542,00 / 29.707,77 / 53.083,28 |

Como ejemplos verificables, GBPUSD generó un SELL con cierre de referencia de 1,35122 y SL de 1,3527279024, en la barra cuya etiqueta archivada es 4 de septiembre a las 16:45. USDJPY generó un BUY con cierre de referencia de 154,045 y SL de 153,745776, en la barra con etiqueta de 8 de septiembre a las 13:15.

Para la sensibilidad de GBPUSD y USDJPY se trasladó cada distancia de SL y TP al Bid del último snapshot válido. El cálculo comprueba la geometría frente al Bid/Ask y redondea los niveles a la rejilla. BUY se valora desde Ask y SELL desde Bid. Se desplazan adversamente la entrada y el SL 5 puntos cada uno y se redondean ambos desfavorablemente. Se usa el valor de pérdida por tick del snapshot. La traslación mide sensibilidad con cotizaciones de noviembre. El spread entra una sola vez a través de los dos lados de la cotización. Para BTCUSD solo se valora la distancia cierre–SL al valor archivado del tick, sin inferir cotización ni spread ejecutable.

| Símbolo y lado | Pérdida nominal en snapshot | Con 5+5 puntos, antes de costes | Con triple observado, antes de fees adicionales | Casos en ese escenario por encima de 2,50 |
|---|---:|---:|---:|---|
| GBPUSD BUY | 0,80–1,25 | 0,90–1,35 | 1,016–1,466 | 0/5 |
| GBPUSD SELL | 1,51 | 1,61 | 1,734 | 0/1 |
| USDJPY BUY | 1,746–1,928 | 1,809–1,990 | 1,809–1,990 | 0/3 |
| BTCUSD BUY | — | — | — | 16/26 solo por precio, 1,869–5,195 |
| BTCUSD SELL | — | — | — | 28/32 solo por precio, 2,354–5,308 |

En el caso de mayor pérdida valorado, queda una diferencia de 0,766 USD en GBPUSD y 0,510 USD en USDJPY antes de completar los costes y la reserva. El tope ilustrativo redondeado a pasos de 0,01 es 0,01–0,02 lote en GBPUSD y 0,01 en USDJPY, antes de fees y revaloración de margen. Son cotas calculadas con el snapshot. El margen nominal cabe en el snapshot. La suficiencia bajo el fill adverso se determina con una valoración nueva.

**Evidencia separada de `signals.csv`.** Se leyeron y deduplicaron los registros por símbolo, fecha, hora, lado, entrada, SL y TP. Es un registro de señales guardadas, con su propio reloj y sin trazabilidad suficiente para adscribir todas las señales a la versión actual. GBPUSD tiene 82 señales (32 BUY, 50 SELL) y USDJPY 53 (36 BUY, 17 SELL), ninguna supera 2,50 por distancia sola con la valoración de noviembre. En XAUUSD, las 12 BUY implican 11,80–17,86 USD y las 40 SELL 7,42–21,40 USD solo por distancia a SL. En BTCUSD hay 119 (65 BUY, 54 SELL), de las cuales 110 superan 2,50 por distancia sola con la misma valoración archivada. Se mantuvieron separadas ambas muestras. [Registro de señales](signals.csv)

Para una evaluación definitiva, la pérdida de precio de cada lote candidato se obtiene con `order_calc_profit` entre el fill adverso y el stop adverso. La valoración de MT5 convierte beneficio y pérdidas a la moneda de cuenta. Se añaden comisión y fees de ambos lados más el débito reservado. La suma debe caber en el menor presupuesto entre el 0,25 % del equity y la capacidad agregada restante. Se consulta `order_calc_margin` en condiciones nominales y adversas, se respeta el máximo del contrato y se redondea hacia abajo al paso de volumen. Si el mínimo excede cualquiera de los límites, se rechaza. Siguen aplicándose el 1 % agregado, tres posiciones generales, 1 % de pérdida diaria y el intento único DEMO. [MetaQuotes, valoración](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) · [MetaQuotes, margen](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py)

## Especificaciones, precios y costes

Los cuatro contratos reportaron volumen mínimo y paso de 0,01, `trade_mode=4`, `chart_mode=0` (Bid nominal) y cero puntos en stops/freeze. Se comprobó el nombre exacto de cada símbolo. Los campos son los del 19 de noviembre y la validación de geometría usa el Bid/Ask del momento. Faltan las condiciones efectivas del próximo candidato y la base del Bid de las barras archivadas. [Snapshots de los cuatro instrumentos](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/) · [MetaQuotes, propiedades de símbolos](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

| Símbolo | Contrato / lote máximo | Point = tick size | Valor de pérdida por tick y lote, USD | Beneficio / margen |
|---|---|---:|---:|---|
| GBPUSD | 100.000 / 200 | 0,00001 | 1,000000 | USD / GBP |
| USDJPY | 100.000 / 200 | 0,001 | 0,625821 | JPY / USD |
| XAUUSD | 100 / 100 | 0,01 | 1,000000 | USD / XAU |
| BTCUSD | 1 / 10 | 0,01 | 0,010000 | USD / USD |

- **Comisión publicada.** IC Markets SC publica USD 0 por lote y lado para Standard MetaTrader, como referencia para GBPUSD, USDJPY y XAUUSD. Su ficha de CFDs de criptomonedas indica que el producto se ofrece sin comisión e incluye BTCUSD. Faltan confirmar los fees adicionales de apertura y cierre de esta DEMO y, por separado, la financiación y los posibles cargos de conversión. Las páginas se consultaron el 19 de noviembre de 2026 y no fijan las tarifas de periodos anteriores. [IC Markets SC, cuentas](https://www.icmarkets.sc/en/trading-accounts/overview) · [Forex y metales](https://www.icmarkets.sc/en/trading-pricing/spreads) · [CFDs de criptomonedas](https://www.icmarkets.sc/en/trading-markets/cryptocurrency)
- **Fees observados.** El ledger conciliado del 14 de agosto al 30 de septiembre registra comisión y fee en cero en 38 GBPUSD, 22 USDJPY, 25 XAUUSD y 63 BTCUSD. Registra swaps distintos de cero en 6, 4, 2 y 3 posiciones, con sumas netas de −0,23, +0,04, +0,81 y −1,15 USD respectivamente. Son datos del ledger anterior, insuficientes para fijar tarifas futuras de la DEMO vinculada o reservas por dirección. [Ledger del bróker](broker_positions_analysis_2026-08-14_2026-09-30.csv)
- **Spread y markup.** Nueve pares de ticks de noviembre coinciden por epoch y flags. El histórico es 8 puntos más estrecho en GBPUSD y USDJPY y 10 en XAUUSD. Son tres pares por símbolo. El caso 06494053 documenta el historial Raw y la cotización viva Standard para EURUSD. El posible modelo de precios de los otros contratos requiere evidencia propia con base, periodo y asignación por lado. [Sondeo local](FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Caso EURUSD](FOREX_BOT_TASK55_REPORT.md)
- **Slippage.** La comparación de cotizaciones no contiene el precio solicitado y el fill correspondiente de cada orden. El supuesto de 5 puntos de entrada y otros 5 de SL es útil para sensibilidad, sin una cota de ejecución verificable. Faltan muestras de ejecución y condiciones del contrato que permitan justificar cada buffer. La pérdida realizada puede superar la estimación por gaps, deslizamiento peor y cambios de costes.
- **Vigencia.** El control existente acepta como máximo 90 días de antigüedad para las tarifas documentadas y 24 horas para la referencia de swap. En investigación se comprueba también la fecha explícita de vencimiento de la evidencia. Se invalida antes si cambian el contrato, cuenta, divisa, calendario o tarifa. La cotización, el equity, la conversión JPY/USD y el margen pertenecen a la evaluación vigente de cada señal. Los límites de antigüedad no convierten el snapshot en una tarifa garantizada.

## Reserva de mantenimiento de 12 horas

Se reutiliza el controlador de swap existente y 12 horas se evalúan como **horizonte de investigación**. En un calendario verificado se cuenta cada evento entre el fill y el vencimiento, con su multiplicador. En el modo puntos, el débito ilustrativo por evento normal para 0,01 lote es `max(0, −tasa) × point/tick_size × valor de pérdida por tick × 0,01`. Una tasa acreedora aporta cero a la capacidad de riesgo. La reserva para operar requiere una fuente vigente, un escenario de débito adverso por lado en USD y cobertura de cualquier evento normal o triple. En el controlador, 12 horas requieren declarar cobertura para un evento y hasta tres unidades ponderadas. [IC Markets SC, tasas y rollover](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Modos de cálculo MT5](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

| Símbolo | Modo y tasas BUY / SELL observadas | Débito ilustrativo normal / triple, BUY | Débito ilustrativo normal / triple, SELL | Evidencia pendiente |
|---|---|---:|---:|---|
| GBPUSD | Puntos −3,872 / −4,136 | 0,039 / 0,116 | 0,041 / 0,124 | Tasa y límite adverso vigentes, hora efectiva y excepciones. |
| USDJPY | Puntos +8,460 / −17,292 | 0 / 0 en el snapshot | 0,108 / 0,325 | Conversión y límite adverso por dirección, incluido BUY. |
| XAUUSD | Puntos −51,117 / +34,686 | 0,511 / 1,534 | 0 / 0 en el snapshot | Reserva BUY alta, que ya lleva la sonda anterior de 100 ticks a 2,68 USD sin slippage. Pausa diaria del metal y calendario efectivo. |
| BTCUSD | Interés anual sobre precio vigente, −20 / 0 brutos | Pendiente | Pendiente | Precio de referencia, convención de 360 días del modo MT5, multiplicadores efectivos y coste en USD. El valor bruto de día triple, 7, no confirma el viernes en esa cuenta. |

El bróker publica triple miércoles para Forex y metales y viernes para criptos. Faltan multiplicadores efectivos por día y excepciones de la cuenta. BTCUSD tiene pausas diarias y horario de fin de semana propio. Forex y metales tienen pausas y cierre semanal. Para fechar la reserva se necesita validar el calendario en hora del servidor, el cambio estacional y el timestamp del fill. Los modos de interés siguen fuera de la valoración conservadora actual. [IC Markets SC, rollover](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [IC Markets SC, sesiones](https://www.icmarkets.sc/en/trading-pricing/trading-hours)

La estrategia puede mantener una posición más de 12 horas. Sin una política de mantenimiento autorizada, 12 horas no bastan para certificar la cobertura de una entrada. El supervisor conserva vencimiento y estado, registra cruces y bloquea nueva exposición si se agota o vence la cobertura, se pierde la evidencia o la recuperación es incompleta. Ante mercado cerrado o desconexión, se mantienen el bloqueo y la alerta, y se vuelve a conciliar con el bróker al recuperar conexión. Las protecciones existentes siguen bajo supervisión cuando hay datos. Al cerrar la sesión del mercado, el siguiente precio negociable puede saltar los niveles. El diseño mantiene las reglas originales de gestión, sin añadir una salida por tiempo.

## Datos, reloj y procedimiento de backtesting

Los +2 h observados en vivo en GBPUSD, USDJPY y XAUUSD corresponden al sondeo de noviembre. Falta confirmar la convención del epoch de cada fuente de septiembre, incluyendo las barras M15. Los límites archivados de la tabla corresponden a etiquetas literales. El modelo admite UTC literal cuando está acreditado, o intervalos provisionales de investigación que deben verificarse antes de producir una vista de ejecución. [Inventario histórico](FOREX_BOT_MULTI_SYMBOL_READINESS.md)

| Símbolo | M15 archivadas y ticks del 8 de septiembre, etiqueta de archivo | Integridad observada | Pendiente |
|---|---:|---|---|
| GBPUSD | 576 / 98.667 | 95/96 OHLC exactos, un cierre difiere 0,00002. Una fila repetida sin la secuencia de origen. Mediana del spread en archivo 2 puntos. | Acreditar reloj y precios, resolver discrepancia y validar sincronización. |
| USDJPY | 576 / 122.535 | 93/96 exactos. Tres cierres difieren, hasta 0,013. Tres repeticiones de milisegundo, ninguna repetición completa sin secuencia. Mediana 1 punto. | Igual, con modelo de conversión JPY→USD. |
| XAUUSD | 542 / 0 | Los cuatro tramos originales están vacíos de ticks. Hay ticks de noviembre en ventanas cortas. | Obtener la cobertura de septiembre y distinguir los huecos de la pausa ordinaria del metal. |
| BTCUSD | 765 / 1.257.824 | 74/96 exactos. Cierre hasta 22,63 y máximo hasta 5,33 de diferencia. 75 repeticiones completas sin la secuencia de origen, y Last sin valor positivo. Mediana 500 puntos. | Confirmar la fuente del OHLC, reconciliar las 22 barras, acreditar reloj y base de precios. |

En las ventanas cortas de noviembre, 32 de 95 filas preceden al límite literal de milisegundos, todas en el mismo segundo del límite inferior. La evidencia de EURUSD también registra conteos distintos de una consulta a otra compatibles con la sincronización y la caché comunicadas por el bróker. Por eso la completitud requiere límites aplicados en una vista derivada, reconciliación OHLC y de sesiones, análisis de huecos y duplicados y una constancia de sincronización separada del resultado de la llamada. Las barras archivadas sirven para reproducir señales y los ticks para comparar estructuras de precio. Ninguno de los cuatro conjuntos reúne actualmente las condiciones para reproducir ejecuciones Standard. [Informe de discrepancias](FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Caso de soporte EURUSD](FOREX_BOT_TASK55_REPORT.md)

**Procedimiento único para el lote futuro.**

1. Registrar por instrumento y periodo, en una copia de `backtesting/verified_replay_evidence.json`, fuente de barras y ticks, cuenta de precios, reloj de ambas fuentes, fechas efectivas, calendario, constancia de sincronización, análisis de huecos y huellas SHA-256 de los archivos originales. Completar solo los intervalos verificables.
2. Mantener los epochs en la vista derivada. Para interpretar hora de servidor de un instrumento distinto de EURUSD, usar `verified_wall_epoch` con tramos acreditados y separados para barras y ticks, acotados al símbolo y servidor. Los tramos se expresan como `raw_from` incluido y `raw_until_exclusive` excluido sobre las etiquetas brutas. Se exige excluir la hora ambigua o saltada al cambiar offset. Los epochs sin cobertura, solapamientos y orden UTC contradictorio se rechazan. El motor agrupa el límite diario a medianoche del UTC normalizado, según las reglas existentes del backtester.
3. Acreditar la referencia del gráfico que produce indicadores y la base del Bid/Ask de ejecución. Si el Bid/Ask es Standard nativo, usarlo directamente. Si es Raw, se requiere una asignación histórica verificada del ajuste en ambos lados. El modelo conserva los precios Raw de referencia y calcula el spread una sola vez a través del par ejecutable. Acreditar también el modelo monetario, comisión, fees, swap, reserva, margen y buffers.
4. Crear un `ReplayJob` por instrumento con su `SymbolSpec`, modelos monetarios y fechas UTC. Pasar el diccionario a `run_verified_batch(jobs, carpeta_nueva, evidence_path=...)`. La función valida cada trabajo y guarda el resumen por símbolo. El motor rechaza integridad incompatible y conserva el tratamiento de brechas sin cotizaciones cuando una posición queda indeterminada. El fichero de evidencias actual mantiene pendientes los cuatro trabajos. [Lote verificado](backtesting/verified_replay.py) · [Evidencia actual](backtesting/verified_replay_evidence.json)

## BTCUSD y única comprobación local pendiente

La evidencia disponible confirma que el nombre BTCUSD existe y que figuraba con `select=false` y `visible=false`. Tras unos seis segundos se registró `insufficient_advancing_quotes` sin muestras aceptadas. El sondeo no guardó el primer tick, lecturas `None` ni los códigos de esas lecturas. El horario ordinario publicado incluía esa hora del jueves. La causa exacta del flujo ausente sigue sin demostrarse. No se llegó a calibrar su reloj ni a verificar cobertura reciente o margen. [Informe BTCUSD](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/BTCUSD.json) · [Horario ordinario](https://www.icmarkets.sc/en/trading-pricing/trading-hours)

El diagnóstico preparado se ejecutaría **una sola vez** desde PowerShell local con el terminal autorizado ya abierto. Confirma cuenta, servidor, equity y margen libre. Reutiliza las especificaciones archivadas que tienen hasta 24 horas en GBPUSD, USDJPY y XAUUSD, y actualiza las vencidas. Obtiene quotes para comprobar frescura y el último M15 cerrado, leyendo hasta 250 barras por instrumento para calcular los indicadores de una señal actual. Si hay señal, contrasta su SL en MT5 a 0,01 lote y valora margen nominal y adverso. Si no hay señal se deja constancia. Ambos resultados mantienen pendiente el coste total.

Para BTCUSD distingue símbolo fuera de Market Watch, lecturas sin tick o con error, repeticiones, retroceso o antigüedad por hipótesis de offset, y cobertura histórica reciente insuficiente. Presenta el horario ordinario como contexto para un posible cierre y deja explícito si la sesión efectiva no está confirmada. Con una cotización reciente obtiene el margen nominal y consulta hasta dos ventanas pequeñas alrededor del epoch bruto y del UTC calibrado. Guarda los ticks originales y reporta coincidencias por epoch y flags, y diferencias de Bid/Ask. Si el símbolo sigue sin seleccionar, registra ese estado y continúa con los otros resultados. La selección del terminal no se altera. Las comparaciones históricas ya disponibles para GBPUSD, USDJPY y XAUUSD se reutilizan.

Se aplican 90 segundos, 512 MiB, 4 MiB de salida total, 512 KiB por informe y 1.024 filas por ventana. Los resultados quedan en una nueva carpeta bajo `backtesting/diagnostics/tarea58_runs`, con `summary.json`, informes por símbolo y etapas. El efecto de una ausencia de datos en un símbolo se mantiene separado. Si se interrumpe la cuenta o la sesión autorizada, se detiene el auxiliar. El cargo futuro, la vigencia histórica del modelo y la política de financiación requieren una confirmación separada del bróker o documentación equivalente. [Diagnóstico focalizado](backtesting/diagnostics/tarea58_missing_readonly.py) · [Supervisor Windows](backtesting/diagnostics/run_tarea54_local.ps1)

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1' -Task58MissingOnly
```

La validación externa puede agruparse en una solicitud para los cuatro instrumentos. Pedir fees por lado y vigencia, modo y tasas de financiación por dirección con multiplicadores y excepciones, offset y fechas efectivas de barras y ticks, y base histórica de Bid/Ask con su intervalo y ajuste por lado si corresponde. Añadir la cobertura ausente de XAUUSD y las horas exactas de las barras discrepantes de GBPUSD, USDJPY y BTCUSD según el inventario. Una medición de slippage requeriría pares de cotización de referencia y fill, con marca temporal y lado, a partir de registros de ejecución ya disponibles y con trazabilidad. Las ventanas de ticks del diagnóstico no producen esa medición.

## Cambios, pruebas y condiciones de activación

| Archivo | Cambio |
|---|---|
| [backtesting/task58_readiness.py](backtesting/task58_readiness.py) | Auditoría offline de stops M15, distancias, sensibilidad y registro previo de señales. |
| [backtesting/historical_time_normalization.py](backtesting/historical_time_normalization.py) | Interpretación de epoch por tramos acreditados para fuentes distintas del caso EURUSD, conservando los epochs y el control de ambigüedad. |
| [backtesting/verified_replay.py](backtesting/verified_replay.py) | Pasa evidencias de reloj independientes para ticks y velas al procedimiento de lote. |
| [backtesting/diagnostics/tarea58_missing_readonly.py](backtesting/diagnostics/tarea58_missing_readonly.py) | Consultas de lectura focalizadas y valoración de señales actuales por instrumento. |
| [backtesting/diagnostics/tarea54_readonly.py](backtesting/diagnostics/tarea54_readonly.py) y [run_tarea54_local.ps1](backtesting/diagnostics/run_tarea54_local.ps1) | Modo opcional Tarea 58 sobre la sesión única y el supervisor existentes. |
| [backtesting/test_task58_readiness.py](backtesting/test_task58_readiness.py) | Pruebas dirigidas de muestras, reloj y diagnóstico con mocks. |

**Validación.** 26 pruebas dirigidas aprobadas con Python 3.10, incluidas 11 nuevas y 15 de regresión seleccionadas. Cubren stops reales y huellas de fuentes, valoración por símbolo y conversión, lotes mínimos, margen, spread y markup, slippage, costes desconocidos, rollover normal/triple, reloj estacional y frontera diaria, riesgo agregado y diario, bloqueo de swap, cuenta equivocada, intento único persistente y modo signals. El parser de PowerShell encontró cero errores en el wrapper. La ejecución con el terminal Windows sigue pendiente.

**Antes de una primera DEMO supervisada.** Para GBPUSD se necesita validar la identidad y el estado persistente de la cuenta, obtener costes completos y vigentes por lado, justificar el buffer y financiar un horizonte coherente con la gestión de posiciones. Con una señal M15 real se evalúan Bid/Ask, SL/TP, volumen, margen y los límites de riesgo actualizados. Una autorización separada debe acotar el candidato y permitir un único intento. Los controles existentes deben conciliar el fill y sus protecciones sin duplicar entradas, y mantener la supervisión hasta el cierre confirmado. USDJPY requiere además una conversión monetaria vigente. En XAUUSD y BTCUSD se deben atender primero los bloqueos del cuadro.

Los valores verificados en configuración son `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. El trabajo fue local y de investigación, sin ejecutar `main.py`, consultar MT5, ejecutar backtests de mercado ni modificar estados persistentes o históricos originales.
