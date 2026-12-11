# Tarea 62 — Consolidación de Shadow y preparación económica de GBPUSD/USDJPY

**GBPUSD sigue siendo el primer candidato, con la ejecución bloqueada.** El seguimiento completó seis evaluaciones sin candidatos válidos. De los cuatro cierres programados durante la hora, tres se pudieron evaluar. La referencia NTP agotó el tiempo de espera en el cuarto. La confirmación de costes y de la cobertura de swap puede avanzar sin repetir el seguimiento ni esperar una señal.

## Seis evaluaciones Shadow

Se leyeron los cinco archivos de la ejecución. La sesión duró aproximadamente 60 minutos, del **19 de noviembre de 2026 a las 17:24:23 UTC** a las **18:24:23 UTC**. El resumen confirmó balance y equity de USD 1.000, margen utilizado de USD 0, margen libre de USD 1.000, cero órdenes, cero mensajes a Telegram y estado de entrada de producción `not_accessed`. El valor de margen cero no certifica ausencia de posiciones, pendientes o latches. La ejecución registró `duration_elapsed` y desconexión normal de la API. `stdout.txt` y `stderr.txt` estaban vacíos. [Resumen](backtesting/diagnostics/tarea60_runs/watch_20261119T172421Z_42b12db4e1bf4bb3bb887cb4c4a12c7d/summary.json) · [Etapas](backtesting/diagnostics/tarea60_runs/watch_20261119T172421Z_42b12db4e1bf4bb3bb887cb4c4a12c7d/initialize.jsonl)

En las seis observaciones se aprobaron configuración del símbolo, disponibilidad de vela, columnas requeridas, datos numéricos y finitos, precios/ATR positivos, rango válido de RSI, umbral de ADX y ambos límites del RSI. ADX mínimo 25 para GBPUSD y 27 para USDJPY. Los límites de RSI fueron 25–70 en ambos. El filtro de sesión estaba desactivado. [Registro completo](backtesting/diagnostics/tarea60_runs/watch_20261119T172421Z_42b12db4e1bf4bb3bb887cb4c4a12c7d/shadow_events.jsonl) · [Reglas](strategy.py)

| Vela UTC | Símbolo | Filtros adicionales aprobados | Rechazo exacto guardado | Observación UTC / edad del tick | Bid / Ask, spread |
|---|---|---|---|---|---|
| 17:15–17:30 | GBPUSD | — | `precio a -1.64 ATR de EMA20 (máximo 1.25)` | 17:30:04,409 / 54 ms | 1,31096 / 1,31105, 9 puntos |
| 17:15–17:30 | USDJPY | Distancia EMA20/ATR | `diferencia de puntuación insuficiente (0 < 4; BUY=4, SELL=4)` | 17:30:06,441 / 75 ms | 159,764 / 159,773, 9 puntos |
| 17:30–17:45 | GBPUSD | — | `precio a -1.60 ATR de EMA20 (máximo 1.25)` | 17:45:06,295 / 117 ms | 1,31099 / 1,31108, 9 puntos |
| 17:30–17:45 | USDJPY | Distancia EMA20/ATR | `diferencia de puntuación insuficiente (1 < 4; BUY=3, SELL=4)` | 17:45:07,311 / 128 ms | 159,774 / 159,783, 9 puntos |
| 17:45–18:00 | GBPUSD | — | `precio a -2.15 ATR de EMA20 (máximo 1.25)` | 18:00:04,441 / 180 ms | 1,31026 / 1,31035, 9 puntos |
| 17:45–18:00 | USDJPY | Distancia EMA20/ATR y puntuación, BUY 6 / SELL 1 | `BUY descartado: MACD no confirma dirección alcista` | 18:00:10,050 / 168 ms | 159,828 / 159,837, 9 puntos |

Los indicadores de la tabla proceden de los trazos originales. Los valores se muestran redondeados. En GBPUSD, el filtro de distancia se detuvo antes de calcular puntuación. En USDJPY, los dos primeros rechazos ocurrieron antes de confirmar dirección por MACD. En el último, el MACD subió respecto de la vela anterior, pero seguía por debajo de su línea de señal. La decisión BUY llegó al veto direccional y el control posterior de impulso no se evaluó.

