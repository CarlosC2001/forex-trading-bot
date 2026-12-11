# Línea base hipotética EURUSD — septiembre de 2026

**No es una rentabilidad histórica verificada.** Replay local de la estrategia y gestión actuales, con balance sintético de $10.000. Usó velas M15 cerradas del 1–30 sep 2026 y ticks Bid/Ask reales de ICMarketsSC-Demo. El warmup fue del 25–31 ago. No se ejecutó `main.py` ni se enviaron órdenes. `TRADING_MODE="signals"`; `ALLOW_REAL_TRADING=False`.

## Cobertura y fidelidad

- 2.112 velas M15 de septiembre y 1.480.165 ticks; las validaciones UTC, cronología, Bid/Ask y OHLC–ticks quedaron aprobadas. Sin barras ni ticks sintéticos.
- Las señales se calcularon una sola vez (50: 30 BUY y 20 SELL) y se reutilizaron en los cuatro escenarios. Todos conservaron M15, SL/TP, Break Even, Trailing y límites de riesgo; los hashes de estrategia, indicadores, configuración y protección coinciden con la línea base congelada.
- Lote: cotización previa al envío (Ask BUY/Bid SELL), riesgo 0,25%, redondeo hacia abajo al paso; después se aplicó slippage adverso y se midió riesgo monetario post-fill. Las entradas que excedieron el objetivo se conservaron y registraron, como ocurriría tras un fill; no se escondió el exceso.
- Entrada BUY al Ask, SELL al Bid; salida BUY al Bid, SELL al Ask. El spread ya está en las cotizaciones y no se restó otra vez. No se forzó liquidación al final del periodo.

## Escenarios (P/L de operaciones cerradas)

| Slippage por lado | Señales | Entradas | Cerradas / abiertas | W–L | Acierto | Neto cerrado | PF | Esperanza | Media ganadora / pérdida | DD equity máx. | R neto | SL / TP | BE / trailing (eventos) | Riesgo sobre objetivo |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0 pt | 50 | 30 | 29 / 1 | 14–15 | 48.3% | -$99.52 | 0.731 | -$3.43 | $19.30 / −$24.65 | $158.36 | -4.130 | 25 / 4 | 15 / 13 | 0 ($0.00) |
| 1 pt | 50 | 30 | 29 / 1 | 14–15 | 48.3% | -$40.07 | 0.894 | -$1.38 | $24.22 / −$25.28 | $164.67 | -1.710 | 23 / 6 | 15 / 14 | 12 ($3.48) |
| 2 pt | 50 | 30 | 29 / 1 | 12–17 | 41.4% | -$88.18 | 0.787 | -$3.04 | $27.18 / −$24.38 | $197.34 | -3.658 | 23 / 6 | 14 / 12 | 19 ($10.27) |
| 5 pt | 50 | 29 | 29 / 0 | 10–19 | 34.5% | -$126.91 | 0.715 | -$4.38 | $31.86 / −$23.45 | $219.58 | -5.129 | 23 / 6 | 13 / 9 | 28 ($38.18) |

La media de pérdida se expresa como magnitud. PF, expectativa y neto usan P/L neto por operación cerrada. Las filas de 0–2 puntos dejan una operación SELL abierta al último tick (23:58:58.950 UTC del 30 sep); su P/L flotante hipotético a ese mark fue +$24.51, +$24.28 y +$24.05, respectivamente. Los cambios de equity al corte fueron aproximadamente −$75.01, −$15.79 y −$64.13 frente al balance inicial. A 5 puntos no quedó ninguna abierta y la equity final fue $9,873.09. No son cierres ejecutables ni se añaden esos flotantes al P/L cerrado de la tabla.

### BUY frente a SELL

| Slippage | BUY (n; neto; PF) | SELL (n; neto; PF) |
|---:|---:|---:|
| 0 pt | 17; -$78.74; 0.644 | 12; -$20.78; 0.860 |
| 1 pt | 17; -$11.31; 0.950 | 12; -$28.76; 0.811 |
| 2 pt | 17; -$21.65; 0.907 | 12; -$66.53; 0.634 |
| 5 pt | 16; -$56.59; 0.772 | 13; -$70.32; 0.643 |

### Semana UTC (semana ISO)

N = operaciones cerradas; el neto se agrupa por semana de cierre. La cuenta de señales es idéntica para cada escenario.

| Semana | Señales | Slippage 0: N / neto | 1: N / neto | 2: N / neto | 5: N / neto |
|---|---:|---:|---:|---:|---:|
| 2026-W36 | 11 | 6 / -$4.65 | 6 / -$8.85 | 6 / -$11.09 | 6 / -$25.84 |
| 2026-W37 | 15 | 9 / -$51.80 | 9 / -$28.20 | 9 / -$34.96 | 9 / -$55.79 |
| 2026-W38 | 14 | 6 / -$22.78 | 6 / -$26.72 | 6 / -$29.91 | 5 / -$40.57 |
| 2026-W39 | 5 | 4 / -$22.57 | 4 / -$24.70 | 4 / -$58.58 | 4 / -$63.02 |
| 2026-W40 | 5 | 4 / $2.28 | 4 / $48.40 | 4 / $46.36 | 5 / $58.31 |

