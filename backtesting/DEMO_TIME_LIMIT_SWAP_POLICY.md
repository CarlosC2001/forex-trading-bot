# Diseño previo: límite de 12 horas y reserva de swap para la primera DEMO EURUSD

Estado: propuesta de investigación; no está integrada ni activada en producción.

## Evidencia histórica

Duraciones UTC registradas en los replays A, usando los cuatro escenarios de slippage. Percentiles por rango más cercano; no se agrupan escenarios como operaciones independientes.

| Fuente | Cerradas | Mín. h | Mediana h | P90 h | P95 h | Máx. h |
|---|---:|---:|---:|---:|---:|---:|
| Julio-agosto | 48–52 | 0,05 | 1,42–1,61 | 5,49–7,03 | 11,77–11,97 | 54,51 |
| Septiembre-octubre | 55–56 | 0,12 | 1,34–1,71 | 4,27–4,85 | 9,78–9,95 | 50,00 |
| Noviembre | 7 | 0,84–0,85 | 2,93 | 11,91–12,15 | 11,91–12,15 | 11,91–12,15 |
| Ledger histórico EURUSD | 48 | 0,09 | 1,61 | 6,77 | 14,75 | 61,83 |

Operaciones cerradas que habrían superado cada horizonte:

| Fuente | >4 h | >8 h | >12 h | >24 h |
|---|---:|---:|---:|---:|
| Julio-agosto A | 6–7 | 3–4 | 2 | 2 |
| Septiembre-octubre A | 8–9 | 4 | 2 | 1 |
| Noviembre A | 1 | 1 | 0–1 | 0 |
| Ledger EURUSD | 8 | 4 | 3 | 2 |

En el replay de un punto, las posiciones que superaron 12 h incluyeron cierres después de 16,55 h, 48,25 h, 50,00 h y 54,51 h; en noviembre una posición cerró a 12,15 h. El ledger EURUSD contiene tres posiciones mayores de 12 h (14,75 h, 53,49 h y 61,83 h). Un límite de 12 h cambiaría esas salidas; no se recalculó su P/L con una salida temporal.

El ledger EURUSD registró 35 cierres SL, 8 TP y 5 CLIENT. El ledger no conserva modificaciones de SL suficientes para separar SL inicial de dinámico. En A, los replays sí distinguen `INITIAL_SL`, `DYNAMIC_SL` y TP.

## Advertencia de timestamps y rollovers

Los manifiestos de ticks declaran epoch MT5 convertido directamente a UTC. Sin embargo, el archivo diario EURUSD del viernes 3 de julio contiene ticks hasta `2026-07-03T23:56:54.878+00:00` y una vela M15 de las 23:45 UTC. IC Markets publica cierre de precios el viernes a las 23:57 de hora de servidor y que el servidor es GMT+2/GMT+3 para alinearse con el cierre de Nueva York. Esa coincidencia sugiere que algunos timestamps de investigación podrían representar hora de servidor bajo etiqueta UTC.

Por ello, los conteos de rollover calculados directamente con las etiquetas almacenadas no son definitivos. Para julio-agosto el conteo cambia de 6 cruces/2 triples a 7/0 si se interpreta la hora guardada como hora de servidor GMT+3 y se convierte con el calendario histórico. Para septiembre-octubre cambia de 4/3 a 8–9/4–5. El ledger EURUSD, cuyas fechas vienen de la conciliación histórica, cruza seis eventos estimados, uno triple y ninguno múltiple. Las duraciones entre entrada y salida no cambian por un desplazamiento constante; sí cambian su relación con cierres de sesión y rollovers. No se modificaron los datos ni se eligió una interpretación sin validación.

El ledger EURUSD histórico muestra cinco cargos no nulos de swap: débitos por USD 0,08 y créditos por USD 0,06, neto −USD 0,02. Es una observación pasada, no una tasa para presupuestar la nueva cuenta. El swap reportado por el bróker es la evidencia monetaria efectiva.