| Cierre UTC | Símbolo | Apertura / cierre | ADX / RSI | EMA20 / EMA50 | ATR | MACD / señal / anterior |
|---|---|---|---|---|---:|---|
| 17:30 | GBPUSD | 1,31044 / 1,31111 | 33,2653 / 35,7638 | 1,3127747407 / 1,3138779197 | 0,0010133855 | −0,0011666334 / −0,0008803019 / −0,0011705800 |
| 17:30 | USDJPY | 159,674 / 159,779 | 31,9935 / 46,7673 | 159,8301416361 / 159,7754330475 | 0,0977367632 | −0,0145118802 / +0,0068138195 / −0,0121007569 |
| 17:45 | GBPUSD | 1,31112 / 1,31103 | 34,5163 / 35,3791 | 1,3126085749 / 1,3137662319 | 0,0009838579 | −0,0011566282 / −0,0009355671 / −0,0011666334 |
| 17:45 | USDJPY | 159,779 / 159,779 | 31,6638 / 46,7673 | 159,8252710041 / 159,7755727864 | 0,0966127087 | −0,0162355594 / +0,0022039437 / −0,0145118802 |
| 18:00 | GBPUSD | 1,31103 / 1,31031 | 35,8490 / 32,0391 | 1,3123896630 / 1,3136307037 | 0,0009685824 | −0,0011930442 / −0,0009870626 / −0,0011566282 |
| 18:00 | USDJPY | 159,779 / 159,840 | 31,3577 / 51,0505 | 159,8266737656 / 159,7780945305 | 0,0953546582 | −0,0125349024 / −0,0007438249 / −0,0162355589 |

Cada evaluación llegó a la estrategia después de validar la ventana M15 de 250 barras, su última vela cerrada y la calibración de los ticks. La hipótesis de +2 h se observó en los seis casos y las cotizaciones registradas tenían entre 54 y 180 ms de antigüedad estimada. El spread de observación fue de 9 puntos, frente a los 30 del límite configurado para ambos. La comprobación de spread y margen de una entrada real quedó sin ejecutar porque no hubo candidatos. No hubo avisos de datos o reloj en esas seis evaluaciones. En las seis se registraron, por separado, bloqueos económicos para BUY y SELL. [Validación de datos](backtesting/diagnostics/tarea58_missing_readonly.py) · [Evaluador Shadow](backtesting/diagnostics/tarea60_shadow_readonly.py)

**Por qué se observaron tres cierres.** Los cierres previstos antes del fin de la sesión fueron 17:30, 17:45, 18:00 y 18:15 UTC. En el de las **18:15 UTC** el registro contiene `window_clock_unavailable` con `reason=TimeoutError` al renovar NTP. El flujo omitió ambos símbolos y no los contó como `no_signal`. El siguiente cierre, 18:30 UTC, quedaba fuera del plazo. Esto explica el conteo sin necesidad de atribuirlo a un defecto del temporizador. El archivo no identifica la causa de red del timeout. [Eventos](backtesting/diagnostics/tarea60_runs/watch_20261119T172421Z_42b12db4e1bf4bb3bb887cb4c4a12c7d/shadow_events.jsonl) · [Tratamiento de la referencia](backtesting/diagnostics/tarea61_shadow_watch.py)

Se volvieron a ejecutar las reglas con los indicadores guardados y coincidieron exactamente los seis trazos, incluyendo todos los filtros aprobados y rechazados. Los informes conservan esos insumos, pero no las 250 barras completas para recalcular los indicadores. No hubo candidatos, SL/TP de entrada ni cálculo monetario de una futura orden en este seguimiento. Los cinco archivos originales se conservaron.

## Evidencia económica y bloqueos

Los USD 1.000 observados implican **USD 2,50** como referencia de riesgo al 0,25 %. Los márgenes de abajo proceden de un sondeo anterior y el spread de esta hora corresponde a la cotización observada. Los nueve candidatos archivados se usaron en la Tarea 60 para sensibilidad al trasladar sus distancias de SL al snapshot de noviembre. Se conserva la diferencia entre especificación observada, tarifa pública, supuesto y condición verificada para una orden. [Especificaciones y margen](FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Nueve casos y SL originales](FOREX_BOT_TASK60_REPORT.md)

