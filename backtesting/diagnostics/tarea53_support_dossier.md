# Tarea 53 — Expediente técnico: discrepancia Bid/Ask y timestamps de EURUSD

**Estado:** preparado para consulta; no se enviaron mensajes ni se hicieron nuevas consultas a MT5.  
**Fecha de preparación:** 2026-11-18.  
**Alcance:** comparación local de reportes y JSONL existentes de la Tarea 50; revisión puntual del diagnóstico, recolector y normalización.  
**Seguridad:** no se incluye login, contraseña, número de cuenta ni credenciales. No se modificaron el bot, los datos históricos originales ni la configuración.

## 1. Resumen ejecutivo

En tres muestras de EURUSD, la captura viva y la histórica comparten exactamente **time_msc** y **flags**, pero no Bid/Ask. En las tres, el Bid histórico es 4 puntos mayor y el Ask histórico 4 puntos menor que el vivo. Los midpoints coinciden y el spread histórico es 8 puntos menor (0,8 pip para EURUSD de cinco dígitos).

IC Markets SC publica que Standard no cobra comisión y aplica un markup de 0,8 pip sobre el precio interbancario Raw. La coincidencia numérica hace **plausible y comprobable** la hipótesis de que las cotizaciones históricas no incorporen el markup Standard mientras la cotización viva sí lo incorpora. La evidencia actual no demuestra esa explicación ni que una API devuelva Raw y la otra Standard.

La discrepancia no se origina en una transformación local identificada: el diagnóstico conserva Bid/Ask históricos tal como los devuelve MT5; el recolector convierte timestamps y valida precios, sin ajustar las cotizaciones. El mecanismo queda pendiente de confirmación de IC Markets y MetaQuotes.

## 2. Entorno e identidad, con datos sensibles omitidos

- Plataforma: MetaTrader 5, conectada al servidor **ICMarketsSC-Demo**.
- Tipo/moneda: cuenta Standard en USD, según la información de la cuenta proporcionada por el titular.
- La evidencia diagnóstica registra únicamente coincidencia de identidad autorizada, servidor esperado y tipo DEMO; no es necesario divulgar el login.
- Python: **3.10.11**.
- Paquete/API Python de MetaTrader 5: **5.0.6231**.
- **Build de la aplicación terminal MT5:** no quedó registrado en estos reportes. No se infiere a partir de la versión del paquete Python.
- Símbolo y unidad observada: EURUSD; point utilizado al comparar = **0,00001**. En EURUSD, 1 pip = 0,0001 = 10 puntos.

Los reportes identifican la fuente UTC independiente como NTP:time.windows.com. Las tres lecturas vivas quedaron aproximadamente dos horas por delante al interpretar directamente sus epochs como UTC. La tabla preserva tanto esa hora bruta interpretada literalmente como la hora calibrada usada en la comparación. La calibración no altera los precios.

## 3. Comparación de las tres muestras

“Delta de precio” es histórico menos vivo. “Delta spread” es spread histórico menos spread vivo.

| Hora calibrada / referencia NTP UTC | time / time_msc brutos | flags | Vivo Bid / Ask | Histórico Bid / Ask | Spread vivo → histórico | Midpoint vivo = histórico |
|---|---|---:|---:|---:|---:|---:|
| Tick observado 17:17:39.511510; tick calibrado 17:17:38.715 | 1795029458 / 1795029458715 (19:17:38.715 si se interpreta el epoch como UTC) | 4 / 4 | 1,09717 / 1,09725 | 1,09721 / 1,09721 | 8 → 0 puntos; delta −8 | 1,09721 |
| Tick observado 17:17:42.073510; tick calibrado 17:17:41.926 | 1795029461 / 1795029461926 (19:17:41.926 literal UTC) | 4 / 4 | 1,09717 / 1,09726 | 1,09721 / 1,09722 | 9 → 1 punto; delta −8 | 1,097215 |
| Tick observado 17:17:46.261510; tick calibrado 17:17:46.147 | 1795029466 / 1795029466147 (19:17:46.147 literal UTC) | 6 / 6 | 1,09719 / 1,09728 | 1,09723 / 1,09724 | 9 → 1 punto; delta −8 | 1,097235 |

En cada muestra: delta Bid = +4 puntos; delta Ask = −4 puntos. Se comparó primero por time_msc exacto y se confirmó que los flags coinciden. La segunda ejecución guardó las filas históricas originales en JSONL; no hay coincidencia exacta de precios ni después de cuantizar al tick_size.

### Ventanas históricas y conteos

Las solicitudes usaron datetimes conscientes de UTC, símbolo EURUSD y COPY_TICKS_ALL:

| Consulta | Desde UTC | Hasta UTC | Filas devueltas |
|---|---|---|---:|
| A: ventana alrededor de UTC calibrado | 2026-11-18 17:17:38.147 | 2026-11-18 17:17:54.147 | 20 en ambas ejecuciones |
| B: ventana alrededor del epoch bruto | 2026-11-18 19:17:38.147 | 2026-11-18 19:17:54.147 | 6 en la primera ejecución; 13 en la repetición local |

Ambas ejecuciones reportaron consultas completadas sin error MT5. En la repetición, las tres muestras exactas por time_msc y flags aparecieron en B. La primera ejecución no guardó las filas históricas de sus ventanas; por ello no se puede reconstruir cuáles eran las seis filas originales ni qué siete filas adicionales aparecieron en la repetición.

En A, la repetición devolvió 20 registros. El primer time_msc fue 1795022258138, equivalente a 17:17:38.138 al interpretarlo literalmente como UTC: 9 ms antes del inicio solicitado, 17:17:38.147. Diecinueve filas quedaron dentro del intervalo literal. El motivo del registro fuera del límite no está demostrado.

## 4. Tipos de ticks y tratamiento local

- El diagnóstico Tarea 50 solicitó COPY_TICKS_ALL.
- El recolector de históricos usa COPY_TICKS_INFO.
- MetaQuotes describe COPY_TICKS_INFO como ticks con cambios de Bid y/o Ask y COPY_TICKS_ALL como todos los ticks. La selección puede alterar el conjunto y número de filas. No explica por sí sola que dos solicitudes COPY_TICKS_ALL con igual rango devolvieran 6 y 13 filas, ni que las filas con igual time_msc y flags tuvieran otro Bid/Ask.
- La inspección de tarea50_tick_compare.py, collect_mt5_history.py, market_data.py y mt5_data.py no encontró un desplazamiento de Bid/Ask. El timestamp calibrado se deriva del valor original, que se conserva.
- La documentación Python de MetaQuotes indica fechas/timestamps UTC para la API; la evidencia local observó un desfase vivo de aproximadamente +2 horas frente a una referencia UTC independiente. La evidencia de las tres coincidencias no basta para confirmar la semántica absoluta de todos los epochs históricos ni de periodos pasados.

La diferencia de 6 a 13 filas puede ser compatible con sincronización o disponibilidad progresiva del historial local/remoto, pero eso es solo una hipótesis. MetaQuotes documenta sincronización de datos de ticks en la familia nativa CopyTicks; no se ha establecido que ese mecanismo concreto causara estos conteos.

## 5. Relevancia del markup Standard

La FAQ oficial de IC Markets SC explica que la cuenta Standard no cobra comisión y aplica un markup de 0,8 pip sobre el precio interbancario Raw. Su resumen de cuentas también muestra Standard con comisión de USD 0 por lote y spread “desde” 0,8 pip. El wording comercial no especifica que el markup se reparta simétricamente como +4 puntos al Bid y −4 puntos al Ask, ni que las consultas históricas de MT5 excluyan ese markup.

Por tanto:

1. La diferencia de spread observada (8 puntos = 0,8 pip) **coincide en magnitud** con el markup Standard publicado.
2. El desplazamiento simétrico conserva el midpoint y es compatible con una explicación de spread más estrecho en el historial.
3. No demuestra que la fuente histórica sea Raw, que el tick vivo sea Standard por ese motivo, ni que esta relación aplique a otros ticks, fechas o símbolos.

## 6. Impacto potencial para Forex Bot

El backtester ejecuta BUY al Ask y cierra BUY al Bid; ejecuta SELL al Bid y cierra SELL al Ask. El spread está implícito en los precios Bid/Ask y no se añade nuevamente como un cargo separado. Por ello, cotizaciones históricas con spread comprimido podrían:

- Subestimar el coste de entrada/salida y favorecer el P/L simulado.
- Cambiar filtros de spread, sizing basado en distancia/precio, y activaciones de SL/TP.
- Cambiar cuándo se activan Break Even y Trailing, su precio de ejecución y los cierres.
- Cambiar qué señales pasan controles de ejecución, aunque no cambie la señal calculada.

**No debe sumarse automáticamente 8 puntos a todos los ticks u operaciones.** Solo se dispone de tres pares coincidentes. Hasta aclarar la base de precios, los replays siguen siendo reproducibles sobre los CSV archivados, pero sus métricas monetarias y de ejecución no deben presentarse como estimaciones fiables del coste Standard en vivo. No se repitió ningún backtest.

## 7. Mensaje listo para IC Markets SC

**Subject:** EURUSD Standard demo — matching MT5 tick timestamps but different historical Bid/Ask

Hello IC Markets Support,

I am investigating read-only EURUSD quote data from an ICMarketsSC-Demo MT5 Standard account denominated in USD. I am not requesting a trade review and have omitted the account login and all credentials.

