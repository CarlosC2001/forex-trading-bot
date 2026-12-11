# Validación retrospectiva adicional — EURUSD, julio-agosto de 2026

**Periodo:** 2026-07-01 00:00 UTC–2026-09-01 00:00 UTC, final exclusivo. Simulación hipotética; no implica rentabilidad real ni futura.

## Diseño congelado

A: SL/TP + Break Even + Trailing; B: SL/TP; C: SL/TP + Break Even; D: SL/TP + Trailing. Slippage adverso 0/1/2/5 puntos por lado. Capital sintético de $10.000 al 1 de julio por escenario.

La simulación julio–agosto es continua: equity, posiciones y estados de gestores cruzan el 1 de agosto sin reinicio. No se mezcló su capital con septiembre–octubre ni noviembre. Los datos anteriores a julio se usaron solo para warmup.

Riesgo por operación 0,25%, agregado 1%, máximo 3 posiciones y pérdida diaria 1%. Los costes y especificaciones monetarias son los mismos supuestos hipotéticos del baseline de septiembre; no son tarifas históricas verificadas. En `assumptions.json` se corrigieron solo los metadatos heredados de periodo y continuidad para esta ejecución; los valores numéricos del modelo no cambiaron.

## Integridad de datos

Ticks Bid/Ask: 3,033,085; M15 en el periodo: 4,224; warmup previo: 480; OHLC reconstruido: 4,222 velas, discrepancias 0; brechas críticas 0; entradas con bid/ask inválidos 0; timestamps repetidos preservados 58.

Las cotizaciones originales se conservaron sin completar huecos. El tramo M15 del 25–31 de agosto reutilizó el archivo ya validado; la descarga duplicada de barras se usó solo para comprobar coincidencia exacta.

## Sistema completo — muestra total continua

| Variante | Slip | Estado | Señales | Entradas | Bloqueadas | Cerradas/abiertas/indet. | Gan./perd. | Neto USD | PF | Expectativa | R media | DD equity USD |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A_original | 0 | complete_to_last_available_tick | 103 | 52 | 51 | 52/0/0 | 24/28 | -99.64 | 0.870 | -1.92 | -0.074 | +291.46 |
| A_original | 1 | complete_to_last_available_tick | 103 | 52 | 51 | 52/0/0 | 24/28 | -137.30 | 0.825 | -2.64 | -0.103 | +308.56 |
| A_original | 2 | complete_to_last_available_tick | 103 | 49 | 54 | 49/0/0 | 23/26 | -87.06 | 0.885 | -1.78 | -0.065 | +320.01 |
| A_original | 5 | complete_to_last_available_tick | 103 | 48 | 55 | 48/0/0 | 18/30 | -281.33 | 0.664 | -5.86 | -0.217 | +426.18 |
| B_sl_tp_only | 0 | complete_to_last_available_tick | 103 | 45 | 58 | 45/0/0 | 15/30 | -71.16 | 0.913 | -1.58 | -0.060 | +299.45 |
| C_break_even_only | 0 | complete_to_last_available_tick | 103 | 48 | 55 | 48/0/0 | 21/27 | -246.78 | 0.655 | -5.14 | -0.213 | +346.66 |
| D_trailing_only | 0 | complete_to_last_available_tick | 103 | 49 | 54 | 49/0/0 | 19/30 | -134.87 | 0.834 | -2.75 | -0.110 | +315.88 |
| B_sl_tp_only | 1 | complete_to_last_available_tick | 103 | 45 | 58 | 45/0/0 | 15/30 | -104.64 | 0.876 | -2.33 | -0.089 | +318.80 |
| C_break_even_only | 1 | complete_to_last_available_tick | 103 | 48 | 55 | 48/0/0 | 22/26 | -249.74 | 0.648 | -5.20 | -0.212 | +345.26 |
| D_trailing_only | 1 | complete_to_last_available_tick | 103 | 49 | 54 | 49/0/0 | 19/30 | -177.18 | 0.788 | -3.62 | -0.143 | +336.47 |
| B_sl_tp_only | 2 | complete_to_last_available_tick | 103 | 45 | 58 | 45/0/0 | 15/30 | -137.26 | 0.841 | -3.05 | -0.117 | +337.75 |
| C_break_even_only | 2 | complete_to_last_available_tick | 103 | 48 | 55 | 48/0/0 | 21/27 | -235.90 | 0.677 | -4.91 | -0.195 | +340.36 |
| D_trailing_only | 2 | complete_to_last_available_tick | 103 | 47 | 56 | 47/0/0 | 18/29 | -178.88 | 0.784 | -3.81 | -0.149 | +372.18 |
| B_sl_tp_only | 5 | complete_to_last_available_tick | 103 | 45 | 58 | 45/0/0 | 15/30 | -236.14 | 0.744 | -5.25 | -0.197 | +391.50 |
| C_break_even_only | 5 | complete_to_last_available_tick | 103 | 48 | 55 | 48/0/0 | 16/32 | -384.40 | 0.522 | -8.01 | -0.305 | +433.64 |
| D_trailing_only | 5 | complete_to_last_available_tick | 103 | 47 | 56 | 47/0/0 | 17/30 | -316.23 | 0.655 | -6.73 | -0.255 | +425.02 |

