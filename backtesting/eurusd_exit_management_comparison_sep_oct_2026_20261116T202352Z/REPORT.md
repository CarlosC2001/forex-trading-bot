# Informe — impacto de Break Even y Trailing en EURUSD

**Clasificación:** comparación exploratoria hipotética sobre septiembre–octubre de 2026; no prueba rentabilidad futura ni constituye una validación fuera de muestra.

## Conclusión ejecutiva

El replay emparejado muestra un efecto condicional, sensible al slippage y a la interacción entre gestores. Con los mismos fills, volúmenes y stops iniciales, Break Even mejoró el P/L agregado cuando Trailing estaba activo en los cuatro escenarios; añadir Trailing con Break Even activo fue casi neutro en 0 puntos, favorable en 1–2 puntos y desfavorable en 5 puntos. Trailing sin Break Even redujo el resultado frente a SL/TP solamente en los cuatro escenarios. Estos patrones son descriptivos de una muestra ya examinada y no justifican seleccionar una variante para producción.

La comparación del sistema completo cambió el conjunto de entradas: no añadió entradas en ningún escenario, pero omitió entre 1 y 8 entradas originales según variante y slippage. B y C quedaron indeterminadas al llegar a la brecha de ticks del 28 de octubre con una posición abierta. Sus resultados de octubre son parciales.

## Método y seguridad

- Datos locales existentes de EURUSD M15 y Bid/Ask, 1 de septiembre–30 de octubre de 2026; no hubo consultas a MT5, órdenes ni ejecución de `main.py`. El tramo sin ticks del 28-oct-2026 00:31:47.817–00:54:53.049 UTC se conservó.
- A: reglas originales. B: SL/TP. C: SL/TP + Break Even. D: SL/TP + Trailing. Los umbrales y parámetros de los gestores no se alteraron.
- Primera capa: 55–56 entradas originales fijas por escenario, conservando fill, lote, SL, TP y riesgo de A. Se aisló el efecto de las salidas; las variantes que permanecían abiertas en la brecha quedaron indeterminadas. La reproducción A coincidió con las operaciones originales en los cuatro slippages.
- Segunda capa: estrategia completa con las mismas señales y límites generales (riesgo 0,25% por entrada, riesgo agregado 1%, máximo 3 posiciones, pérdida diaria 1%). Se mantuvieron spread Bid/Ask y escenarios de slippage adverso de 0/1/2/5 puntos por lado.
- Supuestos: equity sintético de $10.000; contrato y especificaciones actuales usados como proxy; margen 1%; swaps actuales y rollover hipotético a las 21:00 UTC con triple miércoles; comisión y fee asumidos en cero; slippage hipotético. Ninguno de esos costes es una serie histórica verificada. El spread ya está dentro de Bid/Ask y no se descuenta de nuevo.
- Estado verificado al producir el reporte: `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`; hashes de producción sin cambios.

## 1. Comparación emparejada: solo salidas

Las métricas de esta tabla corresponden a las entradas de A; los P/L son netos hipotéticos y excluyen la operación indeterminada de cualquier total cerrado. MFE/MAE y beneficio flotante devuelto se calculan sobre el recorrido observable hasta cierre o último tick verificable.