| Evidencia | GBPUSD | USDJPY |
|---|---|---|
| Contrato, point y tick size | 100.000, 0,00001 y 0,00001 | 100.000, 0,001 y 0,001 |
| Lote mínimo / paso | 0,01 / 0,01 | 0,01 / 0,01 |
| Moneda de beneficio / margen | USD / GBP | JPY / USD |
| Valor por tick de pérdida, USD por lote del snapshot | 1,000000 | 0,625821 con conversión del snapshot |
| Margen nominal previo de 0,01 | USD 13,12 | USD 10,00 |
| Seis o tres casos archivados | Seis, cinco BUY y un SELL. Pérdida adversa 5+5 puntos más débito triple observado, **USD 1,016–1,734**, antes de fees. | Tres BUY. Pérdida adversa 5+5 puntos **USD 1,809–1,990**, antes de fees y sin contabilizar el crédito observado. |
| Holgura mínima ilustrativa antes de los costes pendientes | USD 0,766 | USD 0,510 |
| Swap en puntos BUY / SELL observado anteriormente | −3,872 / −4,136. Débito normal aproximado a 0,01 de USD 0,039 / 0,041. Triple de USD 0,116 / 0,124. | +8,460 / −17,292. Débito SELL normal aproximado a 0,01 de USD 0,108 y triple de USD 0,325. El crédito observado BUY no aumenta el presupuesto. |

