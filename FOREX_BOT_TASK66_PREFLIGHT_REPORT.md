# Tarea 66 — Preflight de una única operación DEMO GBPUSD

**NO GO.** El recorrido está integrado para evaluación técnica con un bróker simulado. La habilitación de una operación sigue condicionada a los fees aplicables a la cuenta, una hipótesis de deslizamiento aprobada y sustentada, el débito adverso de swap, el calendario efectivo, la semántica horaria de los deals y una autorización expresa. El sondeo de lectura opcional sirve para renovar valores del terminal cuando se vaya a evaluar una señal.

## Integración y recuperación

La prueba de integración usa indicadores y señales M15 de GBPUSD obtenidos del archivo existente, la API de órdenes sustituida por mocks y los componentes reales de producción de dimensionamiento, persistencia y supervisión temporal. La conexión entre análisis, gestor de órdenes y supervisión se inspeccionó estáticamente en `main.py`. La prueba llama a esos componentes desde un arnés aislado. Los casos archivados sirven para reproducir un SL y su dirección. La fecha de su vela se mantiene en el reloj del archivo.

1. Una señal GBPUSD válida aporta SL y TP de la estrategia. La entrada requiere cuenta Standard/USD autorizada de ICMarketsSC-Demo, cotización utilizable, spread dentro del límite, costes completos, margen, cobertura temporal y sizing conservador. La exposición previa o una orden pendiente bloquea esta prueba. El límite de tres posiciones sigue siendo el tope general.
2. La identidad se comprueba después de la prevalidación del bróker y, junto con la exposición, antes del envío. Si la comprobación final falla después de reservar la entrada, queda el intento local reservado y se registra que no hubo solicitud de ejecución. La reserva evita otro envío.
3. La orden de apertura, su dirección, los deals, el identificador y el ticket deben explicar todo el volumen de la posición antes de que el flujo temporal repare protecciones o entregue esa posición al gestor. Si falta evidencia, el resultado se marca incierto y se bloquean nuevas entradas. El ticket candidato se conserva para cotejarlo cuando el historial esté disponible. La recuperación temporal ya no pasa por la búsqueda antigua que atribuía posiciones por símbolo, magic y hora aproximada.
4. El UTC del primer deal validado inicia las 12 horas. El controlador guarda el estado en el namespace de la DEMO autorizada. En esta prueba, la recuperación y el envío a los gestores de stops exigen la misma atribución verificable. Al vencer, el controlador vuelve a validar identidad, volumen, sesión, cotización y ausencia de solicitudes pendientes. Comprueba el cierre dirigido por ticket y registra la intención antes de enviar. El resultado queda pendiente hasta que concuerdan la ausencia de posición y su historial de deals. Esa confirmación actualiza también el estado de la prueba de intento único.
5. La supervisión puede retomar las comprobaciones al restablecerse la conexión o reabrirse el mercado si el cierre aún no se había solicitado. Una solicitud registrada con resultado parcial o incierto requiere reconciliación e intervención si queda exposición. El mecanismo conserva el intento y las protecciones existentes. No garantiza un fill exactamente a las 12 horas. La protección económica termina en su horizonte aprobado aunque se siga supervisando la posición.