### Sistema completo por mes UTC (P/L por mes de cierre)

| Mes | Variante | Slip | Señales | Entradas | Bloq./exp. | No evaluadas | Cerr./ab./indet. | Gan./perd. | Neto USD | PF | Expect. | R suma | DD equity | BE | Trail | SL ini/din./TP | BUY n/neto | SELL n/neto | Excesos | Exceso máx. |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-07 | A_original | 0 | 59 | 31 | 28 | 0 | 31/0/0 | 17/14 | +40.29 | 1.102 | +1.30 | +1.840 | +120.24 | 17 | 25 | 14/11/6 | 13/+21.28 | 18/+19.01 | 0 | +0.00 |
| 2026-08 | A_original | 0 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -139.93 | 0.624 | -6.66 | -5.675 | +215.97 | 7 | 15 | 14/4/3 | 12/-194.98 | 9/+55.05 | 0 | +0.00 |
| 2026-07 | A_original | 1 | 59 | 31 | 28 | 0 | 31/0/0 | 17/14 | +19.27 | 1.047 | +0.62 | +0.958 | +122.24 | 17 | 23 | 14/11/6 | 13/+16.40 | 18/+2.87 | 16 | +0.42 |
| 2026-08 | A_original | 1 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -156.57 | 0.588 | -7.46 | -6.301 | +223.71 | 7 | 13 | 14/4/3 | 12/-204.62 | 9/+48.05 | 10 | +0.51 |
| 2026-07 | A_original | 2 | 59 | 28 | 31 | 0 | 28/0/0 | 16/12 | +57.53 | 1.158 | +2.05 | +2.496 | +125.18 | 16 | 21 | 12/9/7 | 11/+64.46 | 17/-6.93 | 21 | +0.94 |
| 2026-08 | A_original | 2 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -144.59 | 0.632 | -6.89 | -5.692 | +234.98 | 7 | 12 | 14/3/4 | 12/-217.31 | 9/+72.72 | 20 | +1.02 |
| 2026-07 | A_original | 5 | 59 | 27 | 32 | 0 | 27/0/0 | 14/13 | -23.06 | 0.945 | -0.85 | -0.595 | +164.51 | 14 | 16 | 13/7/7 | 11/+14.22 | 16/-37.28 | 26 | +2.93 |
| 2026-08 | A_original | 5 | 44 | 21 | 23 | 0 | 21/None/None | 4/17 | -258.27 | 0.383 | -12.30 | -9.836 | +277.51 | 7 | 7 | 14/4/3 | 12/-255.62 | 9/-2.65 | 21 | +3.10 |
| 2026-07 | B_sl_tp_only | 0 | 59 | 24 | 35 | 0 | 24/0/0 | 10/14 | +98.87 | 1.250 | +4.12 | +4.074 | +132.48 | 0 | 0 | 14/0/10 | 11/+13.06 | 13/+85.81 | 0 | +0.00 |
| 2026-08 | B_sl_tp_only | 0 | 44 | 21 | 23 | 0 | 21/None/None | 5/16 | -170.03 | 0.600 | -8.10 | -6.752 | +260.07 | 0 | 0 | 16/0/5 | 12/-244.44 | 9/+74.41 | 0 | +0.00 |
| 2026-07 | C_break_even_only | 0 | 59 | 27 | 32 | 0 | 27/0/0 | 14/13 | -87.23 | 0.750 | -3.23 | -3.619 | +167.97 | 15 | 0 | 12/10/5 | 11/+8.21 | 16/-95.44 | 0 | +0.00 |
| 2026-08 | C_break_even_only | 0 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -159.55 | 0.564 | -7.60 | -6.600 | +229.19 | 7 | 0 | 14/3/4 | 12/-212.00 | 9/+52.45 | 0 | +0.00 |
| 2026-07 | D_trailing_only | 0 | 59 | 28 | 31 | 0 | 28/0/0 | 12/16 | +4.32 | 1.010 | +0.15 | +0.295 | +142.28 | 0 | 26 | 16/5/7 | 11/+13.43 | 17/-9.11 | 0 | +0.00 |
| 2026-08 | D_trailing_only | 0 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -139.19 | 0.624 | -6.63 | -5.675 | +214.86 | 0 | 15 | 14/4/3 | 12/-193.16 | 9/+53.97 | 0 | +0.00 |
| 2026-07 | B_sl_tp_only | 1 | 59 | 24 | 35 | 0 | 24/0/0 | 10/14 | +80.53 | 1.198 | +3.36 | +3.322 | +136.35 | 0 | 0 | 14/0/10 | 11/+4.60 | 13/+75.93 | 16 | +0.64 |
| 2026-08 | B_sl_tp_only | 1 | 44 | 21 | 23 | 0 | 21/None/None | 5/16 | -185.17 | 0.575 | -8.82 | -7.320 | +269.20 | 0 | 0 | 16/0/5 | 12/-252.88 | 9/+67.71 | 13 | +0.62 |
| 2026-07 | C_break_even_only | 1 | 59 | 27 | 32 | 0 | 27/0/0 | 15/12 | -74.90 | 0.775 | -2.77 | -3.022 | +148.75 | 16 | 0 | 11/11/5 | 11/+1.49 | 16/-76.39 | 12 | +0.44 |
| 2026-08 | C_break_even_only | 1 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -174.84 | 0.535 | -8.33 | -7.140 | +240.17 | 7 | 0 | 14/3/4 | 12/-221.22 | 9/+46.38 | 11 | +0.38 |
| 2026-07 | D_trailing_only | 1 | 59 | 28 | 31 | 0 | 28/0/0 | 12/16 | -21.01 | 0.954 | -0.75 | -0.685 | +150.05 | 0 | 23 | 16/5/7 | 11/+4.99 | 17/-26.00 | 17 | +0.45 |
| 2026-08 | D_trailing_only | 1 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -156.17 | 0.588 | -7.44 | -6.301 | +223.62 | 0 | 13 | 14/4/3 | 12/-203.93 | 9/+47.76 | 12 | +0.54 |
| 2026-07 | B_sl_tp_only | 2 | 59 | 24 | 35 | 0 | 24/0/0 | 10/14 | +61.58 | 1.147 | +2.57 | +2.594 | +139.75 | 0 | 0 | 14/0/10 | 11/-3.86 | 13/+65.44 | 21 | +1.28 |
| 2026-08 | B_sl_tp_only | 2 | 44 | 21 | 23 | 0 | 21/None/None | 5/16 | -198.84 | 0.553 | -9.47 | -7.868 | +278.41 | 0 | 0 | 16/0/5 | 12/-259.85 | 9/+61.01 | 18 | +1.04 |
| 2026-07 | C_break_even_only | 2 | 59 | 27 | 32 | 0 | 27/0/0 | 15/12 | -44.54 | 0.870 | -1.65 | -1.707 | +157.71 | 16 | 0 | 11/10/6 | 11/+43.00 | 16/-87.54 | 18 | +1.21 |
| 2026-08 | C_break_even_only | 2 | 44 | 21 | 23 | 0 | 21/None/None | 6/15 | -191.36 | 0.507 | -9.11 | -7.663 | +252.37 | 7 | 0 | 14/3/4 | 12/-231.03 | 9/+39.67 | 18 | +1.03 |
| 2026-07 | D_trailing_only | 2 | 59 | 26 | 33 | 0 | 26/0/0 | 11/15 | -36.85 | 0.916 | -1.42 | -1.313 | +172.51 | 0 | 20 | 15/4/7 | 10/+24.02 | 16/-60.87 | 21 | +1.04 |
| 2026-08 | D_trailing_only | 2 | 44 | 21 | 23 | 0 | 21/None/None | 7/14 | -142.03 | 0.635 | -6.76 | -5.692 | +232.81 | 0 | 12 | 14/3/4 | 12/-212.93 | 9/+70.90 | 18 | +1.21 |
| 2026-07 | B_sl_tp_only | 5 | 59 | 24 | 35 | 0 | 24/0/0 | 10/14 | +6.91 | 1.015 | +0.29 | +0.533 | +151.30 | 0 | 0 | 14/0/10 | 11/-28.77 | 13/+35.68 | 23 | +3.02 |
| 2026-08 | B_sl_tp_only | 5 | 44 | 21 | 23 | 0 | 21/None/None | 5/16 | -243.05 | 0.488 | -11.57 | -9.406 | +303.27 | 0 | 0 | 16/0/5 | 12/-284.29 | 9/+41.24 | 21 | +2.91 |
| 2026-07 | C_break_even_only | 5 | 59 | 27 | 32 | 0 | 27/0/0 | 12/15 | -113.29 | 0.709 | -4.20 | -4.186 | +175.11 | 15 | 0 | 12/9/6 | 11/+0.62 | 16/-113.91 | 26 | +3.19 |
| 2026-08 | C_break_even_only | 5 | 44 | 21 | 23 | 0 | 21/None/None | 4/17 | -271.11 | 0.345 | -12.91 | -10.461 | +290.35 | 7 | 0 | 14/4/3 | 12/-252.62 | 9/-18.49 | 21 | +2.87 |
| 2026-07 | D_trailing_only | 5 | 59 | 26 | 33 | 0 | 26/0/0 | 11/15 | -89.58 | 0.810 | -3.45 | -3.240 | +192.43 | 0 | 15 | 15/4/7 | 10/+4.15 | 16/-93.73 | 25 | +3.03 |
| 2026-08 | D_trailing_only | 5 | 44 | 21 | 23 | 0 | 21/None/None | 6/15 | -226.65 | 0.491 | -10.79 | -8.747 | +257.86 | 0 | 9 | 15/2/4 | 12/-283.58 | 9/+56.93 | 21 | +2.77 |