| Variante | Slip pts | Cerradas / indet. | Neto | PF | Gan./perd. | MFE R media | MAE R media | BE/Trail act. | Flotante devuelto | Cerró roja tras flotante + |
|---|---|---|---|---|---|---|---|---|---|---|
| A original | 0 | 56 / 0 | $-40.10 | 0.943 | 27/29 | 1.01 | 0.68 | 29/32 | $1,381.98 | 28 |
| B sl tp only | 0 | 55 / 1 | $-28.35 | 0.970 | 19/36 | 1.09 | 0.83 | 0/0 | $1,456.78 | 35 |
| C break even only | 0 | 55 / 1 | $-47.90 | 0.936 | 25/30 | 1.03 | 0.71 | 29/0 | $1,395.78 | 29 |
| D trailing only | 0 | 56 / 0 | $-115.69 | 0.869 | 22/34 | 1.05 | 0.78 | 0/38 | $1,520.30 | 33 |
| A original | 1 | 56 / 0 | $56.36 | 1.078 | 28/28 | 1.02 | 0.70 | 29/34 | $1,308.67 | 26 |
| B sl tp only | 1 | 55 / 1 | $-58.43 | 0.940 | 19/36 | 1.06 | 0.83 | 0/0 | $1,450.90 | 34 |
| C break even only | 1 | 55 / 1 | $-25.98 | 0.966 | 26/29 | 1.03 | 0.73 | 29/0 | $1,377.34 | 27 |
| D trailing only | 1 | 56 / 0 | $-121.26 | 0.867 | 22/34 | 1.03 | 0.79 | 0/36 | $1,500.22 | 32 |
| A original | 2 | 56 / 0 | $-11.51 | 0.985 | 26/30 | 1.00 | 0.72 | 28/30 | $1,347.64 | 28 |
| B sl tp only | 2 | 55 / 1 | $-98.93 | 0.901 | 19/36 | 1.03 | 0.83 | 0/0 | $1,463.12 | 34 |
| C break even only | 2 | 55 / 1 | $-85.86 | 0.894 | 24/31 | 1.00 | 0.75 | 28/0 | $1,409.30 | 29 |
| D trailing only | 2 | 56 / 0 | $-164.01 | 0.823 | 22/34 | 1.01 | 0.79 | 0/32 | $1,514.07 | 32 |
| A original | 5 | 55 / 0 | $-193.40 | 0.775 | 21/34 | 0.94 | 0.77 | 27/23 | $1,382.66 | 29 |
| B sl tp only | 5 | 54 / 1 | $-167.16 | 0.838 | 19/35 | 0.98 | 0.83 | 0/0 | $1,385.45 | 30 |
| C break even only | 5 | 54 / 1 | $-174.55 | 0.797 | 20/34 | 0.95 | 0.77 | 27/0 | $1,352.11 | 29 |
| D trailing only | 5 | 55 / 0 | $-275.48 | 0.732 | 20/35 | 0.96 | 0.83 | 0/27 | $1,494.02 | 30 |


### Entradas fijas: mes, dirección, cierres, R y duración

El conteo mensual se asigna por hora de cierre; una operación abierta al cruzar la brecha se omite del P/L cerrado de octubre y queda señalada como indeterminada en la tabla principal.

| Variante | Slip pts | Sept. n / neto | Oct. n / neto |
|---|---|---|---|
| A original | 0 | 29 / $-99.52 | 27 / $59.42 |
| B sl tp only | 0 | 29 / $-59.46 | 26 / $31.11 |
| C break even only | 0 | 29 / $-66.40 | 26 / $18.50 |
| D trailing only | 0 | 29 / $-171.58 | 27 / $55.90 |
| A original | 1 | 29 / $-40.07 | 27 / $96.43 |
| B sl tp only | 1 | 29 / $-78.92 | 26 / $20.49 |
| C break even only | 1 | 29 / $-36.49 | 26 / $10.51 |
| D trailing only | 1 | 29 / $-162.28 | 27 / $41.03 |
| A original | 2 | 29 / $-88.18 | 27 / $76.67 |
| B sl tp only | 2 | 29 / $-98.38 | 26 / $-0.55 |
| C break even only | 2 | 29 / $-79.18 | 26 / $-6.68 |
| D trailing only | 2 | 29 / $-184.71 | 27 / $20.71 |
| A original | 5 | 29 / $-126.91 | 26 / $-66.49 |
| B sl tp only | 5 | 28 / $-128.08 | 26 / $-39.08 |
| C break even only | 5 | 28 / $-133.88 | 26 / $-40.67 |
| D trailing only | 5 | 29 / $-169.43 | 26 / $-106.06 |

Conteo de cierres SL inicial / SL dinámico / TP y P/L BUY/SELL:

