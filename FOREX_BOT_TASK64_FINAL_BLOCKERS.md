# Tarea 64 — Bloqueos finales de GBPUSD y USDJPY

**NO GO. GBPUSD sigue siendo el primer candidato.** El snapshot y las pruebas locales cierran la valoración monetaria del swap observado y la aritmética de una reserva de 12 horas bajo un calendario ordinario. Siguen abiertos los fees aplicables a esta DEMO, los márgenes adversos de ejecución, el límite de débito de swap y la política de vencimiento. La comprobación final requiere una señal y datos vigentes.

## Evidencia de la última sesión

Se leyeron los seis archivos de la ejecución `20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05`. La cuenta Standard/USD reportó equity y margen libre de USD 1.000, margen usado de USD 0 y apalancamiento 1:100. Ambos símbolos terminaron en `snapshot_only_no_policy_or_fee_confirmation`. La sesión terminó normalmente, con cero envíos, cero mensajes a Telegram y sin errores en stdout o stderr. El margen usado de cero es un campo de la cuenta. El snapshot no enumera posiciones ni órdenes pendientes. [Resumen](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/summary.json) · [Etapas](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/initialize.jsonl)

| Dato guardado | GBPUSD | USDJPY |
|---|---|---|
| Especificación, hora UTC del 20 nov. 2026 | 01:53:48,140 | 01:53:49,177 |
| Observación Bid/Ask, hora UTC | 01:53:49,062 | 01:53:50,020 |
| Bid / Ask y spread | 1,30856 / 1,30866. 0,00010, diez puntos, un pip. | 159,295 / 159,304. 0,009, nueve puntos, 0,9 pip. |
| Contrato y modo de cálculo | 100.000 GBP/lote, `trade_calc_mode=0` Forex. | 100.000 USD/lote, `trade_calc_mode=0` Forex. |
| Point / tick size | 0,00001 / 0,00001 | 0,001 / 0,001 |
| Volumen mínimo / paso / máximo | 0,01 / 0,01 / 200 lotes | 0,01 / 0,01 / 200 lotes |
| Monedas de beneficio / margen | USD / GBP | JPY / USD |
| Margen nominal de 0,01, BUY / SELL | USD 13,09 / 13,09 | USD 10,00 / 10,00 |
| Pérdida modelo de 100 ticks, BUY / SELL | USD 1,00 / 1,00 | USD 0,63 / 0,63 |
| Modo de swap y tasas BUY / SELL | Modo 1, puntos. −3,872 / −4,136. | Modo 1, puntos. +8,460 / −17,292. |
| Swap monetizado por lote normal, BUY / SELL | −USD 3,87 / −USD 4,14 | +USD 5,31 / −USD 10,85 |
| Marcador de día triple / multiplicadores diarios | `swap_rollover3days=3`, con los siete campos diarios en `null`. | `swap_rollover3days=3`, con los siete campos diarios en `null`. |

Las lecturas se tomaron el **19 de noviembre a las 20:53, hora de Bogotá**. El desplazamiento de +2 h respecto del timestamp bruto es de esos ticks. Sus edades estimadas fueron 170 y 110 ms, respectivamente. La pérdida de 100 ticks se calculó desde el precio de referencia elegido por lado. Es una valoración hipotética, sin SL de estrategia ni fees, y no representa una entrada valorada. [GBPUSD](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/GBPUSD.json) · [USDJPY](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/USDJPY.json) · [Propiedades de MetaTrader](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants)

## Costes Standard y valoración de 12 horas

