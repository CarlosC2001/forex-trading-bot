# Validación fuera de muestra — EURUSD, noviembre de 2026

**Periodo:** 2026-11-01 00:00 UTC–2026-11-14 00:00 UTC, final exclusivo. Simulación hipotética; no representa rentabilidad real ni predice resultados futuros.

## Diseño congelado

A = SL/TP + BE + Trailing; B = SL/TP; C = SL/TP + BE; D = SL/TP + Trailing. Slippage adverso: 0/1/2/5 puntos por lado. Capital sintético: $10.000 por variante al inicio del periodo, sin posiciones previas. Los datos anteriores se usaron solo para warmup M15; la evaluación de septiembre–octubre queda fuera de las métricas de noviembre.

Riesgo por entrada 0,25%; agregado 1%; máximo 3 posiciones; pérdida diaria 1%. Costes, spread, swaps, comisión/fee y margen conservan los supuestos del baseline precedente; las condiciones históricas no están todas verificadas.

## Integridad de datos

Ticks: 756,533; M15 total con warmup: 5,664; warmup previo a noviembre: 4,704; velas Bid reconstruidas: 958; discrepancias OHLC: 0; brechas críticas: 0. No hubo cotizaciones Bid/Ask inválidas ni cruzadas. Se conservaron 22 filas que comparten timestamp en milisegundos (12 timestamps) y 5 filas que repiten timestamp, Bid y Ask exactos; no se deduplicaron. El único intervalo largo clasificado fue la reapertura normal del fin de semana.

## Sistema completo

Neto/PF/expectativa se calculan solo con operaciones cerradas. La columna Cerradas/abiertas/indeterminadas preserva operaciones no cerradas; no hay liquidaciones artificiales.

| Variante | Slip | Estado | Entradas | Cerradas/abiertas/indet. | Gan./perd. | Neto USD | PF | Expect./op. USD | R suma/media | DD equity USD | Entradas nuevas/omitidas vs A |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A_original | 0 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +139.67 | 3.770 | +19.95 | 5.59 / 0.799 | +53.30 | +0 / -0 |
| A_original | 1 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +135.35 | 3.630 | +19.34 | 5.36 / 0.765 | +54.33 | +0 / -0 |
| A_original | 2 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +133.53 | 3.543 | +19.08 | 5.23 / 0.747 | +55.36 | +0 / -0 |
| A_original | 5 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +125.35 | 3.254 | +17.91 | 4.75 / 0.679 | +55.25 | +0 / -0 |
| B_sl_tp_only | 0 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 4/3 | +143.85 | 2.888 | +20.55 | 5.79 / 0.827 | +73.36 | +0 / -0 |
| C_break_even_only | 0 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +124.25 | 3.464 | +17.75 | 5.00 / 0.714 | +74.50 | +0 / -0 |
| D_trailing_only | 0 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +139.67 | 3.770 | +19.95 | 5.59 / 0.799 | +53.30 | +0 / -0 |
| B_sl_tp_only | 1 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 4/3 | +139.99 | 2.800 | +20.00 | 5.57 / 0.796 | +73.64 | +0 / -0 |
| C_break_even_only | 1 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +120.95 | 3.350 | +17.28 | 4.80 / 0.686 | +75.33 | +0 / -0 |
| D_trailing_only | 1 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +135.35 | 3.630 | +19.34 | 5.36 / 0.765 | +54.33 | +0 / -0 |
| B_sl_tp_only | 2 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 4/3 | +136.13 | 2.715 | +19.45 | 5.36 / 0.765 | +73.92 | +0 / -0 |
| C_break_even_only | 2 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +117.37 | 3.235 | +16.77 | 4.60 / 0.657 | +76.16 | +0 / -0 |
| D_trailing_only | 2 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +133.53 | 3.543 | +19.08 | 5.23 / 0.747 | +55.36 | +0 / -0 |
| B_sl_tp_only | 5 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 4/3 | +124.55 | 2.479 | +17.79 | 4.74 / 0.677 | +74.76 | +0 / -0 |
| C_break_even_only | 5 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +107.55 | 2.933 | +15.36 | 4.06 / 0.580 | +77.45 | +0 / -0 |
| D_trailing_only | 5 | complete_to_last_available_tick | 7 | 7 / 0 / 0 | 5/2 | +125.35 | 3.254 | +17.91 | 4.75 / 0.679 | +55.25 | +0 / -0 |

