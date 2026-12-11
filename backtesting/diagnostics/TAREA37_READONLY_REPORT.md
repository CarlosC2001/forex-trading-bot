# Tarea 37 — Validación MT5 de solo lectura

**Fecha de consulta:** 2026-11-17 UTC  
**Alcance:** cuenta y símbolo EURUSD en lectura; sin solicitudes ni cambios de trading.

## Resultado

La conexión Python 3.10–MT5 respondió. Se confirmó el servidor `ICMarketsSC-Demo`, tipo de cuenta DEMO y coincidencia con la identidad autorizada configurada. El login se comprobó en memoria y no se guardó ni imprimió.

La consulta de tick devolvió una marca temporal **7.197,56 segundos (casi dos horas) posterior** al reloj UTC de la consulta. No se corrigió ni se aplicó un offset supuesto. Por ese motivo no se consideró reciente la cotización y se omitieron `order_calc_profit()`, `order_calc_margin()` y el sizing conservador. No hay resultados monetarios calculados ni comparación contractual que presentar.

## Especificaciones actuales observadas

| Propiedad | Valor |
|---|---:|
| Moneda de cuenta | USD |
| EURUSD: moneda base / beneficio / margen | EUR / USD / EUR |
| Tamaño de contrato | 100.000 |
| Digits / Point | 5 / 0,00001 |
| Tick size | 0,00001 |
| Tick value / profit / loss | 1,00 / 1,00 / 1,00 (moneda de cuenta reportada: USD) |
| Volumen mínimo / máximo / paso | 0,01 / 200 / 0,01 lotes |
| Límite de volumen del símbolo | 0 |
| Modo de cálculo / negociación / ejecución | Forex / Full / Market (códigos MT5 0 / 4 / 2) |
| Stops level / freeze level | 0 / 0 puntos |
| Margen libre en la consulta de cuenta | 115,05 USD |
| `symbol_info.spread` | 9 puntos; no contrastado con Bid/Ask por la marca temporal inválida |

Los valores de swap actuales del snapshot fueron `swap_mode=1` (cobro en puntos), `swap_long=-8,019`, `swap_short=1,341` y rollover de tres días en el día 3. Son valores actuales, no tasas históricas verificadas.

## Historial de costes disponible

Se consultaron deals de la cuenta entre 2026-08-01 UTC y 2026-11-17 UTC. La respuesta tuvo 397 registros: 198 BUY, 198 SELL y un registro de balance, excluido del análisis de costes de trading. No aparecieron deals separados de comisión/cargo. Para EURUSD, se recibieron 96 deals de trading y 48 identificadores de posición, con cobertura del 2026-08-14 al 2026-09-30; 91 deals tenían el magic del bot.

Los campos `commission`, `fee` y `swap` estaban disponibles. Totales firmados en USD:

| Deals | Commission | Fee | Swap |
|---|---:|---:|---:|
| EURUSD, todos los magic | 0,00 | 0,00 | -0,02 |
| EURUSD, magic del bot | 0,00 | 0,00 | -0,03 |

Las comisiones y fees cero describen únicamente los campos de esos deals EURUSD; tampoco aparecieron registros separados de tipo comisión/cargo en la historia consultada. No acreditan que la tarifa futura sea cero. La muestra no proporciona una tarifa vigente ni slippage real: los deals contienen fills, pero no el precio solicitado con el que medir la diferencia. El campo de swap del historial representa el swap acumulado al cierre según la definición de MT5; los totales observados no establecen la tasa futura.

## Configuración y seguridad

`TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False` se confirmaron sin cambios. No se llamó a la API de envío, no se consultaron ni modificaron posiciones, y no se leyó ni alteró el latch/estado persistente del bot. La conexión Python se cerró al terminar la consulta; el terminal MT5 no se cerró.

Los mapas de slippage de entrada, slippage al SL y costes siguen vacíos. No se modificaron.

## Bloqueos antes de validar sizing en MT5

1. Resolver con evidencia la discrepancia temporal del tick vivo y confirmar Bid/Ask recientes; no aplicar GMT+2/GMT+3 por suposición.
2. Obtener/configurar presupuestos explícitos de slippage de entrada y ejecución del SL por símbolo.
3. Obtener/configurar comisiones y fees explícitos vigentes por lote y en moneda de cuenta. El histórico de cero no basta para declarar cero.
4. Definir cómo se tratará el swap/carry: no está incluido en el mapa de comisión/fee ni en el riesgo inicial del contrato actual.
5. Repetir después, con autorización y un tick temporalmente válido, las valoraciones BUY/SELL, escenarios 0/1/2/5 puntos, margen, comparación del contrato y rechazo por lote mínimo.

Con la evidencia actual, el contrato no está validado contra el precio actual de MT5 y **no está listo para activarse en DEMO**. La conexión e identidad sí quedaron verificadas.

## Registros

- `mt5_readonly_20261117T190930Z`: consulta de identidad y tick; bloqueo seguro por timestamp futuro.
- `mt5_readonly_20261117T191055Z`: lectura independiente de especificaciones e historial de deals, sin volver a consultar el tick ni valorar precios.
- Ambos procesos se mantuvieron bajo 90 segundos y 512 MiB; el supervisor no tuvo que terminarlos.
- Un intento anterior terminó antes de inicializar MT5 por un error de preparación de carpeta; no hizo consultas.

## Referencia de API

La documentación oficial indica que `order_calc_profit()` y `order_calc_margin()` devuelven valores en la moneda de la cuenta; define `SYMBOL_TIME_MSC` como milisegundos desde Unix epoch y `DEAL_SWAP` como swap acumulado al cierre: [order_calc_profit](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcprofit_py), [order_calc_margin](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercalcmargin_py), [propiedades de símbolos](https://www.mql5.com/en/docs/constants/environment_state/marketinfoconstants), [propiedades de deals](https://www.mql5.com/en/docs/constants/tradingconstants/dealproperties).
