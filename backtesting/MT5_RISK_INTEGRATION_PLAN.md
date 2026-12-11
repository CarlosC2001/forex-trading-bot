# Contrato de riesgo MT5 para una futura integración DEMO

Estado: este documento y `backtesting/mt5_risk_contract.py` describen el contrato de investigación y no habilitan trading. En Tarea 36 se añadió un adaptador de producción separado, conectado pero desactivado por bandera.

## Base técnica

La función de referencia es `mt5.order_calc_profit(action, symbol, volume, price_open, price_close)`. MT5 devuelve la ganancia/pérdida estimada en la moneda de la cuenta y devuelve `None` cuando no puede calcularla; en ese caso se consulta `last_error()` y se rechaza el cálculo. Así se delega a MT5 la valoración del instrumento y la conversión de divisa, sin fijar una fórmula exclusiva para EURUSD.

La estimación de margen usaría `mt5.order_calc_margin()` y la compararía con el margen libre recién consultado. Su resultado también está en moneda de cuenta y puede ser `None`; además, MT5 especifica que esta función no incorpora órdenes pendientes ni posiciones abiertas. Por eso no sustituye la consulta de exposición, el cálculo agregado ni el `order_check()` final sobre la solicitud completa.

Las especificaciones requeridas provienen de `symbol_info`: `point`, `trade_tick_size`, `trade_tick_value_loss`/`trade_tick_value_profit`, `trade_contract_size`, `digits`, monedas base/beneficio/margen, modo de cálculo, niveles de stops, modo de trading y reglas `volume_min`, `volume_max`, `volume_step` y `volume_limit`. El cálculo monetario principal seguiría siendo `order_calc_profit`; tick value y tamaño de contrato sirven para comprobar y registrar las especificaciones, no para sustituir el resultado de MT5.