IC Markets SC publica **USD 0 de comisión por lote y lado** para Standard MetaTrader. La ficha describe el coste de ejecución Standard por spread. El código debe conservar el spread dentro de Bid/Ask y contabilizarlo una sola vez. Los términos generales de Raw Trading Ltd contemplan cargos adicionales cuando correspondan, sin fijar un importe para esta DEMO Standard/USD de GBPUSD o USDJPY. Los fees en cero del ledger anterior son observados, sin confirmar la tarifa de la próxima entrada. Hace falta confirmación por símbolo y lado, incluido cero cuando proceda. La tabla de cargos de cuentas Swap Free corresponde a otro plan. [Oferta Standard](https://www.icmarkets.sc/en/trading-accounts/standard-account) · [Tarifa por lado](https://www.icmarkets.sc/en/trading-pricing/spreads/) · [Términos, sección 13](https://cdn.icmarkets.com/uploads/FSA/IC%20Markets%20Terms%20%26%20Condition%20FSA.pdf) · [Ledger anterior](FOREX_BOT_TASK62_REPORT.md)

La política de ejecución publicada admite variaciones del precio ejecutable con mercado y liquidez. Los nueve SL archivados de la Tarea 60 siguen siendo **escenarios de investigación de 5 puntos en la entrada y 5 en el stop**. Ni el spread de esta sesión ni las diferencias con el histórico miden el deslizamiento. Hacen falta pares trazables de precio de referencia y fill, o condiciones de ejecución aplicables que justifiquen los márgenes adversos por lado. Un cierre temporal tendría comportamiento propio. [Política de ejecución](https://cdn.icmarkets.com/uploads/FSA/Order_Execution_Policy_FSA.pdf) · [Nueve casos archivados](FOREX_BOT_TASK60_REPORT.md)

**GBPUSD.** En Forex, 100.000 GBP por lote por 0,00001 USD/GBP da USD 1 por punto/lote. Los puntos −3,872 y −4,136 son coherentes con los importes redondeados a dos decimales que guardó la valoración, −USD 3,87 y −USD 4,14 por lote. La lectura permite presupuestar escenarios en USD. El diagnóstico valoró un desplazamiento de precio con `order_calc_profit` y no observó un cargo de financiación contabilizado. [GBPUSD guardado](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/GBPUSD.json) · [Valuación en moneda de cuenta](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py)

| Escenario a las tasas de ese snapshot, USD | GBPUSD BUY a 0,01 | GBPUSD SELL a 0,01 | USDJPY BUY a 0,01 | USDJPY SELL a 0,01 |
|---|---:|---:|---:|---:|
| Cero rollovers efectivamente cruzados | 0 | 0 | 0 | 0 |
| Débito modelado de un rollover normal | 0,03870 | 0,04140 | 0,00000 | 0,10850 |
| Débito modelado de tres unidades | 0,11610 | 0,12420 | 0,00000 | 0,32550 |
| Tres unidades, redondeadas hacia arriba a céntimos | **0,12** | **0,13** | 0,00 observado | 0,33 |

El contrato actual exige para 12 horas cobertura declarada de al menos **un evento y tres unidades ponderadas**. La reserva propuesta sería el débito adverso validado por lote de cada dirección × unidades exigidas × volumen. Los USD 0,12 y 0,13 de GBPUSD son el mínimo redondeado para *estas tasas y tres unidades*. Un cambio de tasa, redondeo de cargo distinto o calendario especial puede exigir más. Si la ventana real no cruza un rollover ordinario el coste esperado del intervalo puede ser cero, pero eso no elimina la cobertura que exige el contrato. La política requiere hora del fill confirmada, calendario aplicable, límite adverso verificable y aprobación. [Validador existente](conservative_risk.py)

La FAQ oficial da una referencia ordinaria de corte a las 17:00 de Nueva York y triple el miércoles. También describe el rollover a medianoche del servidor para MT4. En el calendario ordinario de Nueva York, las 17:00 corresponden a 22:00 UTC en horario estándar y a 21:00 UTC en horario de verano. Si se tomara la hora de este snapshot como un fill hipotético en noviembre, 01:53–13:53 UTC no cruzaría el corte ordinario. El marcador de triple guardado es coherente con la referencia publicada. Los multiplicadores diarios y excepciones de la DEMO MT5 siguen pendientes, igual que el horario negociable antes de una salida. [FAQ de IC Markets SC](https://www.icmarkets.sc/en/help-resources/help-centre) · [Swaps y triple](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Horarios de negociación](https://www.icmarkets.sc/en/trading-pricing/trading-hours/)

**USDJPY.** Un punto por lote equivale a 100 JPY. Las tasas guardadas equivalen a +846 JPY BUY y −1.729,2 JPY SELL por lote. Dividir aproximadamente por los precios observados en JPY/USD da +USD 5,31 y cerca de −USD 10,86 por lote. El cálculo guardado de MT5 fue +USD 5,31 y −USD 10,85. El desvío SELL es inferior a un céntimo antes del redondeo. La aproximación usando el precio desplazado del escenario reproduce el importe a dos decimales. El resultado guardado ya está en USD y debe usarse como tal. El crédito BUY se excluye del presupuesto. Para una orden se requiere conversión vigente y una cobertura de débito verificable para cada lado. [USDJPY guardado](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/USDJPY.json) · [Valuación en moneda de cuenta](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py)

## Decisión de duración

| Política | Regla nueva y efecto sobre la prueba | Desconexión o mercado cerrado |
|---|---|---|
| **A. Salida antes del rollover** | Restringe la ventana de entrada y exige una salida confirmada antes del corte. Si las reglas habituales no cierran, haría falta una intervención manual autorizada que podría truncar la señal. El ahorro del swap depende del cierre efectivo. | Un corte de conexión o la falta de una cotización ejecutable puede impedir salir. Exige una contingencia de financiación y reconciliación al recuperar conexión. |
| **B. Horizonte de 12 horas desde el fill, con reserva** | Añade una fecha UTC de vencimiento persistida, cobertura por lado, avisos previos y actuación al vencer si la posición sigue abierta. Conserva las salidas por SL/TP y su gestión habitual mientras haya cobertura y no corresponda una intervención autorizada. | Si la posición sigue abierta sin mercado o conexión, se registra exposición pendiente, se bloquean nuevas entradas y se concilian posición, deals y swap al recuperar servicio. El plazo por sí solo no liquida la operación. |

**Recomiendo B para la única prueba de GBPUSD**, condicionado a documentar y aprobar la reserva y el procedimiento de vencimiento. Permite presupuestar un débito de rollover sin depender de un cierre manual justo antes del corte. La reserva tiene un horizonte económico. Para que 12 horas sea un límite efectivo, hace falta autorizar el procedimiento de salida y confirmar el cierre. Si al vencer el mercado está cerrado, el cierre no se puede garantizar. Un cierre automático seguiría requiriendo una autorización separada y pruebas propias. [Diseño temporal y requisitos de cierre](FOREX_BOT_TASK63_DEMO_READINESS.md)

## Matriz de bloqueos

| Bloqueo | Evidencia disponible | ¿Resuelto? | Qué falta exactamente | Acción necesaria |
|---|---|---|---|---|
| Comisión Standard y spread | Tarifa oficial de USD 0 por lote/lado y Bid/Ask guardado para ambos símbolos. | **Sí**, para el plan publicado y el spread del snapshot. | El spread de una futura entrada. | Mantener la comisión documentada y recalcular el spread desde Bid/Ask vigente, una sola vez. |
| Fees adicionales de ejecución y conversión | Términos generales y cero en el ledger observado. | **No. Documentación del bróker.** | Cero confirmado o importe, moneda y unidad de cargos por entrada y salida aplicables a GBPUSD en la DEMO. Equivalente y posibles cargos de conversión para USDJPY. | Conseguir confirmación escrita o tarifa vinculada a esa cuenta, con fecha y vigencia. |
| Monetización de swap y conversión | Los importes BUY y SELL de cada símbolo ya están en USD. Las pruebas cotejan puntos, contrato, cotización y valor guardado. | **Sí**, para la lectura guardada. | Conversión, tasas y límites adversos vigentes para una operación. | Usar la valoración de moneda de cuenta en el momento de la señal, sin volver a convertir a USD. |
| Rollover y reserva GBPUSD | Horario ordinario oficial, marcador de triple y escenarios de USD 0,12 BUY y 0,13 SELL a 0,01. | **Parcial. Documentación y decisión.** | Calendario aplicable a esta DEMO MT5, excepciones del intervalo y límite adverso en USD por dirección, con criterio de cargo y vigencia. | Confirmar con el bróker esos datos. Recalcular con la hora del fill y someter la cobertura a aprobación. |
| Buffers adversos de ejecución | Escenario 5+5 y política de ejecución sin una cota de precio aplicable a esa hipótesis. | **No. Evidencia de ejecución.** | Referencia y fill trazables para entrada y stop, por símbolo/lado, o condiciones aplicables que justifiquen los márgenes. | Obtener esa evidencia sin generar operaciones en esta tarea. Mantener 5+5 como escenario de investigación. |
| Vencimiento persistente y avisos | Diseño de Tarea 63 y monitor que estima la cobertura y bloquea nuevas entradas. | **Pendiente de programación e integración.** | Fecha absoluta desde un fill conciliado, alertas idempotentes y reconciliación tras reinicio. | Cuando se apruebe la política, implementar y probar esos puntos sin alterar la gestión habitual. Probar también que la entrada DEMO se limita a GBPUSD y un intento. |
| Elección de mantenimiento | Alternativas A y B comparadas. | **Pendiente de decisión del titular.** | Elegir B o A, aprobar cobertura y definir responsable y actuación al vencer o perder conexión. | Autorizar por separado cualquier intervención de cierre y la propia prueba de GBPUSD. |
| Señal y presupuesto efectivo | Equity y margen de la sesión anterior y sensibilidad de nueve SL históricos. | **Solo con señal vigente.** | Vela M15 cerrada, SL/TP, cotización, equity, margen, estado de cuenta, posiciones, pendientes, latches y riesgo diario/agregado actuales. | Comprobar pérdida adversa al SL, fees, comisión y reserva en USD. Rechazar si el lote mínimo no cabe en el 0,25 % o en los demás límites. |

No se preparó otro diagnóstico. Repetir el snapshot sería insuficiente para confirmar los fees, el calendario excepcional o los márgenes adversos de ejecución. Lo más directo es resolver primero esa documentación y la decisión de duración. Las comprobaciones dependientes del mercado quedan reservadas para una señal vigente y una autorización expresa.

## Pruebas nuevas y cambios

**Pasaron seis pruebas dirigidas nuevas**, usando los archivos guardados y un mock de las valoraciones de MT5. Verificaron la integridad del cierre de sesión, spread y edad de las cotizaciones guardadas, aritmética y márgenes de GBPUSD, conversión y redondeo de USDJPY, ausencia de doble conversión, redondeo hacia arriba de la reserva y rechazo de un céntimo menos, y los límites de tiempo con DST y triple usando el calendario ordinario como supuesto. El test conserva los seis archivos byte a byte. No se repitieron las pruebas ya aprobadas. [Pruebas de la Tarea 64](backtesting/test_task64_saved_economics.py)

Se agregaron únicamente este informe y las pruebas aisladas. Se mantienen `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. No se consultó MT5, ejecutó `main.py`, enviaron órdenes, cambiaron históricos, estados o latches ni se implementaron cierres temporales. [Configuración](config.py)