| Variante | Slip pts | BUY n / neto | SELL n / neto | SL inicial / dinámico / TP |
|---|---|---|---|---|
| A original | 0 | 33 / $-74.07 | 23 / $33.97 | 27 / 19 / 10 |
| B sl tp only | 0 | 33 / $-53.72 | 22 / $25.37 | 36 / 0 / 19 |
| C break even only | 0 | 33 / $-6.72 | 22 / $-41.18 | 27 / 14 / 14 |
| D trailing only | 0 | 33 / $-164.09 | 23 / $48.40 | 34 / 10 / 12 |
| A original | 1 | 33 / $-15.22 | 23 / $71.58 | 27 / 16 / 13 |
| B sl tp only | 1 | 33 / $-70.64 | 22 / $12.21 | 36 / 0 / 19 |
| C break even only | 1 | 33 / $-23.94 | 22 / $-2.04 | 27 / 13 / 15 |
| D trailing only | 1 | 33 / $-154.43 | 23 / $33.17 | 34 / 9 / 13 |
| A original | 2 | 33 / $-36.31 | 23 / $24.80 | 28 / 15 / 13 |
| B sl tp only | 2 | 33 / $-95.14 | 22 / $-3.79 | 36 / 0 / 19 |
| C break even only | 2 | 33 / $-43.81 | 22 / $-42.05 | 28 / 12 / 15 |
| D trailing only | 2 | 33 / $-177.10 | 23 / $13.09 | 34 / 9 / 13 |
| A original | 5 | 32 / $-103.19 | 23 / $-90.21 | 28 / 14 / 13 |
| B sl tp only | 5 | 32 / $-120.88 | 22 / $-46.29 | 35 / 0 / 19 |
| C break even only | 5 | 32 / $-91.81 | 22 / $-82.74 | 28 / 11 / 15 |
| D trailing only | 5 | 32 / $-173.41 | 23 / $-102.07 | 35 / 5 / 15 |

R neto entre operaciones cerradas (media / mediana; mínimo / máximo) y duración media de las cerradas en horas:

| Variante | Slip pts | R media / mediana | R mínimo / máximo | Duración media (h) |
|---|---|---|---|---|
| A original | 0 | -0.028 / -0.125 | -2.431 / 2.088 | 3.0 |
| B sl tp only | 0 | -0.019 / -1.000 | -2.431 / 2.094 | 4.3 |
| C break even only | 0 | -0.035 / -1.000 | -2.431 / 2.088 | 3.3 |
| D trailing only | 0 | -0.082 / -1.000 | -2.431 / 2.093 | 3.5 |
| A original | 1 | 0.039 / -0.052 | -2.425 / 2.053 | 3.1 |
| B sl tp only | 1 | -0.045 / -1.014 | -2.425 / 2.061 | 4.3 |
| C break even only | 1 | -0.020 / -1.007 | -2.425 / 2.053 | 3.4 |
| D trailing only | 1 | -0.088 / -1.011 | -2.425 / 2.053 | 3.5 |
| A original | 2 | -0.007 / -0.569 | -2.419 / 2.017 | 3.1 |
| B sl tp only | 2 | -0.070 / -1.025 | -2.419 / 2.029 | 4.3 |
| C break even only | 2 | -0.061 / -1.016 | -2.419 / 2.017 | 3.4 |
| D trailing only | 2 | -0.114 / -1.021 | -2.419 / 2.017 | 3.5 |
| A original | 5 | -0.138 / -1.038 | -2.403 / 1.917 | 3.2 |
| B sl tp only | 5 | -0.123 / -1.051 | -2.403 / 1.934 | 4.3 |
| C break even only | 5 | -0.127 / -1.040 | -2.403 / 1.917 | 3.4 |
| D trailing only | 5 | -0.198 / -1.051 | -2.403 / 1.917 | 3.5 |
La columna MFE/MAE muestra medias en R, no medianas. “Flotante devuelto” suma el pico positivo neto observado menos el resultado cerrado o el mark-to-market al corte; en filas con posición indeterminada es solo hasta el último tick válido.

### Efectos condicionales de los gestores

Cada contraste usa únicamente tickets cerrados en ambas configuraciones; positivo significa que la primera configuración rindió más. Los tamaños de muestra excluyen cierres no verificables.

