# Preparación multiinstrumento DEMO

Estado al 26 de noviembre de 2026, hora de Bogotá: **NO GO para entradas**. El perfil conserva `deal_clock=null` y `entries=false` para los cinco símbolos. Las referencias monetarias y cotizaciones archivadas son observaciones, no condiciones actuales garantizadas. No se ha activado el gestor ni se han enviado órdenes.

## Trabajo realizado y pruebas

- `multiinstrument_demo/dated_calendar_builder.py` convierte registros fechados explícitos de hora de servidor con GMT+2 o GMT+3 y entrega el esquema validado por `demo_sessions.py`. No infiere sesiones, festivos, transiciones ni multiplicadores. El parser exige cobertura contigua y vigencia máxima de 24 horas.
- `multiinstrument_demo/deal_history_clock.py` amplía un segundo la consulta final y filtra por la ventana UTC exacta para no perder deals con milisegundos. Mantiene la validación separada de offsets de epochs y de consultas, su vigencia y el rechazo de transiciones ambiguas.
- `multiinstrument_demo/tests/test_multi_demo.py` actualiza los datos simulados al esquema de evidencia vigente, incluye `time` coherente con `time_msc` y filtra las consultas simuladas. La prueba de BTC conserva el rechazo cuando faltan unidades monetarias verificadas para `swap_mode=5`.
- `multiinstrument_demo/tests/test_continuous_demo.py` actualiza la evidencia simulada y aísla el control horario en la prueba de despacho. `test_reloj_historial.py` añade GMT+3 y solapamiento por cambio estacional. `test_dated_calendar_builder.py` cubre conversión, pausas, festivo, triple y caducidad.
- Pasaron **53 pruebas** dirigidas de calendario, reloj, diagnóstico de historial y swap BTC. La batería de integración de los gestores, controlador temporal y riesgo conservador terminó con código cero usando mocks y archivos temporales. También se ejecutaron 92 pruebas del reloj, diagnóstico y gestores con resultado OK antes de las dos pruebas adicionales.
- No se creó una copia previa de los dos archivos de pruebas modificados en esta ejecución. Se conservan la copia aislada del proyecto, el respaldo anterior de `multi_demo.py` y los archivos originales de producción. No se modificó el perfil, el estado persistente ni los históricos.

## Reloj y conciliación

El registro del preflight documenta `manual_close_reconciled`, una apertura y una salida GBPUSD de 0,01, con neto de USD 0,48. La consulta de diagnóstico encontró para esa apertura del 24 de noviembre un desplazamiento de +2 horas tanto en el epoch del deal como en la ventana de consulta. Esa medición está acotada a la apertura observada y no acredita por sí sola la semántica ni la exhaustividad del historial del día actual. El sondeo del 25 de noviembre devolvió cero deals en las hipótesis consultadas, pero no probó cobertura completa del P/L diario. Por eso no se rellenó `deal_clock`.

El mecanismo exige fuentes separadas y actuales para epoch y consulta, referencia UTC independiente, namespace, intervalos y caducidad. Un día sin operaciones no proporciona un ancla independiente que demuestre que el historial es completo. Se necesita una fuente o procedimiento verificable de completitud y semántica aplicable al día en curso, o evidencia nueva verificable del bróker, sin generar operaciones artificiales. La lectura de ticks no demuestra el reloj de deals. La observación de velas tampoco lo acredita.

## Calendarios y financiación

El calendario GBPUSD existente se verificó el 23 de noviembre y su cobertura terminó el 25 de noviembre a las 00:00 UTC. Está caducado. La captura aportada acredita las sesiones ordinarias GBPUSD de aquel momento, no las excepciones futuras. La API Python instalada no expone `symbol_info_session_trade`; una consulta de `symbol_info` no sustituye la especificación de sesiones fechadas del terminal.

