# Forex Bot — backtest continuo EURUSD septiembre–octubre 2026

> Simulación hipotética de investigación; no representa resultados de cuenta ni costes históricos verificados.

## Datos y brecha

- M15: 4704 velas cargadas, con warmup; 4224 dentro del intervalo Sep–Oct.
- Ticks Bid/Ask: 3,038,707; 2026-09-01T00:00:00.363000+00:00 a 2026-10-30T23:56:57.923000+00:00 UTC.
- La cobertura M15–ticks de origen verificó 4.222 velas completas, sin discrepancias OHLC; el origen no informa ticks desordenados ni cotizaciones inválidas.
- La brecha crítica intradía del 28-Oct duró 1.385,232 s. Último tick: Bid 1,11260 / Ask 1,11285; primero después: Bid 1,11272 / Ask 1,11289.
- Velas afectadas: 00:30 UTC O/H/L/C 1,11266 / 1,11266 / 1,11252 / 1,11260; 00:45 UTC 1,11272 / 1,11291 / 1,11259 / 1,11259.
- Causa del hueco: no determinada. Las comprobaciones disponibles no muestran evidencia de pérdida por procesamiento local.
- El hueco se registró como crítico. Ningún escenario tenía una posición abierta allí; no hubo señal que caducara durante ese intervalo. Se prosiguió con datos frescos y no se rellenaron precios.
- Los fines de semana se clasificaron como cierres/reaperturas esperados cuando no faltaba un intervalo M15 completo negociable.

## Resultado acumulado

| Slippage por lado | Cerradas (W/L) | Ganancia bruta | Pérdida bruta | Neto hipotético | PF neto | Expectativa | Acierto | DD balance/equity | Net R |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 pt | 56 (27/29) | $676.49 | $-705.45 | $-40.10 | 0.943 | $-0.72/trade | 48.2% | $154.77 / $190.02 | -1.58 R |
| 1 pt | 56 (28/28) | $788.66 | $-721.16 | $56.36 | 1.078 | $1.01/trade | 50.0% | $124.40 / $164.67 | 2.21 R |
| 2 pt | 56 (26/30) | $760.11 | $-760.48 | $-11.51 | 0.985 | $-0.21/trade | 46.4% | $163.18 / $197.62 | -0.37 R |
| 5 pt | 55 (21/34) | $673.76 | $-856.26 | $-193.40 | 0.775 | $-3.52/trade | 38.2% | $244.43 / $291.47 | -7.62 R |

## Cierres por mes

| Slippage | Mes | Cerradas (W/L) | Ganancia bruta | Pérdida bruta | Neto | PF neto | Expectativa/trade |
|---:|---|---:|---:|---:|---:|---:|---:|
| 0 pt | 2026-09 | 29 (14/15) | $277.46 | $-369.73 | $-99.52 | 0.731 | $-3.43 |
| 0 pt | 2026-10 | 27 (13/14) | $399.03 | $-335.72 | $59.42 | 1.176 | $2.20 |
| 1 pt | 2026-09 | 29 (14/15) | $346.33 | $-379.15 | $-40.07 | 0.894 | $-1.38 |
| 1 pt | 2026-10 | 27 (14/13) | $442.33 | $-342.01 | $96.43 | 1.280 | $3.57 |
| 2 pt | 2026-09 | 29 (12/17) | $333.19 | $-414.12 | $-88.18 | 0.787 | $-3.04 |
| 2 pt | 2026-10 | 27 (14/13) | $426.92 | $-346.36 | $76.67 | 1.219 | $2.84 |
| 5 pt | 2026-09 | 29 (10/19) | $324.35 | $-445.06 | $-126.91 | 0.715 | $-4.38 |
| 5 pt | 2026-10 | 26 (11/15) | $349.41 | $-411.20 | $-66.49 | 0.840 | $-2.56 |

## Dirección, salidas y gestión

| Slippage | BUY: n / neto / PF | SELL: n / neto / PF | SL inicial | SL dinámico | TP | BE eventos | Trailing eventos |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 pt | 33 / $-74.07 / 0.838 | 23 / $33.97 / 1.135 | 27 | 19 | 10 | 29 | 32 |
| 1 pt | 33 / $-15.22 / 0.968 | 23 / $71.58 / 1.281 | 27 | 16 | 13 | 29 | 34 |
| 2 pt | 33 / $-36.31 / 0.924 | 23 / $24.80 / 1.086 | 28 | 15 | 13 | 28 | 30 |
| 5 pt | 32 / $-103.19 / 0.794 | 23 / $-90.21 / 0.748 | 28 | 14 | 13 | 27 | 23 |

