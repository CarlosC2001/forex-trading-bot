# Tarea 43 — preparación de una futura prueba DEMO

Fecha: 2026-11-17 UTC

## Estado seguro

Esta entrega no consultó MT5, no ejecutó `main.py` ni envió órdenes. Valores de configuración conservados:

- `TRADING_MODE = "signals"`
- `ALLOW_REAL_TRADING = False`
- `ENABLE_CONSERVATIVE_RISK = False`
- Riesgo por operación 0,25 %, riesgo agregado 1 %, máximo general 3 posiciones y pérdida diaria 1 %.
- La prueba DEMO conserva el límite de una posición simultánea y el latch persistente de un único intento. No se borró ni modificó su estado.

El capital de USD 1.000 es una referencia de investigación; no se configuró como equity ni se cambiaron fondos. El sizing en ejecución sigue acotado al equity real leído de MT5.

## Configuración preparada

En `config.py`, EURUSD queda con supuestos de investigación de 5 puntos adversos en la entrada y otros 5 puntos en la ejecución del SL. No son límites máximos garantizados de slippage.

`CONSERVATIVE_RISK_EXECUTION_COSTS` sigue vacío. Por tanto, incluso si alguien habilitara accidentalmente la bandera, el flujo rechazaría la entrada por costes explícitos incompletos y activaría el bloqueo persistente; no hay retorno al sizing anterior.

Una futura entrada solo podrá dimensionarse cuando el mapa del símbolo incluya todos estos datos en la moneda de cuenta:

- Comisión de entrada y salida por lote.
- Fees adicionales de entrada y salida por lote.
- Reserva positiva de swap por lote, en USD, que cubra el peor caso entre BUY/SELL y el horizonte previsto.
- Número de rollovers cubiertos, fuente y timestamp UTC consciente de zona horaria, con antigüedad máxima de 24 horas.

El spread se calcula desde Bid/Ask y no se vuelve a sumar como comisión. La comisión Standard de EURUSD figura como USD 0 por lote y lado en la tarifa publicada por IC Markets; la ficha de la cuenta del usuario confirma Standard/USD. [Tarifas IC Markets](https://www.ic.com/en/trading-pricing/spreads/). Eso no verifica posibles fees adicionales aplicables a esta cuenta: el contrato exige importes explícitos y rechaza los desconocidos. Las condiciones del bróker indican que comisiones, fees y otros cargos aplicables se divulgan en el servicio electrónico o el sitio. [Términos de IC Markets Global](https://cdn.icmarkets.com/uploads/FSA/IC%20Markets%20Terms%20%26%20Condition%20FSA.pdf).

## Política de swap

Una posición puede seguir abierta durante el rollover. No se presupone swap cero ni que SL/TP se activen antes del rollover. Antes de habilitar entradas se necesitará una reserva monetaria por lote en USD, calculada con las tasas vigentes de ambos sentidos y un horizonte explícito que incluya el rollover triple aplicable. Los swaps y sus tasas pueden variar; IC Markets remite a las tasas vigentes en la especificación del instrumento de MT4/MT5. [Tasas swap de IC Markets](https://www.ic.com/en/trading-pricing/swap-rates/).

Si no se dispone de una reserva verificable, si su timestamp está ausente/futuro/vencido o si el horizonte no cubre la posible duración, la entrada se rechaza. No se fuerza el cierre de una posición por este motivo sin autorización. Política propuesta: si una posición alcanza el horizonte reservado, bloquear nuevas entradas, alertar y mantener la supervisión local; la decisión de cierre requiere autorización. El código actual valida reserva, moneda, horizonte declarado, fuente y frescura, pero todavía no cuenta rollovers ni alerta al superar el horizonte. Ese seguimiento debe implementarse y probarse antes de habilitar DEMO, salvo que el horizonte reservado pueda cubrir de forma justificable toda la duración posible. El presupuesto no garantiza costes fijos si el bróker cambia sus tasas.

## Viabilidad de capital

- Con el equity previamente observado de USD 115,05, el presupuesto por operación es USD 0,287625; las tres distancias de SL ya examinadas superaban ese presupuesto al lote mínimo bajo los buffers de 5+5 puntos.
- Con USD 1.000 de referencia, el presupuesto sería USD 2,50. El análisis anterior encontró viables individualmente los 110 SL históricos bajo sus supuestos de costes de entonces. Esta tarea no repitió ese estudio y no puede afirmar que continúen siendo viables tras añadir fees y la reserva de swap ahora obligatorios.
- Los costes incompletos impiden validar la viabilidad definitiva con cualquiera de los dos capitales.

## Comportamiento de seguridad

- Coste, fee o reserva de swap desconocidos: rechazo previo a `order_send`, bloqueo persistente; nunca se usa el cálculo legado.
- Equity insuficiente para el volumen mínimo: rechazo previo a `order_send`; no se eleva el lote y no se consume el intento que debe llegar al bróker.
- Fill completo/parcial/incierto: permanece el flujo existente de reconciliación. Un fill incompleto o incierto no se reintenta; se conserva el latch y se bloquean nuevas entradas.
- SL/TP y riesgo posterior al fill: el flujo existente comprueba protecciones y riesgo efectivo, guarda la evidencia y bloquea nuevas entradas cuando no puede reconciliar.
- El latch persistente de intento único DEMO permanece sin cambios; tras el primer envío no se habilitan nuevos intentos aunque cierre la operación.

## Pruebas dirigidas

Se ejecutaron 9 pruebas con mocks sobre el flujo integrado: fee adicional desconocido con comisión Standard explícita en cero, reserva swap desconocida o vencida, equity insuficiente, fill y persistencia de riesgo, fill parcial, respuesta incierta sin reintento, modo signals sin envío y ausencia de configuración económica. Resultado: 9 aprobadas. Los mocks no se conectan a MT5.

## Bloqueos antes de cualquier activación DEMO

1. Verificar y registrar los fees adicionales aplicables o confirmar documentalmente que no existen para este instrumento/cuenta.
2. Obtener las tasas swap EURUSD vigentes y definir una reserva por lote que cubra un horizonte compatible con la duración posible de la estrategia.
3. Evaluar de nuevo la viabilidad de los SL con esa comisión, fees y reserva; no usar USD 1.000 para sobreescribir el equity de la cuenta.
4. Implementar o verificar el seguimiento de rollovers y la alerta al exceder el horizonte reservado.
5. Solo tras resolver esos puntos, preparar una autorización separada para habilitar la protección y la prueba de intento único. Esta tarea no habilita trading.
