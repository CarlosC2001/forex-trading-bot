# Tarea 57 — Análisis conjunto de GBPUSD, USDJPY, XAUUSD y BTCUSD

**GBPUSD es el candidato más cercano a una futura prueba DEMO supervisada. Ningún símbolo reúne todavía las condiciones para una entrada.** GBPUSD, USDJPY y XAUUSD tienen cotizaciones emparejadas y valoraciones brutas en el sondeo. El riesgo con costes completos sigue abierto. BTCUSD tiene especificaciones guardadas y ninguna cotización utilizable en esta ejecución.

## Resultado por instrumento

Todos los importes monetarios se expresan en USD. El margen y el riesgo corresponden a 0,01 lote. Las dos pérdidas representan stops hipotéticos a 10 y 100 ticks del lado que activa el stop.

| Símbolo | Spread | Offset | Costes | Swap | Margen | Riesgo mínimo | Calidad de datos | Bloqueos | Estado |
|---|---|---|---|---|---|---|---|---|---|
| GBPUSD | Vivo 9–10 puntos. Histórico emparejado 1–2. Delta −8 | +2 h observadas | Comisión Standard publicada 0. Fees y slippage pendientes | Modo puntos. BUY −3,872 y SELL −4,136 | 13,12 BUY y SELL | Bruto 0,19 / 1,09 en ambos lados. Total pendiente | 3 pares por epoch y flags. Archivo anterior 95/96 barras exactas | Coste completo, reserva, SL de señal, vigencia de precios y cobertura | **Primera prioridad. Validación económica pendiente** |
| USDJPY | Vivo 8–9 puntos. Histórico emparejado 0–1. Delta −8 | +2 h observadas | Comisión Standard publicada 0. Fees y slippage pendientes | Modo puntos. BUY +8,460 y SELL −17,292 | 10,00 BUY y SELL | Bruto 0,11 / 0,68 en ambos lados. Total pendiente | 3 pares. Archivo anterior 93/96 barras exactas | Coste completo, reserva, conversión JPY→USD y discrepancias OHLC | **Segunda prioridad. Validación económica y de datos pendiente** |
| XAUUSD | Vivo 15 puntos. Histórico emparejado 5. Delta −10 | +2 h observadas | Comisión Standard publicada 0. Fees y slippage pendientes | Modo puntos. BUY −51,117 y SELL +34,686 | 36,80 BUY y 36,79 SELL | Bruto 0,25 / 1,15 en ambos lados. BUY de 100 ticks supera el límite en el escenario triple | 3 pares recientes. Archivo previo de septiembre sin ticks | Cobertura histórica, calendario, reserva BUY y riesgo con SL de señal | **Pendiente de datos y coste de mantenimiento** |
| BTCUSD | Campo de especificación 0, sin muestra Bid/Ask | Sin medición | La tabla pública restringe el esquema de comisión a Forex y metales. Fees y slippage pendientes | Modo 5. BUY −20 y SELL 0 brutos. Calendario sin verificar | Sin cálculo | Sin cálculo | Símbolo encontrado, fuera de Market Watch y sin ticks de avance guardados | Cotización, reloj, margen, evaluación del mínimo, financiación y coherencia OHLC | **Evidencia viva incompleta** |

## Cuenta y sesión verificadas

El [resumen](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/summary.json), el [registro de conexión](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/initialize.jsonl) y el [registro de etapas](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/stages.jsonl) confirman una sesión exitosa el 19 de noviembre de 2026, entre 16:10:26 y 16:10:47 UTC. Python 3.10.11, API 5.0.6231 y terminal build 6314. La cuenta DEMO autorizada de ICMarketsSC-Demo estaba en USD. Standard corresponde al perfil previamente confirmado por el titular. El sondeo guardó balance y equity de 1.000,00, margen usado de 0,00, margen libre de 1.000,00, apalancamiento 1:100, cero posiciones y cero órdenes pendientes. stdout.txt y stderr.txt están vacíos. El resumen registra cero envíos de órdenes.