- **Confirmado por fuente pública.** La comisión Standard MetaTrader es USD 0 por lote y lado. IC Markets publica el rollover triple de Forex el miércoles y el horario general de negociación en hora del servidor GMT+2/GMT+3. Falta la confirmación efectiva de los cargos por lado y de la financiación en la DEMO concreta. [Cuenta Standard](https://www.icmarkets.sc/en/trading-accounts/overview) · [Comisiones](https://www.icmarkets.sc/en/trading-pricing/spreads) · [Rollover](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Horarios](https://www.icmarkets.sc/en/trading-pricing/trading-hours)
- **Observado.** El ledger anterior trae fees en cero en 38 posiciones GBPUSD y 22 USDJPY. Eso documenta la muestra, sin fijar la próxima tarifa. Los Bid/Ask guardados permiten medir spread sin sumar otro cargo de spread. Las diferencias históricas entre feeds no acreditan un markup aplicable fuera del caso EURUSD ni miden el deslizamiento. [Ledger](broker_positions_analysis_2026-08-14_2026-09-30.csv) · [Evidencia de precios](FOREX_BOT_TASK58_READINESS.md)
- **Pendiente de evidencia.** Fees de apertura y cierre por símbolo, montos y moneda, buffers de deslizamiento para entrada y SL con condiciones de ejecución y pares trazables de cotización/fill, y una reserva monetaria de débito adverso por lado. Se necesitan corte UTC de rollover, DST, festivos/excepciones y expiración de la fuente. USDJPY requiere además valoración JPY→USD aplicable al P/L y al carry, con los cargos de conversión si existen. Los 5+5 puntos y las tasas de swap del snapshot son sensibilidades. El valor de pérdida y el margen se deben recalcular para la señal real. [Registro de evidencia](backtesting/multi_symbol_readiness.json) · [Modelo conservador](conservative_risk.py)

Se puede cerrar la ficha de GBPUSD con documentación del bróker y la evidencia de ejecución disponible, sin horas adicionales de Shadow. La ficha debe contener fuente, fecha, vigencia, símbolo, cuenta y moneda. Los registros de investigación de GBPUSD y USDJPY aún carecen de evidencia verificada para esas categorías. Los mapas conservadores de producción tienen datos solo para EURUSD. Ninguno de los nueve casos permite concluir que el mínimo sea viable con costes completos. [Configuración](config.py) · [Evaluación previa](FOREX_BOT_TASK60_REPORT.md)

## Políticas de mantenimiento

| Aspecto | A. Intradía antes del rollover | B. Horizonte experimental de 12 horas con reserva |
|---|---|---|
| Cambios y cierre | Hace falta una ventana de entrada que deje tiempo antes del corte y una contingencia. Si el SL/TP no cierra, una salida manual por reloj requiere autorización adicional. Automatizar el cierre añadiría una regla de salida. | Definir un horizonte medido desde el fill, cobertura de carry y alertas. Si las 12 h debieran ser un máximo estricto, hace falta una actuación manual autorizada al vencimiento o aprobar e implementar una regla nueva. La reserva por sí sola no fija la duración. |
| Coste y riesgo | Si la posición cierra antes del rollover se evita ese débito. Debe reservarse la contingencia si no se consigue salir. El controlador existente exige una reserva explícita y no admite suplirla con cero. | Incluir a priori el débito adverso en el presupuesto y redimensionar el lote. Para 12 h el controlador exige al menos un evento y tres unidades ponderadas de cobertura. Cambios de tasa, gaps o una permanencia más larga pueden exceder lo previsto. |
| Supervisión | Presencia antes del corte y margen para conseguir ejecución y reconciliar. Una desconexión o cierre de mercado puede obligar a mantener exposición después del corte. | Supervisión hasta cierre confirmado y alertas antes de consumir cobertura. Ante desconexión o mercado cerrado se bloquean entradas y se reconcilian posición, protecciones y carry al recuperar servicio. Si se agota la reserva, el supervisor no liquida por tiempo. |
| Persistencia | Guardar y recuperar la fecha/hora UTC de corte, zona y fuente, contingencia y responsable. Verificar tras reiniciar que el cierre manual haya sido confirmado, sin duplicar acciones. | Guardar y recuperar hora real de fill, vencimiento, reserva, calendario, unidades consumidas y latch de bloqueo. Validar recuperación en reinicio y reconciliación cuando se pierde una lectura. |
| Efecto sobre las salidas originales | Un cierre manual obligatorio antes del rollover puede truncar un trade que seguiría gestionado por SL/TP, Break Even o Trailing. | La reserva y la alerta preservan las salidas originales. Una intervención obligatoria al vencer 12 h sí las cambiaría. |

**B presenta menos riesgo operativo para una única prueba si se acredita y aprueba la cobertura**, porque una posición puede llegar a rollover sin depender de ejecutar un cierre manual justo antes del corte. Mantiene riesgo de cambios de tasa, gaps y vencimiento de la reserva. Si no se puede financiar la cobertura o acordar la actuación al vencer, permanece el bloqueo. La alternativa A puede ahorrar swap cuando se consigue salir antes del corte, con mayor dependencia del reloj y de la ejecución puntual. Ninguna política, cierre manual o automatización se autorizó en esta tarea. [Contrato de reserva](conservative_risk.py) · [Supervisión y persistencia](order_manager.py)

## Checklist de validación para una sola operación GBPUSD

### Satisfecho con la evidencia disponible

- [x] Identidad ICMarketsSC-Demo Standard/USD y namespace independiente documentados. El último sondeo autorizado validó la cuenta en ese momento.
- [x] Shadow probado en la sesión guardada con cierres M15 nuevos, seis trazos reproducibles y cero órdenes o mensajes operables. El cierre con NTP indisponible quedó fuera de las evaluaciones.
- [x] Seis SL originales de GBPUSD revisados dentro de los nueve casos archivados. La sensibilidad del mínimo se puede usar para estimar el espacio disponible para los costes pendientes.
- [x] Modo `signals`, trading real deshabilitado y protección conservadora sin activar. Riesgo de 0,25 % por operación, 1 % agregado, tres posiciones y 1 % de pérdida diaria siguen configurados. Existe un control adicional de una posición y un intento para la prueba. El seguimiento no leyó ni consumió el latch. [Configuración](config.py) · [Control DEMO](order_manager.py)

### Datos que se pueden cerrar sin señal

- [ ] Obtener una fuente aplicable a GBPUSD en la DEMO Standard/USD para comisión y fees por lado, posibles cargos de conversión, fecha y vigencia. Registrar explícitamente los ceros solo cuando estén confirmados.
- [ ] Justificar buffers adversos separados de entrada y SL, y especificar manejo de fills fuera del supuesto. Mantener el spread dentro de Bid/Ask una sola vez.
- [ ] Acreditar swap BUY/SELL vigente, débito adverso en USD, calendario UTC con el triple y excepciones, y reserva por lado según la política acordada.
- [ ] Aplicar la ficha económica a los stops archivados y revisar el mínimo. La suficiencia de una señal concreta se comprobará con datos vigentes. USDJPY conserva su ficha separada y su requisito adicional de conversión.

### Pruebas de software pendientes con la ficha y política definitivas

- [ ] Probar la prevalidación de GBPUSD con la ficha final para ambos lados, incluyendo costes ausentes o vencidos, mínimo fuera de presupuesto, margen insuficiente y ventana de cobertura vencida. Comprobar que una valoración fallida conserva el bloqueo sin recurrir al dimensionamiento anterior.
- [ ] Demostrar con mocks que la prueba solo admite nuevas entradas de GBPUSD y bloquea símbolos ajenos, cuenta incorrecta, intento previo y protección conservadora desactivada. Que Shadow observe dos símbolos no configura un permiso de ejecución. El flujo de producción recorre la lista de instrumentos y aplica la puerta de órdenes aparte. [Flujo de estrategia](main.py) · [Gestor de órdenes](order_manager.py)
- [ ] Probar el escenario de expiración y reinicio de la política que se apruebe. Verificar persistencia de fill y SL/TP, alertas, continuidad de supervisión, reconciliación ante desconexión y bloqueo de un segundo envío ante fill parcial o incierto. La prueba de seguimiento cubre observación, no la política definitiva de una posición abierta.

### Decisiones con autorización expresa

- [ ] Elegir política de mantenimiento y aprobar cobertura, persona responsable y actuación si el mercado cierra, se pierde conexión o vence la reserva. Si se acuerda una intervención manual por tiempo, autorizarla explícitamente. Un cierre automático requeriría una aprobación separada y pruebas propias.
- [ ] Aprobar más adelante cualquier cambio de configuración requerido y una única operación de GBPUSD en la cuenta DEMO autorizada. Conservar la prohibición de trading real. Esta tarea no autoriza cambios ni órdenes.

### Al aparecer una señal real única

- [ ] Capturar una vela M15 cerrada, señal y SL/TP vigentes, Bid/Ask y horario negociable. Confirmar de nuevo cuenta, equity, margen libre, cotización reciente, ausencia de conflicto de posiciones/órdenes y estado de intento y latches.
- [ ] Recalcular la pérdida de precio adversa de 0,01 con `order_calc_profit`, sumar fees, comisión y reserva aplicables, y comprobar el margen nominal y adverso con `order_calc_margin`. Respetar volumen mínimo y paso, 0,25 % por operación, 1 % agregado, 1 % de pérdida diaria y los límites de posiciones. Rechazar si las cifras o la evidencia no alcanzan.
- [ ] Con autorización y prevalidación completas, consumir como máximo un intento al llegar al bróker. Tras el fill conciliar el riesgo efectivo, volumen y SL/TP. Si el estado es incierto, preservar el bloqueo y verificar con el bróker sin reenvío. Mantener supervisión hasta cierre confirmado y registrar el resultado.

## Pruebas dirigidas y alcance

Se cotejaron los cinco artefactos, el conteo, los tiempos y los seis trazos con Python 3.10, de solo lectura. **Pasaron 12 pruebas dirigidas.** Cubrieron pérdida de NTP, cierre cooperativo, rechazo de vela atrasada o duplicada, valoración en moneda de cuenta, vencimiento y falta de fees o swap, aislamiento del intento y límites de lote mínimo, exposición agregada y margen, además de las guardas de modo signals. Las pruebas usaron mocks y estados temporales. Algunas guardas de producción se probaron con EURUSD como fixture. La integración con la ficha definitiva de GBPUSD queda en el checklist. [Pruebas de seguimiento](backtesting/test_task61_watch.py) · [Pruebas de costes](backtesting/test_task60_shadow.py) · [Pruebas del contrato](tests/test_conservative_risk_integration.py) · [Pruebas por símbolo](backtesting/test_multi_symbol_readiness.py)

Se agregó únicamente este informe. Se mantienen `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. Esta tarea no consultó MT5 ni ejecutó `main.py`, envió órdenes o mensajes, cambió la estrategia o estados persistentes, ni activó una política de cierre.