### Dirección, cierres y gestores en el sistema completo

| Variante | Slip | BUY n/neto | SELL n/neto | SL inicial/dinámico/TP | Activ. BE/Trail |
|---|---|---|---|---|---|
| A_original | 0 | 5 / +40.51 | 2 / +99.15 | 2/3/2 | 5/8 |
| A_original | 1 | 5 / +37.29 | 2 / +98.05 | 2/3/2 | 5/8 |
| A_original | 2 | 5 / +36.57 | 2 / +96.95 | 2/3/2 | 5/8 |
| A_original | 5 | 5 / +28.49 | 2 / +96.85 | 2/3/2 | 5/7 |
| B_sl_tp_only | 0 | 5 / +18.29 | 2 / +125.55 | 3/0/4 | 0/0 |
| C_break_even_only | 0 | 5 / +46.29 | 2 / +77.95 | 2/2/3 | 5/0 |
| D_trailing_only | 0 | 5 / +40.51 | 2 / +99.15 | 2/3/2 | 0/8 |
| B_sl_tp_only | 1 | 5 / +15.33 | 2 / +124.65 | 3/0/4 | 0/0 |
| C_break_even_only | 1 | 5 / +43.89 | 2 / +77.05 | 2/2/3 | 5/0 |
| D_trailing_only | 1 | 5 / +37.29 | 2 / +98.05 | 2/3/2 | 0/8 |
| B_sl_tp_only | 2 | 5 / +12.37 | 2 / +123.75 | 3/0/4 | 0/0 |
| C_break_even_only | 2 | 5 / +41.21 | 2 / +76.15 | 2/2/3 | 5/0 |
| D_trailing_only | 2 | 5 / +36.57 | 2 / +96.95 | 2/3/2 | 0/8 |
| B_sl_tp_only | 5 | 5 / +3.49 | 2 / +121.05 | 3/0/4 | 0/0 |
| C_break_even_only | 5 | 5 / +32.89 | 2 / +74.65 | 2/2/3 | 5/0 |
| D_trailing_only | 5 | 5 / +28.49 | 2 / +96.85 | 2/3/2 | 0/7 |

## Salidas emparejadas

Usan los fills y lotes de A para cada slippage; por ello aíslan las reglas de salida. Una posición indeterminada no se suma al neto realizado. MFE/MAE son medias en R hasta cierre o último tick verificable.