La comprobación de reloj distingue el tick vivo del deal confirmado. El flujo usa el calibrador existente para frescura de ticks y exige evidencia fechada para interpretar `time` y `time_msc` de los deals. Se probó +2 h y +3 h, así como un desplazamiento contradictorio. La comparación de la hora mínima del deal respeta la resolución de milisegundos del bróker. La Tarea 63 observó +2 h en los ticks de GBPUSD. Ese snapshot no valida el reloj de los deals, tiempos históricos ni futuras transiciones. Los intervalos de sesiones del controlador deben proceder de un calendario vigente, con sus descansos y excepciones. El marcador de triple y la hora ordinaria de corte orientan la validación. [Sesiones de IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/trading-hours) · [Swap de IC Markets SC](https://www.icmarkets.sc/en/trading-pricing/swap-rates) · [Historial de deals de MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py)

## Economía de GBPUSD

| Variable | Evidencia | Condición pendiente |
|---|---|---|
| Comisión Standard | USD 0 por lote y lado según el plan de MetaTrader publicado. | Renovar la referencia si cambian la tarifa o el plan. [Cuenta Standard de IC Markets SC](https://www.icmarkets.sc/en/trading-accounts/standard-account) |
| Fees adicionales | La documentación comercial confirma la comisión del plan. | Obtener evidencia para GBPUSD en esta DEMO, por lado y para el cierre temporal, con importe, moneda y vigencia. Registrar cero solo cuando se confirme. |
| Spread | Snapshot del 20 de noviembre de 2026 a las 01:53 UTC, Bid 1,30856 y Ask 1,30866, diez puntos. El modelo usa el lado ejecutable. | Renovar Bid/Ask al aparecer la señal. Los datos históricos de GBPUSD no acreditan el markup vivo ni el deslizamiento. |
| Deslizamiento | 5+5, 10+10 y 20+20 puntos cubren tres hipótesis de entrada y SL. | Justificar y aprobar los buffers operativos con evidencia de ejecución. La salida por vencimiento tiene su propia incertidumbre. |
| Swap | Snapshot en modo puntos, BUY −3,872 y SELL −4,136 por lote. Valor observado modelado de USD 3,87 / 4,14 por lote y unidad. Para 0,01 lote, unos USD 0,039 / 0,041 por unidad. | Obtener tasas vigentes, calendario aplicable, débito adverso por dirección y unidades normales/triples. El tope no depende de créditos positivos. |
| Contrato y valoración | 100.000 GBP/lote, paso y mínimo de 0,01, punto y tick de 0,00001, beneficio en USD. La valoración guardada de 100 ticks para 0,01 fue USD 1,00 por lado. | Repetir con el SL real de la señal y especificaciones y cotización vigentes. Usar `order_calc_profit` en moneda de la cuenta. [Valoración MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py) |
| Margen y equity | USD 13,09 de margen a 0,01 lote para BUY y SELL en el snapshot. USD 1.000 de equity y margen libre, con apalancamiento observado de 1:100. | Tomar equity, margen libre y margen adverso actuales. El presupuesto de USD 2,50 es ilustrativo. [Cálculo de margen MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py) |

Los valores observados proceden del snapshot conservado de la Tarea 63. Las reservas de esta sensibilidad se redondean hacia arriba a USD 0,12 BUY y USD 0,13 SELL a 0,01 lote para tres unidades. Sirven para dimensionar el efecto del swap observado. La validez operativa de ese límite sigue abierta. [GBPUSD guardado](backtesting/diagnostics/tarea63_runs/20261120T015341Z_1669ed78e4e942a884dc2eabb0fccc05/GBPUSD.json) · [Evaluación económica anterior](FOREX_BOT_TASK64_FINAL_BLOCKERS.md)

### Sensibilidad a 0,01 lote

Pérdida adversa en USD **antes / después** de la reserva ilustrativa de tres unidades. Los seis casos reproducen el SL original. Se traslada su distancia al Bid de referencia guardado en la evaluación anterior y se aplica la normalización de precio. Para BUY se parte del Ask y para SELL del Bid. El spread ya forma parte de esa distancia y se cuenta una vez. Cada punto adverso por lado equivale a USD 0,01 para esta prueba fija. La segunda cifra suma el swap ilustrativo, con comisión publicada de USD 0 y sin atribuir importe a fees desconocidos.

| Vela archivada, sep. 2026 | Lado | SL original | 5+5 | 10+10 | 20+20 |
|---|---|---:|---:|---:|---:|
| 04 16:30 | SELL | 1,3527279024 | 1,610 / 1,740 | 1,710 / 1,840 | 1,910 / 2,040 |
| 07 18:00 | BUY | 1,3535904103 | 0,910 / 1,030 | 1,010 / 1,130 | 1,210 / 1,330 |
| 07 18:15 | BUY | 1,3536143095 | 0,900 / 1,020 | 1,000 / 1,120 | 1,200 / 1,320 |
| 08 16:45 | BUY | 1,3541111427 | 1,270 / 1,390 | 1,370 / 1,490 | 1,570 / 1,690 |
| 08 17:15 | BUY | 1,3541188934 | 1,350 / 1,470 | 1,450 / 1,570 | 1,650 / 1,770 |
| 08 17:30 | BUY | 1,3543307582 | 1,310 / 1,430 | 1,410 / 1,530 | 1,610 / 1,730 |

En los tres escenarios caben 6 de 6 casos antes de la reserva y después de incorporar la reserva ilustrativa. Los márgenes mínimos restantes del presupuesto son USD 0,76, USD 0,66 y USD 0,46, respectivamente. Son importes aún disponibles para costes pendientes o un mayor débito, condicionados al equity de referencia de USD 1.000. El lote mínimo para una señal futura queda sin confirmar con costes completos. Los escenarios no limitan la pérdida en un gap, ni la distancia entre un stop y su ejecución. [Casos de la Tarea 60](FOREX_BOT_TASK60_REPORT.md)

## Condiciones para autorizar una orden

| Tipo | Comprobación |
|---|---|
| Comprobado en software | Símbolo e identidad, intento único, cuantización por volumen, cuenta USD, evidencia temporal fechada, plazo persistente, conciliación por orden/posición/deals, ausencia de reenvío, cierre parcial o incierto y recuperación. Los límites de riesgo permanecen en 0,25 % por entrada, 1 % agregado, máximo general de tres posiciones y pérdida diaria del 1 %. |
| Evidencia externa | Confirmar fees, buffers, swap adverso por lado, calendario de sesiones y rollover de la DEMO con sus excepciones, e interpretación del reloj de deals y de la ventana del historial usada por el límite diario. Si la cuenta es netting o exchange, verificar que el bróker respeta el cierre por ticket para la posición atribuida. |
| Renovar al aparecer la señal | Cuenta autorizada y modalidad, equity, margen libre y adverso, exposición, pendientes y latches, P/L diario y riesgo agregado, hora de la vela M15 cerrada, frescura del tick, Bid/Ask, SL/TP, costes, calendario y reserva. El cálculo completo debe dejar 0,01 lote dentro del presupuesto. |
| Decisión del titular | Aprobar evidencia y supuestos económicos y autorizar expresamente la activación para un único intento GBPUSD, incluida la actuación de 12 horas. Acordar quién supervisará y cómo se conciliará la posición si el mercado está cerrado o el resultado es incierto. |
| Comportamiento aún simulado | Respuestas FOK/IOC, ejecución y coste efectivos, contabilización del swap, parciales, cierre dirigido por ticket, límites de latencia y recuperación de IPC. Los mocks demuestran el flujo de software. Un cambio externo entre la última comprobación y el envío sigue siendo posible. |

El paso mínimo es obtener primero la evidencia externa. Las condiciones dependientes del mercado se validan una sola vez con valores vigentes. El sondeo preparado reutiliza el supervisor existente y emite un snapshot GBPUSD con la cuenta DEMO autorizada, exposición, cotizaciones con referencia UTC independiente, tasas y modo de swap, tamaño de contrato y cálculo de margen al mínimo. Su duración está limitada a 90 s, la memoria a 512 MiB y la salida supervisada a 4 MiB. El resultado de lectura conserva `authorizes_order=false`. La modalidad de cuenta y la cotización observadas no sustituyen la prueba del reloj de fills, la tarifa del bróker o la sesión aplicable.

Ejecutar este comando **solo cuando corresponda renovar datos** desde PowerShell local con el terminal autorizado abierto. El sondeo quedó preparado y sin ejecutar.

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1' -Task66Preflight
```

## Validación y archivos

**59 pruebas dirigidas aprobadas con Python 3.10.** Fueron 20 de esta tarea, 29 del controlador de 12 horas, seis regresiones de diagnóstico y riesgo y cuatro de tiempo M15. Pasó el análisis de sintaxis de siete archivos Python y del wrapper PowerShell.

| Área | Casos comprobados |
|---|---|
| Entrada y riesgo | Vela inválida, señal archivada válida, fee ausente, lote mínimo fuera del presupuesto, riesgo efectivo excesivo, pérdida diaria y riesgo agregado, cuenta cambiada, datos de mercado vencidos y órdenes prohibidas en signals. |
| Primer fill y supervisión | Fill completo y parcial, +2 h y +3 h con evidencia, reloj contradictorio, estado conservado tras reinicio, señal de swap insuficiente y posiciones ajenas o mezcladas excluidas. Los gestores conservaron sus reglas. |
| Vencimiento | SL/TP antes del plazo, aviso previo, vencimiento exacto, mercado cerrado y reapertura, desconexión, cierre completo y parcial, rechazo, timeout y respuesta ambigua. El estado de intento único se conservó y el remanente parcial quedó pendiente de gestión manual. |
| Sesiones y diagnóstico | Última M15 cerrada, transición estacional ambigua, triple y saldo de reserva. El diagnóstico aislado solo consulta GBPUSD, bloquea ante exposición previa y mantiene `authorizes_order=false`. |

| Archivo | Aporte |
|---|---|
| [order_manager.py](order_manager.py) | Revalidación junto al envío, comprobación de exposición, conciliación estricta del fill temporal y sincronización del cierre con el registro de intento único. |
| [demo_time_limit.py](demo_time_limit.py) | Registro del primer fill antes de gestionar el ticket y validación de la hora con la resolución del historial. |
| [trade_manager.py](trade_manager.py) y [main.py](main.py) | Recuperación con el UTC establecido por el fill y entrega exclusiva de la posición acreditada a los gestores de stops cuando se habilite la prueba. |
| [tests/test_task66_preflight.py](tests/test_task66_preflight.py) | Ciclo integrado con mocks y estados temporales, pruebas de bloqueo y sensibilidad de los seis casos. |
| [tarea63_economics_readonly.py](backtesting/diagnostics/tarea63_economics_readonly.py), [tarea54_readonly.py](backtesting/diagnostics/tarea54_readonly.py), [run_tarea54_local.ps1](backtesting/diagnostics/run_tarea54_local.ps1) | Modo opcional de preflight solo para GBPUSD en el diagnóstico existente. |

Los valores finales son `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False` y `ENABLE_DEMO_TIME_LIMIT=False`. Las pruebas sustituyen la API de MT5 y usan un directorio temporal para todo el estado de la simulación. Se verificó estáticamente `main.py` sin ejecutarlo. [Configuración](config.py)