El P/L mensual se asigna al mes UTC de cierre; la cohorte por mes de entrada queda en los JSON. El DD mensual se calcula con la equity continua y ancla del mes, sin reiniciar el balance.

Nota sobre la frontera de agosto: la última cotización disponible es 2026-08-31 23:58:54.242 UTC, 65,758 ms antes del final exclusivo. Por ello, los campos mensuales `open_at_month_end` e `indeterminate_at_month_end` para agosto quedan vacíos en el CSV y se muestran como no disponibles aquí; no se trata de una brecha crítica. Los resúmenes generales de los 16 escenarios muestran cero posiciones abiertas e indeterminadas al último tick verificable. No se liquidaron posiciones artificialmente ni se atribuyó un precio exacto a la frontera.

### Dirección y salidas (sistema completo)

| Variante | Slip | Dirección | n | Ganadoras | Perdedoras | Neto USD | PF |
|---|---|---|---|---|---|---|---|
| A_original | 0 | BUY | 25 | 9 | 16 | -173.70 | 0.589 |
| A_original | 0 | SELL | 27 | 15 | 12 | +74.06 | 1.214 |
| A_original | 1 | BUY | 25 | 9 | 16 | -188.22 | 0.565 |
| A_original | 1 | SELL | 27 | 15 | 12 | +50.92 | 1.144 |
| A_original | 2 | BUY | 23 | 8 | 15 | -152.85 | 0.637 |
| A_original | 2 | SELL | 26 | 15 | 11 | +65.79 | 1.195 |
| A_original | 5 | BUY | 23 | 6 | 17 | -241.40 | 0.495 |
| A_original | 5 | SELL | 25 | 12 | 13 | -39.93 | 0.889 |
| B_sl_tp_only | 0 | BUY | 23 | 5 | 18 | -231.38 | 0.514 |
| B_sl_tp_only | 0 | SELL | 22 | 10 | 12 | +160.22 | 1.465 |
| C_break_even_only | 0 | BUY | 23 | 7 | 16 | -203.79 | 0.491 |
| C_break_even_only | 0 | SELL | 25 | 14 | 11 | -42.99 | 0.863 |
| D_trailing_only | 0 | BUY | 23 | 6 | 17 | -179.73 | 0.597 |
| D_trailing_only | 0 | SELL | 26 | 13 | 13 | +44.86 | 1.122 |
| B_sl_tp_only | 1 | BUY | 23 | 5 | 18 | -248.28 | 0.492 |
| B_sl_tp_only | 1 | SELL | 22 | 10 | 12 | +143.64 | 1.406 |
| C_break_even_only | 1 | BUY | 23 | 7 | 16 | -219.73 | 0.467 |
| C_break_even_only | 1 | SELL | 25 | 15 | 10 | -30.01 | 0.899 |
| D_trailing_only | 1 | BUY | 23 | 6 | 17 | -198.94 | 0.566 |
| D_trailing_only | 1 | SELL | 26 | 13 | 13 | +21.76 | 1.058 |
| B_sl_tp_only | 2 | BUY | 23 | 5 | 18 | -263.71 | 0.474 |
| B_sl_tp_only | 2 | SELL | 22 | 10 | 12 | +126.45 | 1.350 |
| C_break_even_only | 2 | BUY | 23 | 6 | 17 | -188.03 | 0.557 |
| C_break_even_only | 2 | SELL | 25 | 15 | 10 | -47.87 | 0.844 |
| D_trailing_only | 2 | BUY | 22 | 6 | 16 | -188.91 | 0.574 |
| D_trailing_only | 2 | SELL | 25 | 12 | 13 | +10.03 | 1.026 |
| B_sl_tp_only | 5 | BUY | 23 | 5 | 18 | -313.06 | 0.420 |
| B_sl_tp_only | 5 | SELL | 22 | 10 | 12 | +76.92 | 1.200 |
| C_break_even_only | 5 | BUY | 23 | 5 | 18 | -252.00 | 0.471 |
| C_break_even_only | 5 | SELL | 25 | 11 | 14 | -132.40 | 0.596 |
| D_trailing_only | 5 | BUY | 22 | 5 | 17 | -279.43 | 0.447 |
| D_trailing_only | 5 | SELL | 25 | 12 | 13 | -36.80 | 0.911 |