Los permisos que reporta la cuenta corresponden al snapshot. Se verificaron las tres banderas de Forex Bot en código: TRADING_MODE="signals", ALLOW_REAL_TRADING=False y ENABLE_CONSERVATIVE_RISK=False. Se leyeron los cuatro informes y todas sus filas históricas. No hubo otra conexión MT5 ni se ejecutaron órdenes o backtests.

## Especificaciones de contrato

Los datos se toman del snapshot de cada símbolo en los [archivos de la sesión](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/). Los valores de tick son ganancia/pérdida por lote en el snapshot USD. Los campos de moneda figuran en el orden base, beneficio y margen.

| Símbolo | Seleccionado y visible | Contrato y volumen mín. / paso / máx. | Dígitos, point y tick size | Valor tick ganancia / pérdida | Base / beneficio / margen |
|---|---|---|---|---|---|
| GBPUSD | Sí | 100.000, 0,01 / 0,01 / 200 | 5, 0,00001 y 0,00001 | 1,000000 / 1,000000 | GBP / USD / GBP |
| USDJPY | Sí | 100.000, 0,01 / 0,01 / 200 | 3, 0,001 y 0,001 | 0,625790 / 0,625821 | USD / JPY / USD |
| XAUUSD | Sí | 100, 0,01 / 0,01 / 100 | 2, 0,01 y 0,01 | 1,000000 / 1,000000 | XAU / USD / XAU |
| BTCUSD | No. La especificación existe | 1, 0,01 / 0,01 / 10 | 2, 0,01 y 0,01 | 0,010000 / 0,010000 | USD / USD / USD |