| Variante | Slip | Cerradas/abiertas/indet. | Neto USD | PF | Gan./perd. | R media/mediana | MFE/MAE R | Flotante devuelto USD | Activ. BE/Trail | SL ini/din./TP |
|---|---|---|---|---|---|---|---|---|---|---|
| A_original | 0 | 7 / 0 / 0 | +139.67 | 3.770 | 5/2 | 0.799/0.933 | 1.63/0.49 | +141.68 | 5/8 | 2/3/2 |
| B_sl_tp_only | 0 | 7 / 0 / 0 | +143.85 | 2.888 | 4/3 | 0.827/1.889 | 1.66/0.62 | +142.18 | 0/0 | 3/0/4 |
| C_break_even_only | 0 | 7 / 0 / 0 | +124.25 | 3.464 | 5/2 | 0.714/0.108 | 1.65/0.49 | +160.38 | 5/0 | 2/2/3 |
| D_trailing_only | 0 | 7 / 0 / 0 | +139.67 | 3.770 | 5/2 | 0.799/0.933 | 1.63/0.49 | +141.68 | 0/8 | 2/3/2 |
| A_original | 1 | 7 / 0 / 0 | +135.35 | 3.630 | 5/2 | 0.765/0.923 | 1.60/0.49 | +144.07 | 5/8 | 2/3/2 |
| B_sl_tp_only | 1 | 7 / 0 / 0 | +139.99 | 2.800 | 4/3 | 0.796/1.847 | 1.63/0.63 | +144.11 | 0/0 | 3/0/4 |
| C_break_even_only | 1 | 7 / 0 / 0 | +120.95 | 3.350 | 5/2 | 0.686/0.091 | 1.62/0.49 | +161.75 | 5/0 | 2/2/3 |
| D_trailing_only | 1 | 7 / 0 / 0 | +135.35 | 3.630 | 5/2 | 0.765/0.923 | 1.60/0.49 | +144.07 | 0/8 | 2/3/2 |
| A_original | 2 | 7 / 0 / 0 | +133.53 | 3.543 | 5/2 | 0.747/0.894 | 1.57/0.50 | +143.96 | 5/8 | 2/3/2 |
| B_sl_tp_only | 2 | 7 / 0 / 0 | +136.13 | 2.715 | 4/3 | 0.765/1.806 | 1.60/0.63 | +146.04 | 0/0 | 3/0/4 |
| C_break_even_only | 2 | 7 / 0 / 0 | +117.37 | 3.235 | 5/2 | 0.657/0.076 | 1.59/0.50 | +163.40 | 5/0 | 2/2/3 |
| D_trailing_only | 2 | 7 / 0 / 0 | +133.53 | 3.543 | 5/2 | 0.747/0.894 | 1.57/0.50 | +143.96 | 0/8 | 2/3/2 |
| A_original | 5 | 7 / 0 / 0 | +125.35 | 3.254 | 5/2 | 0.679/0.853 | 1.49/0.52 | +146.35 | 5/7 | 2/3/2 |
| B_sl_tp_only | 5 | 7 / 0 / 0 | +124.55 | 2.479 | 4/3 | 0.677/1.631 | 1.52/0.64 | +151.83 | 0/0 | 3/0/4 |
| C_break_even_only | 5 | 7 / 0 / 0 | +107.55 | 2.933 | 5/2 | 0.580/0.073 | 1.51/0.52 | +167.43 | 5/0 | 2/2/3 |
| D_trailing_only | 5 | 7 / 0 / 0 | +125.35 | 3.254 | 5/2 | 0.679/0.853 | 1.49/0.52 | +146.35 | 0/7 | 2/3/2 |

### Diferencias emparejadas frente a A

La diferencia se calcula solo en operaciones cerradas en ambas variantes; positiva favorece a la variante comparada.

| Variante | Slip | Cierres comunes | Delta neto USD |
|---|---|---|---|
| B_sl_tp_only | 0 | 7 | +4.18 |
| C_break_even_only | 0 | 7 | -15.42 |
| D_trailing_only | 0 | 7 | +0.00 |
| B_sl_tp_only | 1 | 7 | +4.64 |
| C_break_even_only | 1 | 7 | -14.40 |
| D_trailing_only | 1 | 7 | +0.00 |
| B_sl_tp_only | 2 | 7 | +2.60 |
| C_break_even_only | 2 | 7 | -16.16 |
| D_trailing_only | 2 | 7 | +0.00 |
| B_sl_tp_only | 5 | 7 | -0.80 |
| C_break_even_only | 5 | 7 | -17.80 |
| D_trailing_only | 5 | 7 | +0.00 |

## Referencia exploratoria septiembre–octubre

Esta línea base A pertenece al estudio exploratorio anterior; no se combina con noviembre.

| Variante | Slip | Septiembre neto/PF | Octubre neto/PF | Acumulado neto/PF |
|---|---|---|---|---|
| A original | 0 | -99.52 / 0.731 | +59.42 / 1.176 | -40.10 / 0.943 |
| A original | 1 | -40.07 / 0.894 | +96.43 / 1.280 | +56.36 / 1.078 |
| A original | 2 | -88.18 / 0.787 | +76.67 / 1.219 | -11.51 / 0.985 |
| A original | 5 | -126.91 / 0.715 | -66.49 / 0.840 | -193.40 / 0.775 |

## Lectura frente a la hipótesis exploratoria de la Tarea 31