| Slip pts | Contraste (primera menos segunda) | N emparejado | Diferencia neta | Media por trade |
|---|---|---|---|---|
| 0 | Añadir BE con Trailing activo | 56 | $75.58 | $1.35 |
| 0 | Añadir Trailing con BE activo | 55 | $0.54 | $0.01 |
| 0 | Añadir BE sin Trailing | 55 | $-19.55 | $-0.36 |
| 0 | Añadir Trailing sin BE | 55 | $-94.60 | $-1.72 |
| 0 | Ambos gestores frente a SL/TP | 55 | $-19.01 | $-0.35 |
| 1 | Añadir BE con Trailing activo | 56 | $177.61 | $3.17 |
| 1 | Añadir Trailing con BE activo | 55 | $75.54 | $1.37 |
| 1 | Añadir BE sin Trailing | 55 | $32.45 | $0.59 |
| 1 | Añadir Trailing sin BE | 55 | $-69.63 | $-1.27 |
| 1 | Ambos gestores frente a SL/TP | 55 | $107.99 | $1.96 |
| 2 | Añadir BE con Trailing activo | 56 | $152.49 | $2.72 |
| 2 | Añadir Trailing con BE activo | 55 | $68.41 | $1.24 |
| 2 | Añadir BE sin Trailing | 55 | $13.07 | $0.24 |
| 2 | Añadir Trailing sin BE | 55 | $-71.02 | $-1.29 |
| 2 | Ambos gestores frente a SL/TP | 55 | $81.48 | $1.48 |
| 5 | Añadir BE con Trailing activo | 55 | $82.08 | $1.49 |
| 5 | Añadir Trailing con BE activo | 54 | $-22.81 | $-0.42 |
| 5 | Añadir BE sin Trailing | 54 | $-7.38 | $-0.14 |
| 5 | Añadir Trailing sin BE | 54 | $-112.28 | $-2.08 |
| 5 | Ambos gestores frente a SL/TP | 54 | $-30.19 | $-0.56 |

Interpretación:

- **Break Even con Trailing activo (A−D):** +$75,58 / +$177,61 / +$152,49 / +$82,08 para 0/1/2/5 puntos. En esta muestra, BE aportó en esa interacción.
- **Trailing con BE activo (A−C):** +$0,54 / +$75,54 / +$68,41 / −$22,81. El signo cambia a 5 puntos; no hay un efecto estable independiente del modelo de ejecución.
- **BE sin Trailing (C−B):** −$19,55 / +$32,45 / +$13,07 / −$7,38. Resultado mixto.
- **Trailing sin BE (D−B):** −$94,60 / −$69,63 / −$71,02 / −$112,28. Deterioro consistente en estos escenarios emparejados.
- **Ambos frente a SL/TP (A−B):** −$19,01 / +$107,99 / +$81,48 / −$30,19. La interacción y el slippage cambian el signo.
- No se puede atribuir cada diferencia a un umbral distinto: los umbrales permanecieron iguales; cambió la secuencia temporal de activaciones y qué stop vigente recibió el siguiente tick. No se detectó uso de información futura ni cambio de precio Bid/Ask.

## 2. Sistema completo

B/C con estado `indeterminate_critical_gap` se reportan solo hasta el último tick verificable previo a la brecha. No son resultados completos de octubre. “Cierres” cuenta únicamente operaciones cerradas por el motor, sin liquidaciones artificiales. DD es drawdown máximo de equity hipotética desde el inicio continuo.