| Variante | Slip | SL inicial | SL dinámico | TP |
|---|---|---|---|---|
| A_original | 0 | 28 | 15 | 9 |
| A_original | 1 | 28 | 15 | 9 |
| A_original | 2 | 26 | 12 | 11 |
| A_original | 5 | 27 | 11 | 10 |
| B_sl_tp_only | 0 | 30 | 0 | 15 |
| C_break_even_only | 0 | 26 | 13 | 9 |
| D_trailing_only | 0 | 30 | 9 | 10 |
| B_sl_tp_only | 1 | 30 | 0 | 15 |
| C_break_even_only | 1 | 25 | 14 | 9 |
| D_trailing_only | 1 | 30 | 9 | 10 |
| B_sl_tp_only | 2 | 30 | 0 | 15 |
| C_break_even_only | 2 | 25 | 13 | 10 |
| D_trailing_only | 2 | 29 | 7 | 11 |
| B_sl_tp_only | 5 | 30 | 0 | 15 |
| C_break_even_only | 5 | 26 | 13 | 9 |
| D_trailing_only | 5 | 30 | 6 | 11 |

## Salidas emparejadas — mismas entradas y fills de A

| Variante | Slip | Cerr./ab./indet. | Gan./perd. | Neto USD | PF | Expectativa | R media |
|---|---|---|---|---|---|---|---|
| A_original | 0 | 52/0/0 | 24/28 | -99.64 | 0.870 | -1.92 | -0.074 |
| B_sl_tp_only | 0 | 52/0/0 | 18/34 | -41.52 | 0.955 | -0.80 | -0.028 |
| C_break_even_only | 0 | 52/0/0 | 23/29 | -216.90 | 0.721 | -4.17 | -0.165 |
| D_trailing_only | 0 | 52/0/0 | 21/31 | -133.67 | 0.841 | -2.57 | -0.101 |
| A_original | 1 | 52/0/0 | 24/28 | -137.30 | 0.825 | -2.64 | -0.103 |
| B_sl_tp_only | 1 | 52/0/0 | 18/34 | -76.63 | 0.918 | -1.47 | -0.057 |
| C_break_even_only | 1 | 52/0/0 | 23/29 | -247.63 | 0.689 | -4.76 | -0.189 |
| D_trailing_only | 1 | 52/0/0 | 21/31 | -173.05 | 0.799 | -3.33 | -0.131 |
| A_original | 2 | 49/0/0 | 23/26 | -87.06 | 0.885 | -1.78 | -0.065 |
| B_sl_tp_only | 2 | 49/0/0 | 17/32 | -109.34 | 0.880 | -2.23 | -0.083 |
| C_break_even_only | 2 | 49/0/0 | 21/28 | -232.57 | 0.697 | -4.75 | -0.183 |
| D_trailing_only | 2 | 49/0/0 | 19/30 | -196.79 | 0.771 | -4.02 | -0.154 |
| A_original | 5 | 48/0/0 | 18/30 | -281.33 | 0.664 | -5.86 | -0.217 |
| B_sl_tp_only | 5 | 48/0/0 | 17/31 | -183.84 | 0.806 | -3.83 | -0.144 |
| C_break_even_only | 5 | 48/0/0 | 16/32 | -382.79 | 0.546 | -7.97 | -0.299 |
| D_trailing_only | 5 | 48/0/0 | 18/30 | -308.02 | 0.665 | -6.42 | -0.240 |