On 18 November 2026, a local Python MT5 capture recorded three live EURUSD ticks using symbol_info_tick(). The terminal/API package was MetaTrader5 Python 5.0.6231 under Python 3.10.11. The raw live time_msc values and flags matched historical rows returned by copy_ticks_range() exactly. For all three matches, however:

- Historical Bid was 4 EURUSD points above the live Bid.
- Historical Ask was 4 points below the live Ask.
- Historical spread was 8 points (0.8 pip) narrower.
- The live and historical midpoints were equal.
- The flags matched (4, 4, and 6).

The observed live ticks were:

| UTC calibrated from independent reference | time_msc | flags | Live Bid/Ask | Historical Bid/Ask |
|---|---:|---:|---:|---:|
| 17:17:38.715 | 1795029458715 | 4 | 1.09717 / 1.09725 | 1.09721 / 1.09721 |
| 17:17:41.926 | 1795029461926 | 4 | 1.09717 / 1.09726 | 1.09721 / 1.09722 |
| 17:17:46.147 | 1795029466147 | 6 | 1.09719 / 1.09728 | 1.09723 / 1.09724 |

The direct MT5 tick epochs, interpreted literally as UTC, were about two hours ahead of the independent UTC reference. The historical rows retained the same raw time_msc. A repeated historical query for the same short range returned 13 ticks, while the earlier query returned 6; both calls reported no MT5 error.

IC Markets’ SC FAQ describes Standard as commission-free with a 0.8-pip markup above raw interbank prices. Could you please clarify:

1. Does historical EURUSD tick data returned through MT5 include the Standard-account markup, or can it contain raw/interbank quotes?
2. Can live symbol_info_tick() and historical copy_ticks_range() return different pricing bases for the same time_msc?
3. Is an 8-point spread difference, represented as Bid +4 points and Ask −4 points around an unchanged midpoint, an expected Standard markup treatment? If so, is the allocation symmetric by design?
4. What time basis should be used for live time/time_msc and historical time/time_msc on ICMarketsSC-Demo? Is a current +2-hour offset expected, and what seasonal/server schedule applies?
5. Can MT5 historical tick data be updated or backfilled after an earlier query? What could explain 6 versus 13 records for identical bounds and COPY_TICKS_ALL?
6. Where can I obtain authoritative historical EURUSD spread and trading-session specifications for this server/account type?

Please distinguish documented behavior from an account/server-specific observation. A written technical clarification or a pointer to the applicable MT5 feed specification would help us avoid applying an unsupported correction to archived data.

Thank you.

## 8. Mensaje listo para MetaQuotes

**Subject:** MT5 Python API — same live/historical time_msc and flags, different Bid/Ask

Hello MetaQuotes Technical Support,

I am investigating a read-only EURUSD comparison through the MetaTrader5 Python API (package 5.0.6231; Python 3.10.11). On an ICMarketsSC-Demo Standard account, three live ticks captured using symbol_info_tick() and three rows returned by copy_ticks_range() had exactly matching time_msc and flags, but different Bid/Ask:

- Historical Bid = live Bid + 4 points.
- Historical Ask = live Ask − 4 points.
- Historical spread = live spread − 8 points.
- Midpoint was identical for each pair.

The diagnostic used timezone-aware UTC datetime bounds and COPY_TICKS_ALL. For the selected tick, the history query around the calibrated UTC window returned 20 rows with no exact time match; the window around the raw epoch interpreted as UTC returned 6 rows in the first call and 13 on a repeat with the same bounds. The matching rows were saved with the original fields; both calls reported no API error. A separate returned row in the calibrated window was 9 ms before the requested lower bound.

Could you clarify:

1. Are time and time_msc from symbol_info_tick() and copy_ticks_range() guaranteed to identify the same event and use the same epoch basis?
2. If time_msc and flags match, can Bid/Ask legitimately differ because of quote reconstruction, feed normalization, account pricing, history correction, or terminal synchronization?
3. Does COPY_TICKS_INFO versus COPY_TICKS_ALL change only which records are selected, or can it change values returned for a matching event?
4. Can tick history be progressively synchronized or revised such that an identical copy_ticks_range() request returns different counts after a later call?
5. What are the exact inclusivity and millisecond-precision semantics for the Python copy_ticks_range() bounds? How should a row 9 ms before the requested start be interpreted?
6. The official Python documentation describes tick timestamps as UTC. Is that guarantee identical for live ticks and historical ticks, independent of broker server timezone?

I can provide redacted report excerpts and raw tick rows if useful. I have not attached credentials or account identifiers.

Thank you.

## 9. Evidencia adjuntable, con redacción

Adjuntar solo extractos mínimos, revisados y anonimizados:

1. Tabla de tres pares anterior y fragmento del informe que muestra la fuente UTC independiente, sin campos de identidad.
2. Tres filas correspondientes del archivo replay_window_B_raw_ticks.jsonl, junto con su time_msc, flags, Bid/Ask y ventana solicitada.
3. Extracto de los dos informes que muestra conteos 6 y 13, query_ok=true y ausencia de errores.
4. Extracto mínimo de código que muestre COPY_TICKS_ALL, los límites UTC y que la serialización conserva los campos originales.
5. Referencias oficiales enlazadas debajo, no capturas de sesiones con login visible.

No adjuntar stdout.txt, capturas del escritorio, archivos de configuración ni reportes completos sin revisarlos primero. Los archivos originales pueden conservarse localmente; si se crea un extracto redactado, etiquetarlo como tal y calcular su propio hash. Los hashes que siguen son de los archivos originales locales, no de una versión redactada.

## 10. Referencias oficiales

- IC Markets SC, [Help Centre / FAQ](https://www.icmarkets.sc/en/help-resources/help-centre): tipo Standard, comisión y markup publicado.
- IC Markets SC, [Account Overview](https://www.icmarkets.sc/en/trading-accounts/overview): tabla de cuentas Standard y Raw.
- MetaQuotes, [Python copy_ticks_range](https://www.mql5.com/en/docs/python_metatrader5/mt5copyticksrange_py): uso de datetimes UTC, campos devueltos y tipos de consulta.
- MetaQuotes, [CopyTicksRange nativo](https://www.mql5.com/en/docs/series/copyticksrange): intervalo temporal y precisión de parámetros en milisegundos.
- MetaQuotes, [CopyTicks nativo](https://www.mql5.com/en/docs/series/copyticks): definiciones de COPY_TICKS_INFO y COPY_TICKS_ALL y contexto de sincronización del historial.

## 11. Condiciones para considerar confirmado el diagnóstico

El diagnóstico de “histórico sin markup Standard frente a cotización viva Standard” solo se considerará confirmado si IC Markets o una especificación oficial aplicable al servidor confirma explícitamente la base de precios de ambas funciones y el tratamiento del markup, o si se obtiene una fuente independiente y verificable que lo demuestre.

Antes de derivar datos corregidos o repetir backtests se requiere:

1. Confirmación de si la API histórica entrega precios Standard, Raw/interbancarios u otra representación.
2. Confirmación del comportamiento temporal de time/time_msc para ticks vivos e históricos y de la relación con UTC en el servidor y periodo observados.
3. Explicación de la sincronización/variación de conteos y de los límites de rango, o una reproducción estable después de que el historial esté sincronizado.
4. Una prueba de lectura futura, autorizada, que guarde los registros originales completos de varias coincidencias y compare el mismo evento, sin modificar los CSV fuente.
5. Validación de cualquier transformación candidata contra evidencia del bróker. No se asumirá un ajuste universal de 8 puntos.

Si soporte no puede confirmar la base, se mantendrán los históricos originales y la hipótesis provisional; las métricas de ejecución y P/L de los backtests seguirán condicionadas a los precios archivados.

## 12. Trazabilidad local

SHA-256 de archivos fuente inspeccionados:

| Archivo local | SHA-256 |
|---|---|
| backtesting/diagnostics/tarea50_runs/20261118T171737Z_fcb951d6/report.json | 368aef254138428b4b09e4dc0ae22fafa12ab8726adf12544367886de974a45f |
| backtesting/diagnostics/tarea50_runs/20261118T171737Z_fcb951d6/stages.jsonl | c6eb5643fcdc7a2779d0ad77c882375cc94f2e71347c2155ad3a2927784c94d1 |
| backtesting/diagnostics/tarea50_runs/20261118T173147Z_8cbad6c7/report.json | 0aacf2afb7e085c25698005bc53161a9fcdc794f49f8352766b31f789f6ea158 |
| backtesting/diagnostics/tarea50_runs/20261118T173147Z_8cbad6c7/replay_window_A_raw_ticks.jsonl | 1531bf68591da44ae5182fa017ded7ea46768a80ea11291535165dde8ed5279c |
| backtesting/diagnostics/tarea50_runs/20261118T173147Z_8cbad6c7/replay_window_B_raw_ticks.jsonl | 6868346b953cf241b5ffeed82d8e8af8026e5127f09c230d749a85a5eee376cc |
| backtesting/diagnostics/tarea50_tick_compare.py | 07be4425ce39ba1bfbba5b63322187628ce8d80af3d6a1da6aae0e93a9a3aca6 |
| backtesting/collect_mt5_history.py | 9d8e9697cf34772de0a9da954e3395071c955703e8efca4b050ed5cba777fde1 |
| backtesting/market_data.py | 10b1ad31e8b8351d8b0838afd8ffc1e0f1c3394aec940fcf395a4ecd44fb67c9 |
| mt5_data.py | 13a6829d96ad3df1695ac4b753df4b4f208548faa6fb1b6aa8b787190fca1069 |