| Variante | Slip | Estado | Entradas | Cerradas / abiertas | Gan./perd. | Neto realizado | PF | Expect./op. | R suma / media | DD balance | DD equity | P/L flotante al corte | Añad./omit. vs A |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A original | 0 | complete to last available tick | 56 | 56 / 0 | 27/29 | $-40.10 | 0.943 | $-0.72 | -1.58 / -0.03 | $154.77 | $190.02 | $0.00 | 0/0 |
| B sl tp only | 0 | indeterminate critical gap | 48 | 47 / 1 | 18/29 | $95.43 | 1.121 | $2.03 | 3.98 / 0.08 | $203.98 | $252.76 | $22.44 | 0/8 |
| C break even only | 0 | indeterminate critical gap | 50 | 49 / 1 | 24/25 | $29.15 | 1.046 | $0.59 | 1.12 / 0.02 | $137.62 | $171.22 | $21.78 | 0/6 |
| D trailing only | 0 | complete to last available tick | 55 | 55 / 0 | 22/33 | $-89.04 | 0.896 | $-1.62 | -3.59 / -0.07 | $233.95 | $262.24 | $0.00 | 0/1 |
| A original | 1 | complete to last available tick | 56 | 56 / 0 | 28/28 | $56.36 | 1.078 | $1.01 | 2.21 / 0.04 | $124.40 | $164.67 | $0.00 | 0/0 |
| B sl tp only | 1 | indeterminate critical gap | 48 | 47 / 1 | 18/29 | $64.99 | 1.081 | $1.38 | 2.72 / 0.06 | $210.66 | $259.25 | $22.10 | 0/8 |
| C break even only | 1 | indeterminate critical gap | 50 | 49 / 1 | 25/24 | $50.00 | 1.078 | $1.02 | 2.06 / 0.04 | $144.80 | $178.68 | $21.45 | 0/6 |
| D trailing only | 1 | complete to last available tick | 55 | 55 / 0 | 22/33 | $-96.18 | 0.890 | $-1.75 | -3.90 / -0.07 | $234.33 | $270.16 | $0.00 | 0/1 |
| A original | 2 | complete to last available tick | 56 | 56 / 0 | 26/30 | $-11.51 | 0.985 | $-0.21 | -0.37 / -0.01 | $163.18 | $197.62 | $0.00 | 0/0 |
| B sl tp only | 2 | indeterminate critical gap | 48 | 47 / 1 | 18/29 | $37.67 | 1.046 | $0.80 | 1.49 / 0.03 | $215.30 | $263.70 | $21.12 | 0/8 |
| C break even only | 2 | indeterminate critical gap | 50 | 49 / 1 | 23/26 | $-4.41 | 0.994 | $-0.09 | -0.09 / -0.00 | $178.38 | $212.54 | $21.12 | 0/6 |
| D trailing only | 2 | complete to last available tick | 55 | 55 / 0 | 22/33 | $-134.10 | 0.850 | $-2.44 | -5.37 / -0.10 | $248.02 | $294.74 | $0.00 | 0/1 |
| A original | 5 | complete to last available tick | 55 | 55 / 0 | 21/34 | $-193.40 | 0.775 | $-3.52 | -7.62 / -0.14 | $244.43 | $291.47 | $0.00 | 0/0 |
| B sl tp only | 5 | indeterminate critical gap | 48 | 47 / 1 | 18/29 | $-51.94 | 0.940 | $-1.11 | -1.98 / -0.04 | $236.15 | $280.56 | $20.13 | 0/7 |
| C break even only | 5 | indeterminate critical gap | 49 | 48 / 1 | 19/29 | $-86.20 | 0.882 | $-1.80 | -3.28 / -0.07 | $204.09 | $236.79 | $20.13 | 0/6 |
| D trailing only | 5 | complete to last available tick | 55 | 55 / 0 | 20/35 | $-272.12 | 0.734 | $-4.95 | -10.87 / -0.20 | $368.11 | $414.53 | $0.00 | 0/0 |

### Resultados por mes de cierre

Valores netos hipotéticos y número de cierres. Para B/C, octubre se corta en la brecha y no representa el mes completo.

| Variante | Slip | Sept. n / neto | Oct. n / neto | Estado octubre |
|---|---|---|---|---|
| A original | 0 | 29 / $-99.52 | 27 / $59.42 | complete_to_last_validated_market_tick |
| B sl tp only | 0 | 25 / $-36.57 | 22 / $132.00 | partial_to_last_verified_tick |
| C break even only | 0 | 27 / $-90.24 | 22 / $119.39 | partial_to_last_verified_tick |
| D trailing only | 0 | 28 / $-145.73 | 27 / $56.69 | complete_to_last_validated_market_tick |
| A original | 1 | 29 / $-40.07 | 27 / $96.43 | complete_to_last_validated_market_tick |
| B sl tp only | 1 | 25 / $-52.61 | 22 / $117.60 | partial_to_last_verified_tick |
| C break even only | 1 | 27 / $-59.01 | 22 / $109.01 | partial_to_last_verified_tick |
| D trailing only | 1 | 28 / $-135.28 | 27 / $39.10 | complete_to_last_validated_market_tick |
| A original | 2 | 29 / $-88.18 | 27 / $76.67 | complete_to_last_validated_market_tick |
| B sl tp only | 2 | 25 / $-67.53 | 22 / $105.20 | partial_to_last_verified_tick |
| C break even only | 2 | 27 / $-100.38 | 22 / $95.97 | partial_to_last_verified_tick |
| D trailing only | 2 | 28 / $-157.42 | 27 / $23.33 | complete_to_last_validated_market_tick |
| A original | 5 | 29 / $-126.91 | 26 / $-66.49 | complete_to_last_validated_market_tick |
| B sl tp only | 5 | 25 / $-119.01 | 22 / $67.07 | partial_to_last_verified_tick |
| C break even only | 5 | 26 / $-152.55 | 22 / $66.35 | partial_to_last_verified_tick |
| D trailing only | 5 | 29 / $-169.95 | 26 / $-102.17 | complete_to_last_validated_market_tick |