Los resultados emparejados por mes, dirección, salidas y activaciones de gestores están en `monthly_paired_exits.csv`.

### Diferencia neta emparejada frente a A

| Variante | Slip | Cierres comunes | Delta neto USD |
|---|---|---|---|
| B_sl_tp_only | 0 | 52 | +58.12 |
| C_break_even_only | 0 | 52 | -117.26 |
| D_trailing_only | 0 | 52 | -34.03 |
| B_sl_tp_only | 1 | 52 | +60.67 |
| C_break_even_only | 1 | 52 | -110.33 |
| D_trailing_only | 1 | 52 | -35.75 |
| B_sl_tp_only | 2 | 49 | -22.28 |
| C_break_even_only | 2 | 49 | -145.51 |
| D_trailing_only | 2 | 49 | -109.73 |
| B_sl_tp_only | 5 | 48 | +97.49 |
| C_break_even_only | 5 | 48 | -101.46 |
| D_trailing_only | 5 | 48 | -26.69 |

El resultado emparejado aísla gestores de salida. El sistema completo permite que una salida temprana cambie la disponibilidad para señales posteriores. No deben interpretarse como el mismo experimento.

## Riesgo posterior al fill

| Variante | Slip | Entradas | Excesos | % | Exceso medio USD | Máximo USD |
|---|---|---|---|---|---|---|
| A_original | 0 | 52 | 0 | 0.0% | +0.00 | +0.00 |
| A_original | 1 | 52 | 26 | 50.0% | +0.22 | +0.51 |
| A_original | 2 | 49 | 41 | 83.7% | +0.49 | +1.02 |
| A_original | 5 | 48 | 47 | 97.9% | +1.49 | +3.10 |
| B_sl_tp_only | 0 | 45 | 0 | 0.0% | +0.00 | +0.00 |
| C_break_even_only | 0 | 48 | 0 | 0.0% | +0.00 | +0.00 |
| D_trailing_only | 0 | 49 | 0 | 0.0% | +0.00 | +0.00 |
| B_sl_tp_only | 1 | 45 | 29 | 64.4% | +0.24 | +0.64 |
| C_break_even_only | 1 | 48 | 23 | 47.9% | +0.19 | +0.44 |
| D_trailing_only | 1 | 49 | 29 | 59.2% | +0.24 | +0.54 |
| B_sl_tp_only | 2 | 45 | 39 | 86.7% | +0.53 | +1.28 |
| C_break_even_only | 2 | 48 | 36 | 75.0% | +0.50 | +1.21 |
| D_trailing_only | 2 | 47 | 39 | 83.0% | +0.53 | +1.21 |
| B_sl_tp_only | 5 | 45 | 44 | 97.8% | +1.55 | +3.02 |
| C_break_even_only | 5 | 48 | 47 | 97.9% | +1.44 | +3.19 |
| D_trailing_only | 5 | 47 | 46 | 97.9% | +1.54 | +3.03 |