Los cuatro snapshots tienen chart_mode=0 (BID según las constantes del paquete instalado), trade_mode=4 y stop/freeze=0 puntos. Eso identifica el modo nominal de las barras y del símbolo en este sondeo. Sigue abierta la base Raw o Standard del Bid de las barras archivadas y su vigencia histórica. Los ceros de distancia y de margen inicial nominal tampoco equivalen a una comprobación de órdenes o a margen requerido cero. [MetaQuotes, propiedades del símbolo](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

## Cotizaciones y reloj

La referencia independiente fue NTP de time.windows.com. El sistema se leyó unos 104 ms por delante, con ida y vuelta de 156 ms. Al restar dos horas a los epochs brutos, las muestras preceden a su observación NTP por unos 140–178 ms en GBPUSD, 86–156 ms en USDJPY y 101–128 ms en XAUUSD. Es evidencia del reloj en ese momento para esos tres símbolos. El caso 06494053 de EURUSD aporta contexto sobre el reloj y la separación Raw/Standard. No acredita el calendario histórico, reparto del markup ni financiación de los otros instrumentos.

La tabla muestra las nueve coincidencias por epoch y flags. Las horas bruta y corregida corresponden al 19 de noviembre.

| Símbolo | time en s / time_msc bruto | Hora bruta → UTC calibrado | Flags | Bid/Ask vivo → histórico | Spread vivo → histórico, puntos |
|---|---|---|---:|---|---:|
| GBPUSD | 1795111826 / 1795111826212 | 18:10:26.212 → 16:10:26.212 | 6 | 1,31188 / 1,31197 → 1,31192 / 1,31193 | 9 → 1 |
| GBPUSD | 1795111827 / 1795111827418 | 18:10:27.418 → 16:10:27.418 | 2 | 1,31187 / 1,31197 → 1,31191 / 1,31193 | 10 → 2 |
| GBPUSD | 1795111827 / 1795111827818 | 18:10:27.818 → 16:10:27.818 | 6 | 1,31189 / 1,31198 → 1,31193 / 1,31194 | 9 → 1 |
| USDJPY | 1795111831 / 1795111831832 | 18:10:31.832 → 16:10:31.832 | 2 | 159,789 / 159,798 → 159,793 / 159,794 | 9 → 1 |
| USDJPY | 1795111832 / 1795111832440 | 18:10:32.440 → 16:10:32.440 | 6 | 159,793 / 159,802 → 159,797 / 159,798 | 9 → 1 |
| USDJPY | 1795111832 / 1795111832637 | 18:10:32.637 → 16:10:32.637 | 2 | 159,794 / 159,802 → 159,798 / 159,798 | 8 → 0 |
| XAUUSD | 1795111835 / 1795111835426 | 18:10:35.426 → 16:10:35.426 | 1030 | 3.679,44 / 3.679,59 → 3.679,49 / 3.679,54 | 15 → 5 |
| XAUUSD | 1795111835 / 1795111835536 | 18:10:35.536 → 16:10:35.536 | 1030 | 3.679,41 / 3.679,56 → 3.679,46 / 3.679,51 | 15 → 5 |
| XAUUSD | 1795111835 / 1795111835602 | 18:10:35.602 → 16:10:35.602 | 1030 | 3.679,41 / 3.679,56 → 3.679,46 / 3.679,51 | 15 → 5 |

Los tres pares de GBPUSD y los tres de USDJPY muestran Bid histórico +4 y Ask histórico −4 puntos. En oro son +5 y −5 puntos. El punto medio se conserva en los nueve pares a la precisión del instrumento. El patrón es compatible con una diferencia de base de precios entre APIs. Las muestras no acreditan una tarifa constante o una regla simétrica para todo el histórico. Un punto equivale a 0,00001, 0,001 y 0,01 en GBPUSD, USDJPY y XAUUSD, respectivamente.

### Cobertura de ventanas

A se consultó alrededor del UTC calibrado y B alrededor del epoch bruto. Ambas usaron COPY_TICKS_ALL. El primer y último epoch de cada ventana se muestran como horas literales, sin corrección. El spread listado se mide sobre todas las filas devueltas.

| Símbolo | Ventana A, filas y extremos | A, coincidencias / fuera de rango | Ventana B, filas y extremos | B, coincidencias / fuera de rango | Spread histórico A / B, puntos |
|---|---|---|---|---|---|
| GBPUSD | 10 de 16:10:25.069 a 16:10:27.904 | 0 / 1 | 3 de 18:10:26.212 a 18:10:27.818 | 3 / 0 | 1–2 / 1–2 |
| USDJPY | 3 de 16:10:30.715 a 16:10:32.510 | 0 / 1 | 8 de 18:10:30.226 a 18:10:32.839 | 3 / 4 | 2 / 0–1 |
| XAUUSD | 21 de 16:10:34.034 a 16:10:35.761 | 0 / 15 | 50 de 18:10:34.058 a 18:10:35.984 | 3 / 11 | 5 / 5 |
| BTCUSD | Sin consulta | — | Sin consulta | — | — |

Las seis ventanas registraron respuesta sin error. De 95 filas, 32 cayeron antes del límite inferior literal, todas en el mismo segundo de ese límite. La máxima diferencia fue 606 ms. Es compatible con granularidad de segundos al consultar, cuya semántica exacta queda por verificar. No hay filas por encima del límite superior, desorden o duplicados de todos los campos. XAUUSD tiene dos eventos distintos con time_msc=1795111834058, ambos antes del límite inferior literal. Ninguna de las 95 filas tiene Last positivo.

La captura de segundos no acredita completitud. Siguen vigentes las discrepancias de 1, 3 y 22 velas M15 de GBPUSD, USDJPY y BTCUSD del [análisis archivado](FOREX_BOT_MULTI_SYMBOL_READINESS.md). XAUUSD ya demuestra disponibilidad en una ventana reciente. Su muestra de septiembre sigue vacía.

## BTCUSD — motivo observable del estado incompleto

El [informe BTCUSD](backtesting/diagnostics/tarea54_runs/20261119T161024Z_ab0f9797895f44528b01f9d9b4c61c28/BTCUSD.json) contiene live_status=insufficient_advancing_quotes y live_samples=[] tras aproximadamente seis segundos de sondeo. El muestreo solo guarda un tick si su time_msc supera al anterior y exige al menos dos avances. Se obtuvo symbol_info con el nombre exacto BTCUSD, select=false y visible=false. Que el símbolo no estuviera seleccionado ofrece una explicación plausible para la falta de flujo.

El informe no guarda cuántas llamadas devolvieron None, la primera cotización de referencia si llegó a existir ni last_error de cada lectura sin tick. Por eso no distingue ausencia de cotización, repetición de un tick previo o error de API. La rama de calibración ambigua no se alcanzó. Tampoco hay evidencia de mercado cerrado, y el horario publicado del jueves normalmente incluye ese instante. Sin flujo vivo, el diagnóstico saltó las ventanas históricas, el margen y la pérdida hipotética. El spread 0 y el margen inicial 0 son campos de especificación sin cotización ejecutable que los respalde. [IC Markets SC, horario por instrumento](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [MetaQuotes, propiedades de Market Watch](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

## Presupuesto de riesgo y costes

El presupuesto ilustrativo es 1.000,00 × 0,25 % = **2,50 USD**. Para una entrada futura se necesita el equity actualizado, el riesgo agregado disponible y margen libre real. Los stops de abajo son sondas. La pérdida bruta ya incorpora el spread observado porque BUY entra al Ask con stop por debajo del Bid y SELL entra al Bid con stop por encima del Ask. Sumar de nuevo el spread o el delta histórico duplicaría ese coste. Los cálculos MT5 devuelven resultados monetarios en la moneda de la cuenta. [MetaQuotes, cálculo de P/L](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) · [MetaQuotes, cálculo de margen](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py)

| Símbolo y lado | Entrada | SL hipotético 10 / 100 ticks | Pérdida bruta 10 / 100 | Margen nominal | Holgura bruta 10 / 100 antes de costes |
|---|---:|---|---|---:|---|
| GBPUSD BUY | 1,31198 | 1,31179 / 1,31089 | 0,19 / 1,09 | 13,12 | 2,31 / 1,41 |
| GBPUSD SELL | 1,31189 | 1,31208 / 1,31298 | 0,19 / 1,09 | 13,12 | 2,31 / 1,41 |
| USDJPY BUY | 159,802 | 159,784 / 159,694 | 0,11 / 0,68 | 10,00 | 2,39 / 1,82 |
| USDJPY SELL | 159,794 | 159,812 / 159,902 | 0,11 / 0,68 | 10,00 | 2,39 / 1,82 |
| XAUUSD BUY | 3.679,56 | 3.679,31 / 3.678,41 | 0,25 / 1,15 | 36,80 | 2,25 / 1,35 |
| XAUUSD SELL | 3.679,41 | 3.679,66 / 3.680,56 | 0,25 / 1,15 | 36,79 | 2,25 / 1,35 |

La tarifa pública de IC Markets SC indica comisión Standard MetaTrader de USD 0 por lote y lado. Su página de spreads indica que el esquema de comisión aplica a Forex y metales, con importe según tipo de cuenta. La lectura no contiene evidencia de fees adicionales de ejecución, slippage observado ni su cota por lado. El margen nominal cabe en el margen observado para los tres símbolos valorados. Falta recalcularlo en el escenario adverso con las condiciones vigentes. [IC Markets SC, comparación de cuentas](https://www.icmarkets.sc/en/trading-accounts/overview) · [IC Markets SC, tabla de spreads y comisiones](https://www.icmarkets.sc/en/trading-pricing/spreads)

### Sensibilidad a slippage y swap

En los tres símbolos valorados, el modo 1 representa puntos y swap_rollover3days=3 es coherente con el miércoles triple publicado para Forex y metales. Los multiplicadores por día están ausentes en los cuatro JSON. BTCUSD devuelve modo 5, que el paquete MetaTrader5 instalado identifica como INTEREST_CURRENT. Sus valores BUY −20 y SELL 0 son tasas brutas de interés anual sobre el precio vigente al calcular el swap, con la convención de 360 días documentada por MetaQuotes. El campo bruto swap_rollover3days=7 no valida el viernes triple publicado para cripto. Se debe confirmar la base de financiación y el calendario efectivo. El contrato actual bloquea los modos de interés que no puede valorar. [MetaQuotes, modos de swap](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants) · [IC Markets SC, rollover](https://www.icmarkets.sc/en/trading-pricing/swap-rates)

La tabla ilustra un stop de **100 ticks**, **5 puntos adversos en la entrada y 5 en el stop** y los débitos aproximados con el valor de pérdida por tick del snapshot. Se comparan cero, una y tres unidades de rollover. El slippage es un supuesto de sensibilidad sin evidencia de que acote la ejecución de estos símbolos. Para estimar el débito se usa max(0, −tasa en puntos) × point/tick_size × valor de pérdida por tick × 0,01 lote y se multiplica por las unidades. Los resultados excluyen fees aún no verificados.

| Símbolo y lado | Incremento aproximado por 10 puntos en conjunto | Débito de un rollover / triple | Pérdida estimada con slippage, sin rollover / uno / triple |
|---|---:|---|---|
| GBPUSD BUY | 0,100 | 0,039 / 0,116 | 1,190 / 1,229 / 1,306 |
| GBPUSD SELL | 0,100 | 0,041 / 0,124 | 1,190 / 1,231 / 1,314 |
| USDJPY BUY | 0,063 | 0,000 / 0,000 en esta sensibilidad | 0,743 / 0,743 / 0,743 |
| USDJPY SELL | 0,063 | 0,108 / 0,325 | 0,743 / 0,851 / 1,067 |
| XAUUSD BUY | 0,100 | 0,511 / 1,534 | 1,250 / 1,761 / **2,784** |
| XAUUSD SELL | 0,100 | 0,000 / 0,000 en esta sensibilidad | 1,250 / 1,250 / 1,250 |
| BTCUSD | Sin base para la estimación | Sin valoración | Sin valoración |

Los ceros en BUY de USDJPY y SELL de XAUUSD representan tasas observadas acreedoras sin crédito en el presupuesto. No prueban coste futuro cero. En XAUUSD BUY con 100 ticks y triple, solo pérdida bruta más débito ya suma aproximadamente 2,68 USD. Ese escenario exige rechazo incluso antes de slippage y fees. Para GBPUSD y USDJPY hay holgura en las sondas, pero falta demostrar que el SL de una señal real, los buffers, los cargos y la reserva caben conjuntamente en 2,50 USD. **La validación económica queda bloqueada para los cuatro.**

## Propuesta conjunta y acciones pendientes

1. **Registrar la evidencia disponible por símbolo.** Incorporar al registro de investigación los snapshots del contrato y comisión pública, los nueve pares Bid/Ask, el offset observado y las valoraciones brutas, con artefacto y hora UTC. Mantener pendientes las fichas de riesgo total y de histórico verificado. La separación entre el Bid de referencia para las barras y el Bid/Ask de ejecución se podrá aplicar cuando se acredite la base de cada fuente.
2. **Cerrar costes y cobertura en una validación posterior conjunta.** Confirmar por símbolo la base de precios de ticks y M15, reparto y vigencia de cualquier markup, fees por lado, calendario de rollover y fuente de la tasa. Contrastar ventanas pequeñas en los límites y discrepancias de OHLC. Para XAUUSD, obtener cobertura de la muestra histórica faltante. Aplicar límites de milisegundos solo en vistas derivadas y registrar las filas excluidas. Confirmar la convención temporal de cada fuente antes de aplicar offsets históricos.
3. **Resolver BTCUSD en la próxima captura conjunta autorizada.** Confirmar selección en Market Watch y registrar antigüedad del primer y último tick, lecturas None, errores API, repeticiones y avances. Esto permitirá distinguir falta de cotización, cotización antigua y símbolo fuera de sesión antes de comparar ventanas. Con ticks válidos, valorar margen y stops hipotéticos por lado. Confirmar el tratamiento del interés anual y los multiplicadores del contrato.
4. **Elegir un solo candidato con criterios técnicos.** Priorizar GBPUSD por la correspondencia M15 de la muestra anterior, la evidencia emparejada actual y la moneda de beneficio USD. USDJPY tiene menor margen y pérdida bruta en las sondas, con conversión JPY→USD y más discrepancias OHLC. Antes de proponer una entrada, usar una señal M15 real para evaluar lote mínimo, SL/TP, spread, slippage por lado, fees y reserva de swap según horizonte documentado. Verificar la cuenta y sus límites de 0,25 % por operación, 1 % agregado, tres posiciones generales, 1 % de pérdida diaria e intento único DEMO. La calidad de datos determina el orden de validación.

Se agregó únicamente este informe. Los resultados archivados y las protecciones de ejecución se conservaron.