### Dirección, salidas y gestores en el sistema completo

`BUY` y `SELL` muestran cierres y P/L neto. Las salidas se clasifican como SL inicial, SL dinámico y TP. Los resultados completos por semana UTC están en `full_system_comparison.json` y en cada `system_comparison.json`.

| Variante | Slip | BUY n / neto | SELL n / neto | SL inicial | SL dinámico | TP | Activ. BE | Activ. Trail |
|---|---|---|---|---|---|---|---|---|
| A original | 0 | 33 / $-74.07 | 23 / $33.97 | 27 | 19 | 10 | 29 | 32 |
| B sl tp only | 0 | 27 / $20.53 | 20 / $74.90 | 29 | 0 | 18 | 0 | 0 |
| C break even only | 0 | 28 / $44.03 | 21 / $-14.88 | 22 | 14 | 13 | 28 | 0 |
| D trailing only | 0 | 32 / $-137.52 | 23 / $48.48 | 33 | 10 | 12 | 0 | 38 |
| A original | 1 | 33 / $-15.22 | 23 / $71.58 | 27 | 16 | 13 | 29 | 34 |
| B sl tp only | 1 | 27 / $4.15 | 20 / $60.84 | 29 | 0 | 18 | 0 | 0 |
| C break even only | 1 | 28 / $28.26 | 21 / $21.74 | 22 | 13 | 14 | 28 | 0 |
| D trailing only | 1 | 32 / $-129.02 | 23 / $32.84 | 33 | 9 | 13 | 0 | 36 |
| A original | 2 | 33 / $-36.31 | 23 / $24.80 | 28 | 15 | 13 | 28 | 30 |
| B sl tp only | 2 | 27 / $-10.94 | 20 / $48.61 | 29 | 0 | 18 | 0 | 0 |
| C break even only | 2 | 28 / $11.54 | 21 / $-15.95 | 23 | 12 | 14 | 27 | 0 |
| D trailing only | 2 | 32 / $-147.10 | 23 / $13.00 | 33 | 9 | 13 | 0 | 32 |
| A original | 5 | 32 / $-103.19 | 23 / $-90.21 | 28 | 14 | 13 | 27 | 23 |
| B sl tp only | 5 | 27 / $-59.83 | 20 / $7.90 | 29 | 0 | 18 | 0 | 0 |
| C break even only | 5 | 27 / $-31.66 | 21 / $-54.54 | 23 | 11 | 14 | 26 | 0 |
| D trailing only | 5 | 32 / $-169.38 | 23 / $-102.74 | 35 | 5 | 15 | 0 | 27 |

## 3. Exceso de riesgo después del fill

El volumen se dimensionó al quote previo a la orden y después se aplicó el slippage adverso; por tanto el riesgo efectivo puede superar el 0,25%. La tabla resume las entradas aceptadas de cada sistema; el promedio de exceso se calcula solo entre las entradas que excedieron.

| Variante | Slip | Entradas | Excesos | Exceso medio | Máximo | Riesgo meta medio | Riesgo post-fill medio |
|---|---|---|---|---|---|---|---|
| A original | 0.0 | 56 | 0 (0.0%) | $0.00 | $0.00 | $24.89 | $24.45 |
| B sl tp only | 0.0 | 48 | 0 (0.0%) | $0.00 | $0.00 | $25.04 | $24.62 |
| C break even only | 0.0 | 50 | 0 (0.0%) | $0.00 | $0.00 | $24.99 | $24.55 |
| D trailing only | 0.0 | 55 | 0 (0.0%) | $0.00 | $0.00 | $24.77 | $24.33 |
| A original | 1.0 | 56 | 24 (42.9%) | $0.26 | $0.62 | $24.98 | $24.89 |
| B sl tp only | 1.0 | 48 | 20 (41.7%) | $0.24 | $0.49 | $25.01 | $24.90 |
| C break even only | 1.0 | 50 | 19 (38.0%) | $0.26 | $0.61 | $24.96 | $24.85 |
| D trailing only | 1.0 | 55 | 17 (30.9%) | $0.28 | $0.58 | $24.79 | $24.67 |
| A original | 2.0 | 56 | 36 (64.3%) | $0.43 | $1.31 | $24.89 | $25.06 |
| B sl tp only | 2.0 | 48 | 27 (56.2%) | $0.49 | $1.19 | $24.97 | $25.15 |
| C break even only | 2.0 | 50 | 31 (62.0%) | $0.45 | $1.31 | $24.89 | $25.07 |
| D trailing only | 2.0 | 55 | 35 (63.6%) | $0.45 | $1.27 | $24.74 | $24.93 |
| A original | 5.0 | 55 | 51 (92.7%) | $1.27 | $3.43 | $24.68 | $25.84 |
| B sl tp only | 5.0 | 48 | 45 (93.8%) | $1.16 | $3.29 | $24.85 | $25.93 |
| C break even only | 5.0 | 49 | 47 (95.9%) | $1.23 | $3.40 | $24.78 | $25.95 |
| D trailing only | 5.0 | 55 | 50 (90.9%) | $1.22 | $3.32 | $24.62 | $25.72 |