IC publica que el servidor usa GMT+2/GMT+3 y que las especificaciones del terminal prevalecen para el horario exacto. Su aviso de Acción de Gracias cubre el 26 y 27 de noviembre, advierte menor liquidez y usa hora de plataforma GMT+2. La tabla de excepciones no pudo recuperarse de forma verificable en esta ejecución, por lo que no se certifican sesiones para esos días. [Horario IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Aviso oficial de Acción de Gracias](https://www.ic.com/blog/us-thanksgiving-day-holiday-trading-schedule-2026/) · [Cambio de servidor a GMT+2](https://www.ic.com/blog/us-daylight-savings-server-time-changing-to-gmt2-2026/).

IC publica triple ordinario de Forex y metales el miércoles y de criptomonedas el viernes, sujeto a condiciones específicas y excepciones. El valor guardado de `swap_rollover3days` de BTC no demuestra por sí solo todos los multiplicadores fechados. Las tasas, unidades, horarios, cobertura de cierres y excepciones deben verificarse por símbolo y fecha. [Tasas de swap IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/swap-rates).

## Estado por instrumento

| Símbolo | Evidencia disponible | Estado y pendiente |
|---|---|---|
| EURUSD | Snapshot del 25 de noviembre, mínimo 0,01 y contrato 100.000. Caso 06494053 explica Raw histórico frente a Standard para EURUSD. | Solo análisis. Calendario, costes y financiación vigentes, reloj diario y nueva autorización pendientes. No aplicar un markup histórico supuesto a otros símbolos. |
| GBPUSD | Mínimo 0,01, contrato 100.000 GBP. Snapshot del 25 con swap BUY −3,949 y SELL −4,070 puntos. Primera prueba cerrada y conciliada. | Primer candidato para validar. Renovar calendario y excepción, tasas y reserva por dirección, costes, margen y riesgo con SL real. No heredar la autorización antigua. |
| USDJPY | Mínimo 0,01 y contrato 100.000. Beneficio en JPY. El gestor emplea valoración monetaria de MT5. | Solo análisis. Renovar conversión USD, calendario, costes, reserva y valoración del mínimo con señal vigente. |
| XAUUSD | Mínimo 0,01 y contrato 100. En los 52 escenarios archivados el riesgo de precio excedía USD 2,50 con el equity ilustrativo anterior. | Bloqueado por evidencia y riesgo de aquellos casos. Verificar sesión excepcional, carry, margen y riesgo actual antes de considerar una señal. |
| BTCUSD | Snapshot del 25 lo muestra visible y seleccionado. Contrato 1, mínimo 0,01, moneda de beneficio USD y `swap_mode=5`. | Solo análisis. El soporte monetario modo 5 está probado con mocks y exige unidad, contrato y reserva acreditados. Faltan calendario específico, multiplicadores efectivos, costes y riesgo vigente. |

El spread ejecutable se toma de Bid/Ask y no se añade de nuevo. Las provisiones de slippage son escenarios explícitos, no máximos garantizados. La comisión Standard publicada para Forex es referencia de comisión, no prueba de ausencia de otros cargos futuros. Los snapshots no establecen límites máximos de financiación ni de ejecución. Equity, margen, SL/TP, exposición y costes deben recalcularse en cada señal.

## Preflight y transición

La comprobación estática local devolvió `BLOCKED` para el reloj y `ANALYSIS_ONLY` para los cinco símbolos. En el entorno de Codex la enumeración de `terminal64` no devolvió procesos. Eso no demuestra que el terminal del escritorio del usuario esté cerrado. No se intentó inicializar otro terminal ni ejecutar el preflight conectado.

Desde la sesión local de PowerShell con el terminal DEMO existente, el preflight de lectura preparado es:

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
.\run_multi_demo.ps1 -ProfilePath .\MULTI_DEMO_PROFILE.json
```

Sin evidencia nueva se espera el bloqueo global de reloj y `solo_analisis` por símbolo. Antes de autorizar operaciones continuas se requiere acreditar el reloj y la completitud diaria, calendarios fechados con excepciones y rollovers, costes y reservas por símbolo, precios y margen vigentes, riesgo con el SL de la señal, cuenta y permisos, ausencia de gestores concurrentes y conciliación de exposición y estados. La autorización multiinstrumento debe ser expresa y separada. Ninguna de esas comprobaciones permite ampliar límites o reenviar una solicitud incierta.

La copia mantiene `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False`, `ENABLE_MULTI_DEMO=False` y `ENABLE_DEMO_TIME_LIMIT=False`. No se ejecutó `-ActivateDemo`.
