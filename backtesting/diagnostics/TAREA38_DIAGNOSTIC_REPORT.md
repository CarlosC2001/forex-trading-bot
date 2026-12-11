# Tarea 38 — Desfase MT5 y validación monetaria

**Fecha:** 2026-11-17 UTC.  
**Entorno:** Python 3.10.11 en Windows; procesos auxiliares limitados a 90 s y 512 MiB.

## Conclusión horaria

La referencia UTC independiente (`clock__curr_time`) y `datetime.now(timezone.utc)` de Windows concordaron dentro de aproximadamente 1,1–2,2 s en las comprobaciones pareadas. No hay evidencia de que el reloj de Windows estuviera atrasado dos horas durante esta sesión.

En tres lecturas sucesivas de EURUSD, y tres de GBPUSD, `time_msc` original avanzó y quedó cerca de **UTC + 7.200 s**. Los seis Bid/Ask eran positivos y coherentes, cambiaron durante el muestreo y ambos símbolos mostraron el mismo desplazamiento. `symbol_info.time` coincidió con `tick.time` al segundo; `symbol_info.time_msc` no está disponible en el objeto Python.

| Símbolo | Muestra | Delta `tick.time_msc` − reloj Windows | Offset inferido | Edad residual tras restar 2 h |
|---|---:|---:|---:|---:|
| EURUSD | 1 | +7.193,934 s | +2 h | 6,066 s |
| EURUSD | 2 | +7.198,752 s | +2 h | 1,248 s |
| EURUSD | 3 | +7.198,729 s | +2 h | 1,271 s |
| GBPUSD | 1 | +7.198,361 s | +2 h | 1,639 s |
| GBPUSD | 2 | +7.198,745 s | +2 h | 1,255 s |
| GBPUSD | 3 | +7.198,735 s | +2 h | 1,265 s |

Los timestamps originales se conservaron en `t38_clock_20261117T211329Z/clock_probe.json`. El último tick EURUSD de la valoración también presentó +7.197,590 s; su hora efectiva, tras restar únicamente el offset vivo confirmado de este servidor, fue **2026-11-17 21:21:18.361 UTC**, con edad estimada de 1,621 s en la lectura. Bid/Ask eran 1,10044 / 1,10052, spread de 8 puntos.

Esto confirma para la sesión actual un desplazamiento estable de +2 h en los timestamps vivos de ICMarketsSC-Demo, no en el reloj Windows. El +7.197,56 s de Tarea 37 concuerda con este patrón. La calibración de `mt5_data.py` infiere offsets enteros de ticks recientes y acepta +2/+3 h solo para `ICMarketsSC-Demo`; su criterio de antigüedad también se satisfizo en las muestras. Puede reutilizarse para el timestamp vivo EURUSD después de esta comprobación. Esto no valida aplicar +2 h a otros símbolos o a históricos, que no fueron transformados.

## Valoración MT5 y contrato conservador

La valoración utilizó el equity DEMO observado de **115,05 USD**, no el balance sintético del backtester. El presupuesto nominal de 0,25 % fue 0,287625 USD. Para aislar la mecánica se usó un SL hipotético a 5 puntos del lado ejecutable opuesto; no corresponde al SL de la estrategia ni a una orden. El spread Bid/Ask ya estaba incluido en las patas de precio y no se volvió a sumar.

| Slippage supuesto en entrada y SL | Pérdida MT5 por 0,01 lote, BUY y SELL | Volumen del contrato por dirección | Riesgo bruto del volumen calculado | Margen calculado del volumen |
|---:|---:|---:|---:|---:|
| 0 puntos | 0,13 USD | 0,02 | 0,26 USD | 22,01 USD BUY / 22,01 USD SELL |
| 1 punto | 0,15 USD | 0,01 | 0,15 USD | 11,01 USD BUY / 11,00 USD SELL |
| 2 puntos | 0,17 USD | 0,01 | 0,17 USD | 11,01 USD BUY / 11,00 USD SELL |
| 5 puntos | 0,23 USD | 0,01 | 0,23 USD | 11,01 USD BUY / 11,00 USD SELL |

`order_calc_profit()` para 1,00 lote dio pérdidas de 13, 15, 17 y 23 USD respectivamente, en BUY y SELL. En los ocho casos, el riesgo del contrato coincidió con la pérdida bruta directa de MT5 dentro de 0,01 USD; el margen del contrato coincidió con el máximo calculado por MT5 en la cotización y el fill adverso. Los lotes calculados respetaron el mínimo/paso de 0,01; el margen estimado quedó por debajo de los 115,05 USD libres observados.

Con un SL hipotético de 1.000 puntos, el contrato rechazó BUY y SELL para 0, 1, 2 y 5 puntos de slippage por `minimum_volume_exceeds_risk_budget`. Sin coste explícito, el contrato también rechazó con `explicit_cost_configuration_required`.

Los ceros históricos de comisión y fee se usaron solo como escenario de comparación del contrato; **no** se copiaron a configuración ni se trataron como una tarifa futura. Los mapas de producción siguen vacíos. El cálculo inicial no incluye swap/carry. La valoración de margen MT5 es la estimación de la operación en el mercado actual; la API no descuenta posiciones abiertas ni órdenes pendientes, que no se consultaron en esta tarea. [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [order_calc_margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [propiedades de símbolos](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants).

## Bloqueo concreto en producción

La calibración ya existe en `mt5_data.py`, pero el flujo de órdenes no la usa: [order_manager.py](../../order_manager.py#L1369) compara `datetime.now(UTC)` directamente con `tick.time_msc` y rechaza si la edad es menor de −5 s. Con el offset observado, la edad bruta sería aproximadamente −7.198 s y la entrada DEMO se bloquearía como cotización desactualizada. Hace falta un cambio puntual futuro para validar y normalizar el timestamp vivo usando el servidor autorizado y el offset residual reciente, preservando los límites y bloqueando offsets inesperados. No se implementó en esta tarea.

También faltan tarifas actuales verificadas de comisión/fee por lote y un tratamiento explícito del swap/carry. Por ello, aunque las funciones de valoración y el sizing coincidieron bajo el escenario histórico de costes observados, **la protección no debe activarse en DEMO todavía**.

## Seguridad y registros

Se mantuvieron `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. No se ejecutó `main.py`, no se enviaron órdenes, no se consultaron ni modificaron posiciones y no se tocó el estado persistente. Los precios y balances usados fueron lecturas DEMO; las distancias SL fueron únicamente hipotéticas.

La sonda de reloj terminó en 2,69 s y 27,3 MB; la valoración final, en 0,62 s y 22,4 MB. Ambas quedaron bajo los límites. Una valoración previa se descartó porque el auxiliar calculó los precios con aritmética flotante y añadió un punto en algunos redondeos; la ejecución final usa `Decimal` y valida igualdad con los precios devueltos por `conservative_risk.py`. Esa pasada descartada tampoco envió órdenes.

Artefactos principales:

- `t38_clock_20261117T211329Z/clock_probe.json` y `clock_stages.jsonl` — seis muestras, timestamps originales y registros de etapa.
- `t38_money_20261117T212119Z/monetary_probe.json` y `stages.jsonl` — cotización validada, cálculos MT5 y comparación con el contrato.