Medidas a estudiar, sin aplicarlas a producción: calcular el lote usando un precio de fill adverso acotado; limitar desviación/slippage admisible antes del envío; comprobar el riesgo efectivo con el fill real y, si supera el límite, ejecutar el procedimiento seguro de reducción/cierre previsto. El exceso post-fill observado debe seguir reportándose, no ocultarse ajustando las estadísticas.

## Comparación histórica e interpretación

Julio–agosto es una validación retrospectiva adicional; septiembre–octubre sigue siendo exploratorio y noviembre fue la primera evaluación cronológica posterior. Las ventanas son experimentos de capital separados y no se combinaron.

La comparación de julio–agosto con las observaciones previas debe leerse descriptivamente. La duración de dos meses, el número de cierres por variante, la brecha de ticks del 28 de octubre y los costes históricos incompletos limitan la inferencia. No se seleccionó variante ni se ajustaron parámetros.

Para evaluar hipótesis con mayor rigor hace falta ampliar la muestra cronológica en varios regímenes de mercado, conservar datos Bid/Ask completos y verificar costes históricos; definir previamente un bloque de prueba futuro que no se use para escoger reglas.

## Reproducibilidad y seguridad

Freeze: `backtesting/jul_aug_exit_validation_20261116T222028Z/freeze.json`; hashes de módulos, baseline, fuentes y manifests en `freeze.json`/`manifest.json`. Estado: `TRADING_MODE=signals`, `ALLOW_REAL_TRADING=False`; no se ejecutó `main.py`, el simulador no consultó MT5 ni se enviaron órdenes.
