# Tarea 68 · Conciliación GBPUSD y transición DEMO multiinstrumento

**La apertura y el registro de riesgo están acreditados por los archivos locales. El cierre completo sigue pendiente de confirmación mediante el próximo preflight de solo lectura.** El cambio permite conciliar un cierre manual acreditado aun cuando el gestor anterior haya dejado el riesgo registrado. El proceso conserva los archivos originales y el intento único previo.

## Causa del bloqueo y evidencia

`verify_handover()` devolvía `legacy_work_or_position_risk_pending` en cuanto encontraba un `risk_data` no vacío. En esta cuenta, `pending_orders` contiene `{}` y `risk_data` tiene un único registro vinculado a la apertura. Además, el intento quedó en `filled_protected` y el controlador temporal en `tracking`. Ambos estados corresponden a la última observación del gestor anterior, previa al cierre manual informado.

| Elemento | Evidencia disponible |
|---|---|
| Apertura GBPUSD | BUY de 0,01 lote a 1,30411 el 23 de noviembre de 2026 a las 20:00:02.583 de Bogotá, equivalente al 24 de noviembre a las 01:00:02.583 UTC. |
| Atribución | Orden de entrada, ticket de posición e identificador de posición 2115316551. Deal de apertura 1701204932. El intento, la base temporal y el estado de riesgo coinciden. |
| Protecciones y riesgo | SL inicial 1,30314 y TP inicial 1,30578. Riesgo estimado tras el fill de USD 1,61 frente al presupuesto de USD 2,50. Conciliación de apertura `fill_reconciled_within_budget`. |
| Solicitudes persistentes | `.claimed` presente. `.locked` ausente. El estado conservador registra `broker_send_started=false`. El controlador temporal registra `submission_started=false` y su auditoría contiene la validación de entrada y el inicio de seguimiento. |
| Cierre comunicado | El usuario indica cierre manual a 1,30459 y resultado mostrado de +USD 0,48. Los archivos locales no contienen el deal de salida. Faltan confirmar volumen, motivo, costes, resultado neto y ausencia de exposición residual mediante MT5. |
| Identidad | El perfil coincide con el namespace DEMO autorizado. Se mantuvieron los cinco indicadores `entries` desactivados. |

## Método de conciliación

1. El preflight valida la identidad ICMarketsSC-Demo autorizada, los permisos del terminal y la ausencia de otro gestor. Comprueba posiciones y órdenes antes de consultar el historial. Cualquier orden pendiente del gestor anterior, exposición no atribuida o estado inaccesible conserva el bloqueo.
2. Lee los JSON y el temporizador SQLite por el namespace autorizado. Abre la base original en modo inmutable y exige que carezca de archivos de transacción pendientes. Comprueba el vínculo entre intento, `.claimed`, orden, deal, ticket, identificador de posición, historial de auditoría y riesgo después del fill.
3. Reutiliza la atribución existente sobre `history_deals_get(position=...)`. Exige que los deals acrediten la misma apertura y que las salidas opuestas cubran exactamente el volumen abierto. El cierre manual se reconoce por el motivo comunicado por el bróker. La ausencia del deal, el cierre parcial, la mezcla de exposición, los identificadores contradictorios y las solicitudes inciertas conservan el bloqueo.
4. Revalida exposición, identidad y huellas SHA-256 antes de aceptar la evidencia. Un cambio durante la lectura exige repetir la conciliación. Si el cierre manual queda probado, registra `manual_close_reconciled`, volumen, precios, importes de los deals y neto calculado. Repetir el preflight vuelve a comprobar los mismos hechos sin crear operaciones ni cambiar estados.

`risk_data` se conserva como evidencia histórica cuando el cierre está probado. La transición no requiere una migración ni una modificación persistente. Si el preflight descubre una discrepancia que requiera intervención, se mantiene el bloqueo. Cualquier actualización futura del estado heredado requerirá autorización expresa y un respaldo verificable con SHA-256 de los archivos pertinentes.

## Excepción Odoo 17

La excepción anterior se apoyaba en el nombre del servicio, una subcadena de su ruta y el PID del padre. La corrección exige el servicio registrado `odoo-server-17.0`, el wrapper NSSM, el intérprete privado y `server/odoo-bin` de la misma instalación bajo Program Files. Contrasta los ejecutables observados, relación directa padre–hijo, tiempos de creación y vigencia de ambos PID contra el servicio en ejecución. La excepción se aplica cuando se deniega leer la línea de comandos. Una línea de comandos identificada como Forex Bot conserva el bloqueo, incluso si usa el Python de Odoo. Un Python inaccesible sin esa evidencia también bloquea.

Se pudieron contrastar las rutas de la instalación y del servicio en el registro local. El entorno de Codex recibió acceso denegado al consultar el estado del servicio en Windows. La comprobación del proceso en ejecución queda para el preflight local desde la sesión del operador. Las pruebas de Odoo usaron mocks. El servicio quedó intacto.

## Archivos y pruebas

- [continuous_demo.py](continuous_demo.py) contiene la conciliación de solo lectura y la comprobación reforzada de Odoo.
- [test_continuous_demo.py](tests/test_continuous_demo.py) cubre cierre manual, riesgo histórico, estados contradictorios, volúmenes, tickets, órdenes, cambio de cuenta, reinicio, reejecución, Odoo y gestores concurrentes.
- **26 pruebas dirigidas aprobadas en Python 3.10**, con mocks y archivos temporales. Se probó también una copia temporal de los registros reales de apertura con un deal de salida simulado a partir de los datos comunicados. El resultado fue `manual_close_reconciled`. Las huellas de los archivos originales se conservaron. Ese ensayo comprueba el formato y la lógica. El deal real de salida todavía debe obtenerse del bróker.
- Se verificaron la sintaxis y la configuración segura. `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False`, `ENABLE_DEMO_TIME_LIMIT=False` y `ENABLE_MULTI_DEMO=False`. Los cinco instrumentos siguen con `entries=false`. Estrategia, límites de riesgo y gestores de salida permanecen intactos.

## Próximo preflight de solo lectura

Ejecutar desde la sesión local de PowerShell donde está abierto MT5 con la cuenta DEMO vinculada.

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
.\run_multi_demo.ps1 -ProfilePath .\MULTI_DEMO_PROFILE.json
```

Antes del arranque debe constar el cierre acreditado en el historial del bróker, sin exposición residual, órdenes ni solicitudes inciertas. Además, cada símbolo que se proponga habilitar requiere datos vigentes de reloj, sesión, costes, financiación y valoración del lote mínimo. La autorización operativa multiinstrumento es independiente de la prueba GBPUSD. Este trabajo se realizó sin consultas reales a MT5, sin enviar órdenes y sin iniciar el bot.