Referencias: [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [order_calc_margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [propiedades de símbolos](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants).

## Regla preventiva

Para una cotización fresca Bid/Ask, SL ya validado y presupuestos de slippage explícitos en puntos:

1. La entrada ejecutable de referencia es Ask para BUY y Bid para SELL.
2. Desplazar el precio de entrada en contra de la operación por el presupuesto de slippage y redondearlo hacia fuera al `trade_tick_size`.
3. Desplazar el precio de ejecución del SL en contra de la operación por su presupuesto independiente y redondearlo también hacia fuera al tick válido.
4. Estimar la pérdida de cada volumen candidato con `order_calc_profit` entre esos dos precios. Añadir únicamente comisión y fee de entrada/salida expresos en moneda de cuenta. El spread ya está reflejado en los lados Bid/Ask y no se suma otra vez.
5. Fijar el presupuesto en `min(equity vigente × 0,25 %, riesgo agregado restante)`. El límite diario, el máximo de posiciones y la revisión de exposición siguen siendo controles independientes.
6. Redondear volumen hacia abajo desde el mínimo y en múltiplos de `volume_step`. Recalcular con MT5 tras cada redondeo. Si el lote mínimo excede el presupuesto, las especificaciones están incompletas, el coste no está explícito, el cálculo de MT5 falla o el margen es insuficiente, rechazar.
7. Consultar equity y margen libre en la misma lectura de cuenta. Si el llamador aporta cifras más altas, usar el menor valor. Antes de enviar, volver a refrescar cotización, cuenta, exposición, restricciones y límites y ejecutar `order_check()`.

Esta regla reserva slippage hasta los valores configurados, no garantiza una pérdida máxima. Un gap, ejecución peor, falta de liquidez o coste no conocido puede excederla.

## Procedimiento post-fill

1. Persistir la intención y consumir el bloqueo del intento antes de llamar a `order_send`. Una llamada iniciada cuenta como intento, aunque la respuesta sea ambigua. No reintentar automáticamente.
2. Aceptar como ejecución solamente un resultado terminal reconocido. Para `DONE_PARTIAL`, conservar el bloqueo y reconciliar el volumen acumulado mediante deals, órdenes y posición.
3. Consultar posición, deal/orden, cuenta y `symbol_info`. Si una consulta devuelve `None`, hay excepción, los identificadores no son únicos o los volúmenes no coinciden, marcar `uncertain`, bloquear nuevas entradas, alertar y conservar el estado para reconciliación; no tratarlo como ausencia de operación.
4. Confirmar en el bróker el precio promedio real, volumen acumulado, SL y TP. Falta o diferencia no explicada de SL/TP significa `protection_unconfirmed`; bloquear, alertar y activar solamente un procedimiento de protección o cierre previamente autorizado. Este módulo no modifica ni cierra posiciones.
5. Recalcular el riesgo con precio y volumen reales, SL vigente desplazado por el presupuesto de ejecución de SL y costes explícitos, usando `order_calc_profit`. Recalcular también la exposición agregada a partir de todas las posiciones identificadas y su riesgo inicial persistido.
6. Ante exceso: registrar cálculo, cuenta/moneda sin publicar identificadores sensibles, tickets, cotización, fill, SL/TP, especificaciones, respuesta MT5 y error; bloquear entradas que aumenten exposición y alertar. Reducir o cerrar solo mediante una política de emergencia aprobada expresamente. No ejecutar cierre automático por este diseño.
7. Seguir supervisando la posición abierta. La confirmación de SL/TP del bróker es la protección inicial; Break Even/Trailing requieren que el supervisor local siga activo.

### Netting, hedging y fills múltiples

Antes del primer trade DEMO, determinar `account_info().margin_mode`. En hedging, reconciliar por símbolo, magic, dirección, ticket/identificador y orden/deal; si aparecen varias candidatas, bloquear. En netting/exchange, no atribuir una posición neta solo por símbolo: exigir que no hubiera exposición previa (incluidas órdenes pendientes) y reconstruir los deals de la orden para enlazarlos con el `position identifier`. Cualquier mezcla con exposición externa o identidad ambigua queda en estado incierto y bloqueada. Los fills parciales se suman por deal sin volver a enviar una entrada.

## Persistencia, alertas y recuperación

Estado persistente mínimo del ensayo DEMO: versión de esquema; intento reservado/consumido; estado de reconciliación; identificador de señal; símbolo y lado; cuenta/servidor autorizados en forma no divulgada en logs; magic; request y SL/TP; ticket de orden/deal/posición; fills parciales; volumen promedio; riesgo previsto y efectivo; moneda; snapshots de equity/margen/especificaciones; respuesta del bróker; protecciones confirmadas; excesos y alertas; eventos BE/Trailing/cierre. Escribir de forma atómica y conservar el bloqueo al reiniciar.

Al arrancar, verificar identidad DEMO autorizada, reconciliar estado persistente con posiciones, órdenes y deals. Una consulta fallida, historial parcial, posición abierta sin riesgo inicial/protección verificable o intento anterior sin resolución bloquea nuevas entradas. Nunca limpiar el estado para habilitar otro envío.

Alertar ante ejecución ambigua, consulta crítica fallida, protección ausente/diferente, exceso de riesgo, divergencia de posición/volumen y cierre no confirmado. No incluir login completo, contraseña ni credenciales en logs.

## Integración futura propuesta

- `order_manager.py`: conservar los guardas actuales. Sustituir solo el cálculo preventivo de `calculate_volume()` por la decisión adversa; en `send_order()` recoger especificaciones/cuenta frescas, costes declarados, límites agregados y presupuestos por símbolo, validar margen y `order_check`, y llamar al reconciliador después de cada respuesta terminal. Bloquear si la decisión no es aceptada.
- `trade_manager.py`: persistir el riesgo inicial real reconciliado y consumir el resultado `risk_excess`/`protection_unconfirmed`; mantener Break Even y Trailing, sin alterar sus reglas. No cerrar automáticamente sin política explícitamente autorizada.
- `config.py`: añadir únicamente parámetros DEMO explícitos para slippage de entrada/SL, costes estimados y moneda/fuente, activados solo bajo modo DEMO. No modificar señales ni valores de riesgo existentes.
- Estado DEMO: extender de forma compatible el registro persistente del ensayo/bloqueo y el estado de riesgo; escritura atómica, esquema versionado y reconciliación al reiniciar.
- Pruebas: añadir tests unitarios del `order_manager` con MetaTrader5 mockeado para límites, persistencia y no reintento. No usar terminal/cuenta real para pruebas unitarias.

## Puerta para una primera operación DEMO

Antes de autorizar un envío: mocks aprobados; costes y presupuestos documentados por símbolo; identidad DEMO/servidor y modalidad de cuenta verificados; cero posiciones/órdenes/intentos sin reconciliar; sizing y riesgo agregado aceptables; `order_check` aprobado; SL/TP aceptables para bróker; estado persistente atómico y alertas probadas; supervisor de posición listo. En el primer ensayo, bloquear nuevas entradas permanentemente tras el intento, tanto si fue rechazado como si quedó incierto o ejecutado. Cualquier fill incierto o sin protección requiere reconciliación e intervención según el procedimiento autorizado, nunca un nuevo envío automático.

## Alcance realizado en Tarea 35

`backtesting/mt5_risk_contract.py` es una especificación ejecutable con API inyectada. No importa el paquete MetaTrader5, no conecta al terminal y no contiene `order_send`, modificación ni cierre. Las pruebas de Tarea 35 usaron exclusivamente `FakeMT5`.

## Estado después de Tarea 36

La integración queda instalada en `conservative_risk.py`, `order_manager.py`, `trade_manager.py`, `main.py` y `config.py`, con `ENABLE_CONSERVATIVE_RISK=False`, `TRADING_MODE="signals"` y `ALLOW_REAL_TRADING=False`. No se ejecutó el bot ni se llamó a MT5.

El activador exige DEMO y pasa por la validación existente de identidad/servidor. Los mapas de slippage y costes están vacíos a propósito: al activar la protección, cada símbolo debe tener supuestos y costes explícitos; si faltan, el sizing rechaza y persiste un bloqueo en `conservative_risk_state.json` y su latch `.locked`. Los errores de fill/post-fill y estados contradictorios también bloquean. No se borra ese bloqueo al reiniciar; existe una rutina DEMO explícita que solo lo levanta con confirmación del operador, consultas válidas de exposición y, cuando hubo envío, historial terminal comprobable.

El adaptador productivo no importa módulos `backtesting` y no contiene llamadas para enviar, modificar o cerrar órdenes. `order_manager` lo invoca solo cuando el flag está activo y el modo es DEMO. Ante falta de SL/TP no ejecuta el cierre de emergencia existente; registra el bloqueo y devuelve la posición para que siga la supervisión local. Break Even y Trailing no se modificaron.
