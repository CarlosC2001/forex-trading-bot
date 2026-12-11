# Forex Bot — sensibilidad de sizing preventivo

Resultados offline e hipotéticos. El spread proviene de Bid/Ask y no se volvió a descontar.
La comisión alternativa de $3,50 por lote y lado es solo un overlay estático y no es una tarifa histórica verificada.
El modo actual de cálculo se reprodujo y contrastó con los artefactos guardados antes del cambio.

| Periodo | Slippage | Modelo | Entradas aceptadas | Cerradas | Abiertas/indeterminadas | Neto hipotético | PF neto | DD equity | Overshoot SL modelado | Comisión $3,50/lado (overlay) |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| july_august_2026 | 0 | current_quote | 52 | 52 | 0 | -99.64 | 0.8703509161820593 | 291.46 | 0 | -234.04 |
| july_august_2026 | 0 | adverse_execution_budget | 52 | 52 | 0 | -79.88 | 0.879952883011957 | 247.86 | 0 | -195.59 |
| july_august_2026 | 1 | current_quote | 52 | 52 | 0 | -137.30 | 0.825421782325992 | 308.56 | 40 | -271.28 |
| july_august_2026 | 1 | adverse_execution_budget | 52 | 52 | 0 | -114.91 | 0.8316937684550186 | 264.66 | 0 | -230.34 |
| july_august_2026 | 2 | current_quote | 49 | 49 | 0 | -87.06 | 0.885087849441291 | 320.01 | 48 | -212.64 |
| july_august_2026 | 2 | adverse_execution_budget | 49 | 49 | 0 | -70.27 | 0.8929163841033682 | 274.53 | 0 | -178.49 |
| july_august_2026 | 5 | current_quote | 48 | 48 | 0 | -281.33 | 0.6644779236802 | 426.18 | 48 | -404.46 |
| july_august_2026 | 5 | adverse_execution_budget | 48 | 48 | 0 | -240.07 | 0.6693088273188303 | 371.19 | 0 | -345.98 |
| september_october_2026 | 0 | current_quote | 56 | 56 | 0 | -40.10 | 0.9433550792987426 | 190.02 | 0 | -162.88 |
| september_october_2026 | 0 | adverse_execution_budget | 56 | 56 | 0 | -38.17 | 0.9394411071575641 | 170.75 | 0 | -145.27 |
| september_october_2026 | 1 | current_quote | 56 | 56 | 0 | 56.36 | 1.0778498484738928 | 164.67 | 38 | -66.98 |
| september_october_2026 | 1 | adverse_execution_budget | 56 | 56 | 0 | 46.43 | 1.0722154545461993 | 149.20 | 0 | -61.02 |
| september_october_2026 | 2 | current_quote | 56 | 56 | 0 | -11.51 | 0.9849269661038001 | 197.62 | 52 | -134.22 |
| september_october_2026 | 2 | adverse_execution_budget | 56 | 56 | 0 | -14.84 | 0.9781647145741035 | 178.72 | 0 | -121.94 |
| september_october_2026 | 5 | current_quote | 55 | 55 | 0 | -193.40 | 0.7751507608578858 | 291.47 | 55 | -313.66 |
| september_october_2026 | 5 | adverse_execution_budget | 55 | 55 | 0 | -180.79 | 0.7640766640573754 | 261.82 | 0 | -285.58 |
| november_2026_available | 0 | current_quote | 7 | 7 | 0 | 139.67 | 3.7698985503046596 | 53.30 | 0 | 126.16 |
| november_2026_available | 0 | adverse_execution_budget | 7 | 7 | 0 | 124.87 | 3.7097240206999023 | 49.08 | 0 | 112.83 |
| november_2026_available | 1 | current_quote | 7 | 7 | 0 | 135.35 | 3.6299787692197474 | 54.33 | 6 | 121.84 |
| november_2026_available | 1 | adverse_execution_budget | 7 | 7 | 0 | 121.05 | 3.5743123816065165 | 50.02 | 0 | 109.01 |
| november_2026_available | 2 | current_quote | 7 | 7 | 0 | 133.53 | 3.5432184662907993 | 55.36 | 6 | 120.02 |
| november_2026_available | 2 | adverse_execution_budget | 7 | 7 | 0 | 119.43 | 3.4900796757680435 | 50.96 | 0 | 107.39 |
| november_2026_available | 5 | current_quote | 7 | 7 | 0 | 125.35 | 3.253503135930302 | 55.25 | 7 | 111.84 |
| november_2026_available | 5 | adverse_execution_budget | 7 | 7 | 0 | 112.10 | 3.2074517389784902 | 50.90 | 0 | 100.06 |

## Oportunidades de entrada

- **july_august_2026, 0 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **july_august_2026, 1 punto:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **july_august_2026, 2 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **july_august_2026, 5 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **september_october_2026, 0 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **september_october_2026, 1 punto:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **september_october_2026, 2 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **september_october_2026, 5 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **november_2026_available, 0 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **november_2026_available, 1 punto:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **november_2026_available, 2 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.
- **november_2026_available, 5 puntos:** conservador añadió 0 entradas y dejó fuera 0 frente al modelo actual. En estas muestras no cambió el conjunto de entradas aceptadas; sí bajó el lote.

## Lectura y límites

- Presupuesto conservador: 5 puntos adversos en la entrada más 5 puntos adversos al ejecutar el SL, incluidos el spread observado por lados ejecutables y las comisiones/fees definidas en cada escenario.
- Se mantiene el riesgo por operación de 0,25%, el agregado de 1%, máximo tres posiciones y pérdida diaria de 1%.
- El lote mínimo se rechaza cuando excede el presupuesto; el lote se redondea hacia abajo al paso del símbolo.
- El riesgo posterior al fill mide el SL nominal. La exposición de salida añade el slippage del SL y costes; la pérdida realizada puede superarla por saltos o ejecución más adversa.
- El stop con presupuesto de 5 puntos no limita gaps ni slippage mayor; estos excesos se registran y no se consideran cubiertos.
- El overlay de comisión no recalcula tamaño, equity ni entradas y por ello no representa un replay completo con comisión.
- Contrato, tick value, margen, volumen y swaps se toman de los modelos ya declarados; las especificaciones actuales no prueban los valores históricos.
- Las ventanas son experimentos independientes con $10.000 sintéticos cada una; no se concatenan balances entre ellas.

Estado de seguridad registrado: TRADING_MODE=signals; ALLOW_REAL_TRADING=False; main.py y MT5 no usados.