En A, la frecuencia sube de 0/56 a 24/56 (42,9%), 36/56 (64,3%) y 51/55 (92,7%) al pasar de 0 a 1/2/5 puntos; el exceso medio entre afectados es $0,26 / $0,43 / $1,27 y el máximo $0,62 / $1,31 / $3,43. Esto muestra sensibilidad directa al fill adverso. Para investigar control de ejecución, sería razonable probar lote dimensionado contra un precio de ejecución límite adverso y una desviación máxima que pueda rechazar la orden; ello reduce o evita ciertos fills, pero no garantiza riesgo exacto si el mercado salta el stop o el precio permitido. No se modificó `order_manager.py`.

## 4. Lectura y limitaciones

- La gestión de salidas afecta el resultado aun manteniendo entradas fijas, pero su efecto depende del escenario de slippage. La mejor cifra aislada no identifica una variante confiable.
- En los sistemas completos no hubo entradas añadidas frente a A; hubo entre 1 y 8 omitidas. Por ello el P/L de esos sistemas mezcla salida y distinta selección de entradas. B/C además tienen censura por la brecha; sus métricas no permiten una comparación completa del periodo.
- El retorno flotante y MFE/MAE se calcularon únicamente en la comparación emparejada de entradas originales. No se estiman excursiones de sistemas completos de forma separada.
- Septiembre y octubre ya se usaron para observar la estrategia y esta comparación: es exploratoria, con muestras pequeñas (aprox. 54–56 posiciones por variante/slippage), y no es fuera de muestra.
- Contrato, valor monetario, margen y swap proceden de especificaciones actuales o supuestos. Comisión/fee cero no está verificado como tarifa histórica; tampoco se conocen fills/slippage históricos. P/L y DD son hipotéticos.
- No hay evidencia suficiente para escoger parámetros o desplegar una variante. La tabla completa de resultados por semana, operaciones, stops, eventos de gestión, curvas de balance/equity y hashes están guardados en los archivos por escenario.

## 5. Siguiente validación recomendada

No seleccionar ahora B, C o D. Antes de proponer cambios, recopilar un nuevo periodo cronológico no utilizado para decidir variantes y ampliar la duración a varios meses en los instrumentos con datos fiables. Usar los mismos costes conservadores, completar o excluir los intervalos con ticks incompletos, predefinir una hipótesis por gestor y reportar resultados por slippage, dirección, activo, drawdown y estabilidad temporal. Para confiar en resultados monetarios, obtener tarifas históricas de comisión/swap, especificaciones contractuales por fecha y una hipótesis defendible de slippage. Mantener evaluación fuera de muestra separada de cualquier ajuste.

## Archivos reproducibles

- `manifest.json`: rango, versiones de datos y hashes.
- `assumptions.json` y `validation.json`: supuestos y controles de seguridad.
- `paired_fixed_entries/`: resultados operación por operación y eventos Break Even/Trailing.
- `paired_effects.json`: contrastes emparejados.
- `full_system/` y `full_system_comparison.json`: escenarios completos y comparación de entradas.
- `effective_risk_analysis.json`: exceso post-fill por configuración y slippage.
- Referencia A original: `backtesting/continuous_eurusd_sep_oct_2026_20261116T194223Z/`.
