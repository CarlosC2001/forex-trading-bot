# Tarea 44 — vinculación DEMO y protecciones

Fecha: 2026-11-17 UTC

## Resultado de acceso

Desde el proceso de Codex, `Get-Process terminal64` no encontró el terminal del escritorio. No se llamó a `mt5.initialize()` ni a ninguna API MT5 desde este entorno. Por ello, esta entrega no afirma haber verificado la nueva cuenta, su balance/equity, margen, exposición ni cotización.

Se preparó [run_tarea44_local.ps1](run_tarea44_local.ps1) y [tarea44_bind_demo_readonly.py](tarea44_bind_demo_readonly.py). El wrapper requiere que ya exista exactamente un `terminal64.exe`, usa Python 3.10 del equipo, conserva límites externos de 90 s y 512 MiB y solo termina el auxiliar Python si excede un límite. No inicia ni cierra MT5. El sondeo no imprime el login. Si verifica DEMO, servidor, USD, identidad distinta, cero posiciones y órdenes, cotización calibrada y confirmación local `VINCULAR`, actualiza `EXPECTED_ACCOUNT_LOGIN` y el namespace de estados; conserva la identidad anterior en `PREVIOUS_DEMO_ACCOUNT_LOGIN`. No migra archivos ni latches. Si una condición falla, no escribe la configuración.

Comando local preparado:

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea44_local.ps1'
```

## Aislamiento de cuenta

Se añadió `ACCOUNT_STATE_NAMESPACE`, un hash de servidor e identidad, que determina nombres distintos para los estados de intento único, riesgo conservador, órdenes pendientes, pérdida diaria y riesgo inicial. Los archivos previos no se borran ni copian. `trading_authorized()` rechaza DEMO si el namespace no corresponde a la identidad configurada. Hasta ejecutar el sondeo local, `ACCOUNT_STATE_NAMESPACE` permanece vacío y la configuración conserva la identidad anterior; el modo `demo` quedaría bloqueado por esta comprobación.

La cuenta anterior no se autoriza por la variable histórica: solo `EXPECTED_ACCOUNT_LOGIN` y `EXPECTED_SERVER` autorizan. Después de vincular la nueva cuenta, su hash dirige a archivos vacíos independientes y las marcas anteriores quedan intactas.

## Swap

El contrato ahora exige una reserva por símbolo y dirección (`BUY`/`SELL`), en moneda de cuenta, positiva, con número de rollovers, horizonte en horas, fuente, timestamp UTC reciente y confirmación explícita de que considera el rollover triple. También exige cobertura de al menos `floor(horizonte/24)+1` rollovers. Si falta un dato, no se dimensiona la entrada.

El supervisor revisa el tiempo abierto de las posiciones del bot y el swap acumulado que reporte MT5. Al vencer el horizonte o agotarse la reserva, activa el latch persistente y alerta; no cierra la posición. El bucle sigue atendiendo la supervisión existente de Break Even y Trailing. Si no puede leer la posición o su swap, bloquea nuevas entradas. El monitor usa el horizonte de tiempo declarado y el swap acumulado del bróker; no reconstruye por sí mismo el calendario exacto de cada rollover.

`CONSERVATIVE_RISK_EXECUTION_COSTS` continúa vacío porque no hay tasas actuales verificadas para esta cuenta. La referencia Standard publicada es USD 0 de comisión por lote y lado; el Standard añade su margen al spread, que se recoge de Bid/Ask y no se cuenta dos veces. [FAQ oficial de IC Markets](https://www.ic.com/en/help-resources/help-centre). Los fees adicionales no están confirmados para la cuenta; los términos del bróker indican que los cargos aplicables se divulgan en la plataforma o sitio. [Términos de IC Markets Global](https://cdn.icmarkets.com/uploads/FSA/IC%20Markets%20Terms%20%26%20Condition%20FSA.pdf). Sin fees explícitos y reserva swap vigente, el sizing rechaza.

## Capital

USD 1.000 produciría un presupuesto aritmético de USD 2,50 al 0,25 %. La cifra es el capital reportado por el usuario, no una lectura de MT5 desde esta sesión. La consulta local calculará margen para el lote mínimo y pérdidas brutas para tres distancias SL derivadas del ATR de velas M15 cerradas y del multiplicador original; aplicará los dos buffers de 5 puntos. Esos cálculos no bastan para declarar una entrada aceptable mientras sigan desconocidos fees y swap.

## Pruebas y configuración

Pasaron 21 pruebas específicas con mocks: namespace e identidad anterior, fees/swap desconocidos, dirección de la reserva, cobertura de rollover, reserva caducada/agota, rechazo por equity/lote mínimo y margen, fill y fill parcial, incertidumbre persistente, latch de intento único tras reinicio, DEMO anterior rechazado, REAL rechazado y `signals` sin envío. El sondeo Python y el wrapper PowerShell pasaron análisis sintáctico; no se ejecutaron.

La configuración actual se mantiene en `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False` y `ENABLE_CONSERVATIVE_RISK=False`. Se conservaron riesgo 0,25 %, agregado 1 %, máximo general 3 posiciones y pérdida diaria 1 %. No se ejecutó `main.py`, no se conectó a MT5 desde Codex y no se enviaron órdenes.

## Bloqueos pendientes

1. Ejecutar una vez el comando PowerShell local para verificar la identidad nueva, equity, margen, ausencia de posiciones/órdenes y cotización. La vinculación solo se guarda si pasa todos los controles y se confirma el terminal visible.
2. Obtener fees adicionales aplicables, tasas swap EURUSD actuales y una reserva BUY/SELL con horizonte de tenencia que incluya rollover triple. No se deben introducir ceros supuestos.
3. Revisar los importes de riesgo/margen devueltos por la consulta local. Hasta resolver costes, el mapa vacío mantendrá bloqueadas las entradas.