La muestra OOS contiene solo 7 operaciones cerradas por variante, aunque cada configuración produjo las mismas 7 entradas; las diferencias de P/L provienen de las salidas, no de nuevas oportunidades. A y D (con Trailing, con o sin Break Even) dieron resultados idénticos en los cuatro escenarios. Por tanto, la ventaja atribuida exploratoriamente a Break Even cuando Trailing estaba activo no reaparece en noviembre: hubo activaciones BE en A, pero no cambiaron el resultado de cierre de estas operaciones.

En la comparación emparejada, B (SL/TP) superó a A por $4.18, $4.64 y $2.60 con slippage de 0, 1 y 2 puntos; con 5 puntos A superó a B por $0.80. C (solo Break Even) quedó por debajo de A en los cuatro escenarios, entre $15.42 y $17.80. Esto muestra sensibilidad a slippage y no identifica un gestor superior. El patrón previo de dependencia respecto a costes sí se observa; el beneficio específico de Break Even junto a Trailing no queda respaldado por esta pequeña muestra.

Todas las variantes cerraron 7 operaciones y no dejaron posiciones abiertas ni indeterminadas. El tamaño de muestra, dos semanas de mercado y los costes hipotéticos impiden tratar los PF altos o el neto positivo como evidencia de rentabilidad o de estabilidad.

## Riesgo efectivo después del fill

| Variante | Slip | Entradas | Excesos | Exceso medio USD | Máximo USD |
|---|---|---|---|---|---|
| A_original | 0 | 7 | 0 (0.0%) | +0.00 | +0.00 |
| A_original | 1 | 7 | 3 (42.9%) | +0.17 | +0.20 |
| A_original | 2 | 7 | 6 (85.7%) | +0.31 | +0.49 |
| A_original | 5 | 7 | 6 (85.7%) | +1.19 | +1.55 |
| B_sl_tp_only | 0 | 7 | 0 (0.0%) | +0.00 | +0.00 |
| C_break_even_only | 0 | 7 | 0 (0.0%) | +0.00 | +0.00 |
| D_trailing_only | 0 | 7 | 0 (0.0%) | +0.00 | +0.00 |
| B_sl_tp_only | 1 | 7 | 3 (42.9%) | +0.10 | +0.20 |
| C_break_even_only | 1 | 7 | 3 (42.9%) | +0.18 | +0.20 |
| D_trailing_only | 1 | 7 | 3 (42.9%) | +0.17 | +0.20 |
| B_sl_tp_only | 2 | 7 | 5 (71.4%) | +0.27 | +0.40 |
| C_break_even_only | 2 | 7 | 6 (85.7%) | +0.32 | +0.47 |
| D_trailing_only | 2 | 7 | 6 (85.7%) | +0.31 | +0.49 |
| B_sl_tp_only | 5 | 7 | 6 (85.7%) | +1.11 | +1.49 |
| C_break_even_only | 5 | 7 | 7 (100.0%) | +1.03 | +1.60 |
| D_trailing_only | 5 | 7 | 6 (85.7%) | +1.19 | +1.55 |

## Interpretación y límites

- Esta es la primera evaluación con datos de noviembre no usados en la comparación de septiembre–octubre. La muestra cubre solo dos semanas y puede contener muy pocas operaciones para inferir estabilidad.
- No se eligió variante ni se optimizaron parámetros. Las diferencias entre salidas emparejadas y sistemas completos se mantienen separadas.
- Si una variante quedó indeterminada en una brecha crítica, sus métricas son válidas solo hasta el último tick verificado; no se reportan como resultado completo del periodo.
- El equity inicial se reinicia a $10.000 y sin exposición previa para definir una prueba OOS independiente. Esto evita arrastrar la posición indeterminada de B/C desde octubre.
- Los swaps, contratos, comisión/fee y slippage históricos siguen siendo supuestos o aproximaciones. Para confiar en resultados monetarios hacen falta costes históricos y más semanas/meses no examinados.
- Estado de seguridad: `TRADING_MODE=signals`, `ALLOW_REAL_TRADING=False`; no se ejecutó `main.py` ni se enviaron órdenes.