IC Markets publica rollover a las 00:00 de su hora de servidor, alineada con el cierre de Nueva York, y swap triple de FX el miércoles. Las tasas actuales y el modo de cálculo deben leerse de la especificación vigente del símbolo. Referencias: [FAQ de IC Markets SC](https://www.icmarkets.sc/en/help-resources/help-centre) y [tasas de swap](https://www.icmarkets.sc/en/trading-pricing/swap-rates).

## Política temporal propuesta

1. Tomar `entry_time_utc` del fill confirmado, no de la señal ni del envío. Preservar el timestamp original de MT5 y guardar también su UTC calibrado.
2. Calcular `expiry_utc = entry_time_utc + 12 horas` usando datetime consciente de zona horaria.
3. Antes de autorizar la entrada, resolver las sesiones vigentes de EURUSD y comprobar que el periodo hasta el vencimiento no atraviesa cierre semanal ni termina con el mercado cerrado. Si la sesión/horario no puede verificarse, rechazar la entrada. La consulta MT5 de sesiones no se realizó en esta tarea.
4. Calcular los eventos de rollover en `(entry_time_utc, expiry_utc]` con el calendario DST del bróker. Para dimensionamiento previo, reservar el peor caso de un evento triple durante un horizonte de hasta 24 h.
5. Guardar atómicamente en el namespace de la cuenta: símbolo, dirección, identificador/ticket, fill UTC, vencimiento UTC, estado de intento único, tasas y modo de swap usados, fuente y timestamp UTC, reserva inicial, swap debitado observado, rollovers cruzados y unidades triple consumidas.
6. Emitir aviso 30 min antes del vencimiento y cuando la reserva ya no cubra el próximo rollover; al vencimiento, bloquear nuevas entradas y alertar.
7. El administrador existente sigue supervisando SL/TP, Break Even y Trailing. Un cierre temporal tendría prioridad solo si se aprueba como nueva regla; no debe alterar SL/TP ni los gestores existentes.

El cierre semanal requiere además una regla explícita: rechazar entradas cuyo vencimiento caiga dentro de un intervalo cerrado. Un vencimiento puede ocurrir durante el fin de semana incluso con una entrada válida el viernes; no se debe diferir silenciosamente la orden hasta la reapertura.

## Reserva de swap y sizing

Para BUY y SELL, obtener el `swap_mode` y la tasa direccional vigente. En modo puntos, valorar un punto de swap por lote con la API de cálculo monetario de MT5; en modos de moneda distinta, requerir conversión vigente, fuente, hora y lado de cotización adecuados. La moneda final debe ser USD.

Sea `D_side = max(0, -tasa_direccional_en_USD_por_lote_y_rollover_normal)`. Para cualquier entrada de hasta 12 h, el peor calendario es un evento triple: `swap_reserve_per_lot = 3 × D_side`. La reserva total es ese importe por el volumen. No se acreditan swaps positivos al presupuesto. La tasa no se presume fija: volver a consultar/revaluar la exposición restante durante la supervisión y contrastarla con `position.swap` del bróker. Tasa, modo, conversión, sesión, fuente u hora ausentes/vencidos implican rechazo.

El límite monetario para sizing es el menor entre riesgo de 0,25 % de equity vigente, riesgo agregado restante y pérdida diaria restante. La pérdida adversa hasta SL (incluidos los buffers de 5 puntos de entrada y SL), fees/commission explícitos y la reserva de swap se suman antes de calcular volumen. Redondear hacia abajo al paso del símbolo. Rechazar si el mínimo excede ese límite o el margen libre.

No se puede expresar una reserva USD numérica en este diseño: no se consultaron tasas vigentes BUY/SELL, modo de swap ni sesiones de MT5, y el horizonte por sí solo no determina el coste.

## Procedimiento de vencimiento (solo diseño)

- Antes de cerrar: confirmar cuenta/servidor DEMO autorizados; leer posición y órdenes; vincular por magic, símbolo, dirección e identificador. En hedging, seleccionar el ticket exacto. En netting, exigir reconciliación única del `POSITION_IDENTIFIER` y ausencia de exposición ajena mezclada.
- Persistir `close_due` y una clave de intento antes de cualquier solicitud. Consultar primero si SL/TP ya cerró la posición. No modificar las protecciones existentes.
- Una respuesta `DONE` requiere consulta posterior y volumen cero antes de registrar `closed`. Un cierre parcial se registra con volumen remanente reconciliado.
- `None`, timeout, desconexión o respuesta ambigua -> `close_uncertain`, bloqueo persistente, sin reenvío automático; recuperar conexión y reconciliar posiciones, órdenes e historial antes de decidir otra acción.
- Mercado cerrado -> bloquear nuevas entradas, alertar y conservar el estado vencido. La posición sigue bajo protección del bróker por SL/TP y, con el proceso activo, bajo Break Even/Trailing. No se supone que la gestión local continúa durante una caída de Windows/Python/MT5.
- No limpiar el intento único al cerrar. La primera operación sigue consumiendo el cupo aunque el vencimiento termine en un cierre.

Un cierre de mercado al vencimiento modifica las salidas originales y enviaría una nueva orden de cierre. Requiere autorización explícita antes de implementar. Sin esa autorización, el único comportamiento preparado es bloquear entradas, alertar y mantener la supervisión hasta intervención manual.

## Matriz de pruebas para una futura integración

Estas pruebas no validan aún un controlador de duración, porque no existe ese controlador en producción. Antes de integrarlo, deben implementarse mocks dirigidos para: cierre normal antes de 12 h; vencimiento; mercado cerrado; rollover normal y triple; reinicio antes y después del vencimiento; MT5 desconectado; cierre ambiguo y parcial sin reenvío; cuenta no autorizada; reserva incompleta/vencida; persistencia de estados; y modo `signals` sin llamadas reales a `order_send`.

En esta tarea solo se ejecutaron las pruebas existentes de base: 13 mocks de swap/reserva, 1 de modo signals, 1 de latch de intento único al recargar el módulo y 1 de continuidad del supervisor durante parada controlada. Todas pasaron. No se ejecutaron pruebas de fecha límite inexistente ni se cambió producción.

## Estado de seguridad

Sin cambios en producción. `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. Sin consulta MT5, `main.py`, `order_send`, backtests ni modificación de históricos.