## Drawdown mensual y riesgo tras slippage

| Slippage | Sep DD balance/equity | Oct DD balance/equity | Overshoot riesgo: operaciones | Máximo por operación |
|---:|---:|---:|---:|---:|
| 0 pt | $123.51 / $158.36 | $88.08 / $102.93 | 0 / 56 | $0.00 |
| 1 pt | $124.40 / $164.67 | $94.08 / $110.14 | 24 / 56 | $0.62 |
| 2 pt | $163.18 / $197.34 | $96.51 / $112.43 | 36 / 56 | $1.31 |
| 5 pt | $186.26 / $219.58 | $116.48 / $135.96 | 51 / 55 | $3.43 |

## Semanas

Las métricas por semana UTC se agrupan por fecha de cierre y están en `scenario_comparison.json` (`by_exit_iso_week_utc`). Semanas con mejor/peor neto por escenario:
- 0 pt: mejor 2026-W41 (6 cierres, $64.52); peor 2026-W37 (9 cierres, $-51.80).
- 1 pt: mejor 2026-W40 (11 cierres, $72.90); peor 2026-W37 (9 cierres, $-28.20).
- 2 pt: mejor 2026-W40 (11 cierres, $65.96); peor 2026-W39 (4 cierres, $-58.58).
- 5 pt: mejor 2026-W41 (6 cierres, $42.12); peor 2026-W39 (4 cierres, $-63.02).

## Continuidad y supuestos

- Los cuatro escenarios llegaron al último tick negociable disponible (30-Oct 23:56:57.923 UTC); no hubo posiciones abiertas al final ni liquidaciones artificiales. P/L flotante final: $0.
- Los escenarios 0/1/2 pt conservaron una posición SELL abierta al cierre de septiembre (0,23 lotes, BE y trailing activos). Cerró en el primer tick del 1-Oct mediante SL dinámico; netos hipotéticos: $13,93 / $13,47 / $13,01. El escenario 5 pt no tenía posición abierta al límite mensual.
- Las cifras de septiembre de la corrida continua coinciden con la línea base: 29 cierres y diferencias de neto $0 en cada escenario; el equity y número de posiciones al límite también coinciden.
- Balance inicial sintético: $10.000. Riesgo configurado: 0,25% por entrada, agregado 1%, máximo 3 posiciones y pérdida diaria 1%; configuración y hashes de estrategia/protecciones coinciden con la línea base.
- Precio EURUSD USD: movimiento × volumen × contrato de 100.000. Margen 1% hipotético. Swap, rollover 21:00 UTC y triple miércoles hipotéticos basados en snapshot actual. Comisión y fee asumidos cero, no verificados. Bid/Ask históricos forman el spread; slippage adverso 0/1/2/5 pt por lado.
- El riesgo efectivo puede superar el presupuesto tras aplicar slippage después de calcular el lote. El máximo observado creció hasta $3,43 con 5 pt.
- Sensibilidad alta y resultados no monotónicos entre escenarios; dos meses y una sola muestra EURUSD no permiten afirmar robustez ni seleccionar slippage óptimo. La diferencia descriptiva BUY/SELL y el comportamiento de salidas dinámicas justifican hipótesis para una evaluación fuera de muestra más larga, sin cambios de estrategia por ahora.

## Artefactos

- `manifest.json`: hashes, rango, procedencia y estados de los cuatro escenarios.
- `assumptions.json`: supuestos monetarios y modelo de brechas.
- `data_gap_assessment.json`: cobertura, ticks, cotizaciones, gaps y OHLC.
- `september_continuity_comparison.json`: comparación con la referencia de septiembre.
- Cada carpeta `slippage_*`: señales, operaciones, skips, eventos SL, curvas, posiciones y resumen del escenario.
- `validation.json`: invariantes de estrategia y seguridad. No se conectó a MT5, no se ejecutó `main.py` y no se enviaron órdenes.