El tramo negativo se concentra en W37 y W39 en los cuatro escenarios. W40 queda positivo, pero reúne solo 4–5 cierres por escenario. Tamaños de grupo pequeños: no sirven para inferir estabilidad.

### Break Even, Trailing y devolución de flotante

| Slippage | Cerraron después de haber visto flotante positivo | Devolvieron parte del máximo flotante positivo |
|---:|---:|---:|
| 0 pt | 15 | 25 ($744.26 suma hipotética) |
| 1 pt | 14 | 28 ($684.51 suma hipotética) |
| 2 pt | 16 | 28 ($722.43 suma hipotética) |
| 5 pt | 17 | 27 ($737.38 suma hipotética) |

Los eventos BE/Trailing de la tabla principal son modificaciones del stop, no número de operaciones. La “devolución” compara máximo flotante neto modelado (Bid para BUY / Ask para SELL) con P/L final; por sí sola no demuestra un defecto del gestor.

## Supuestos monetarios y costes

- EURUSD en cuenta USD: cambio de precio × volumen × tamaño de contrato. Tamaño de contrato 100.000; mínimo/paso 0,01 lote; point/tick size 0,00001, tomados del snapshot actual (16 nov 2026) y no verificados para septiembre.
- Margen: 1% del nominal (equivalente supuesto a 100:1), no términos históricos verificados. Balance de inicio $10.000 sintético.
- Comisión y fee: $0 en el escenario. El ledger EURUSD de septiembre tampoco registra comisión ni fee, pero la tarifa histórica completa no se pudo probar.
- Swap: snapshot actual (-8,239 puntos BUY; +1,521 SELL), con rollover supuesto a 21:00 UTC y triple miércoles. No son costes históricos verificados; el neto de los cierres incluye el swap hipotético: 0 pt -$7.25, 1 pt -$7.25, 2 pt -$7.25, 5 pt -$6.20.
- Slippage: 0/1/2/5 puntos adversos tanto al entrar como al salir. Son escenarios de sensibilidad, no fills históricos medidos.

## Comparación con operaciones conciliadas del bróker

El ledger tiene 29 posiciones EURUSD abiertas y cerradas dentro de septiembre: resultado neto −$13.05 (bruto −$13.07; swap +$0.02; comisión/fee $0), 12 BUY y 17 SELL; cierres: 22 SL, 3 TP y 4 CLIENT. Otros 30 cierres ocurrieron en septiembre al contar también posiciones abiertas antes del mes. 27 de las 29 posiciones conciliaron con `trades.csv`; 2 no. Cuatro posiciones tienen magic mezclado 0/123456.

| Semana de cierre UTC | N histórico | Neto histórico |
|---|---:|---:|
| 2026-W36 | 7 | -$3.21 |
| 2026-W37 | 15 | -$7.59 |
| 2026-W38 | 5 | -$2.81 |
| 2026-W40 | 2 | $0.56 |

La simulación produce 29 cierres por escenario, más una posición abierta en los tres primeros escenarios. La coincidencia de conteo no implica que sean las mismas entradas. El ledger no conserva de forma completa la configuración de estrategia que estaba activa; el magic mezclado y las 2 posiciones sin CSV impiden atribuir las diferencias a una causa concreta.

### Replay previo del 8 de septiembre conservado

| Slippage | Replay anterior neto (n; lotes) | Replay actualizado neto (n; lotes) | Diferencia de neto |
|---:|---:|---:|---:|
| 0 pt | -$8.13 (2; 1.23) | -$8.13 (2; 1.23) | $0.00 |
| 1 pt | $18.92 (2; 1.20) | $19.77 (2; 1.23) | $0.85 |
| 2 pt | $15.73 (2; 1.17) | $17.31 (2; 1.23) | $1.58 |
| 5 pt | $7.47 (2; 1.09) | $9.93 (2; 1.23) | $2.46 |

Los artefactos anteriores permanecen intactos. Con 0 puntos los resultados coinciden; a 1/2/5 puntos cambia volumen/riesgo del replay antiguo frente al cálculo pre-fill corregido, y el P/L de dos operaciones varía. Esta comparación es acotada al 8 sep, no un emparejamiento de trades ni una calibración.

## Lectura y siguiente investigación

El resultado cerrado es negativo en los cuatro escenarios, PF < 1, y empeora a 5 puntos. Las pérdidas se concentran en W37/W39; SELL es el lado más débil en escenarios 1–5 puntos, mientras BUY domina la pérdida en escenario 0. La mayoría de cierres son SL, y muchas operaciones devolvieron parte de un máximo flotante positivo.

Para la siguiente evaluación, investigar primero la robustez por dirección/semana junto con las salidas (BE/Trailing y giveback) usando periodos fuera de muestra más largos y costes verificados. Mantener congelada la estrategia para esa línea base: un mes y estos supuestos no justifican cambiar indicadores o parámetros.

## Limitaciones de integridad del proceso

Una ejecución anterior fue interrumpida después de guardar solo el escenario 0; quedó como carpeta `.partial` y no se usó. La corrida completa posterior guardó los cuatro escenarios. Se corrigió el agregador histórico después de detectar un retorno mal ubicado; la comparación se reconstruyó desde los resultados guardados sin repetir el replay. La carpeta final marca esta reparación en `manifest.json` y `validation.json`.
