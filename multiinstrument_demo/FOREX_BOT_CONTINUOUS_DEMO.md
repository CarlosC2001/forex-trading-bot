# Forex Bot · DEMO multiinstrumento continua

**Preparado para preflight. Las entradas siguen desactivadas.** La implementación se mantiene en la copia aislada `multiinstrument_demo`. La prueba GBPUSD anterior y sus archivos conservan su propio proceso, estado y autorización. En esta entrega la transición se probó con mocks. El estado de la cuenta conectada y cualquier operación de la prueba anterior se verificarán en el preflight local.

## Qué cambia

- Un único gestor analiza las velas M15 recién cerradas de los cinco símbolos. Las entradas se deciden en serie sobre la misma cuenta. Se conserva la estrategia, sus filtros, SL/TP y las reglas de Break Even y Trailing.
- El perfil continuo permite nuevas operaciones después de un cierre conciliado y ante una nueva señal elegible. La reserva persistente impide repetir un intento de un símbolo y vela. Se mantienen el 0,25 % por operación, 1 % agregado, tres posiciones simultáneas y 1 % de pérdida diaria.
- La atribución compara los deals de apertura y salida, el volumen restante y el identificador de posición. Así se recupera una exposición parcial comprobable y se conserva el cooldown por símbolo y dirección tras reiniciar. Una exposición añadida por otra orden requiere intervención. Las modificaciones de SL con respuesta incierta se guardan antes del envío y esperan confirmación del bróker. No se repite una solicitud incierta.
- El launcher exige la cuenta autorizada ICMarketsSC-Demo Standard/USD, un terminal original ya abierto en la misma sesión de Windows y permisos explícitos. El namespace de la plantilla debe coincidir con la identidad DEMO previamente vinculada. La autorización anterior de GBPUSD no habilita símbolos en el perfil nuevo. `ALLOW_REAL_TRADING=False` se exige desde el arranque y la identidad DEMO se comprueba junto al envío.
- El reloj contrasta UTC con una fuente independiente y renueva su referencia. Los calendarios, swaps, costes y semántica horaria de los deals se validan por vigencia. Se puede reemplazar de forma atómica la evidencia del perfil durante la observación, conservando el mismo conjunto de símbolos y permisos. Un cambio de alcance requiere un nuevo preflight. El horizonte de financiación es una cobertura y no dispara cierres.
- Los informes de operaciones, señales y estados pertenecen al namespace nuevo en esta carpeta. El archivo de diagnóstico `multi_demo.log` rota y registra bloqueos, fills y valoraciones conservadoras. Las protecciones adjuntas al bróker continúan durante desconexiones. El gestor intenta volver a enlazar el mismo proceso MT5. Si el terminal original se sustituye, el operador debe volver a validar el arranque.

## Estado por instrumento

| Instrumento | Estado para entradas continuas | Dato que falta antes de habilitar |
|---|---|---|
| GBPUSD | Primer candidato para el preflight. Los escenarios archivados justifican seguir con la valoración. | Conciliar la prueba anterior y renovar calendario, cotización, costes y financiación. Comprobar el mínimo con el SL y equity vigentes. |
| USDJPY | Segundo candidato. La valoración de precio y swap en modo puntos utiliza las funciones monetarias de MT5 en USD. | Confirmar costes, cobertura de swap por dirección, sesiones, conversión y margen al evaluar la señal. |
| EURUSD | Perfil preparado para Bid/Ask vivo de la DEMO Standard. | Confirmar condiciones propias y vigentes. Los ticks históricos Raw y sus epochs de servidor requieren tratamiento específico para simulación y no se usan para ejecutar. |
| XAUUSD | Bloqueado por costes y riesgo en los escenarios archivados. | Los 52 SL archivados evaluados con la referencia de USD 1.000 excedieron el presupuesto solo por precio. Cualquier futuro candidato necesita valoración nueva, swap y margen completos. |
| BTCUSD | Bloqueado por falta de cotización utilizable y financiación verificada. | Selección a cargo del operador, reloj, margen, calendario y valoración del modo de financiación. La implementación admite swap en puntos y rechaza el modo 5 observado anteriormente. |

El lote mínimo no se presume viable con USD 1.000. En cada señal el gestor valida Bid/Ask, contrato, paso de volumen, SL/TP, spread, riesgo efectivo, margen adverso, comisiones, provisiones y financiación. Una provisión solo sirve como hipótesis explícita y aprobada para la DEMO. Ninguna equivale a una tarifa garantizada. [Evidencia de mercado](../FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Riesgo archivado](../FOREX_BOT_TASK58_READINESS.md) · [Caso de EURUSD](../FOREX_BOT_TASK55_REPORT.md)

## Transición y condiciones de arranque

1. Detener la admisión de nuevas entradas desde la sesión GBPUSD anterior siguiendo su procedimiento. Si existe exposición, orden pendiente, cierre ambiguo o falta historial, conservar su supervisión y aplazar el despliegue. Al terminar, mantener intactos el registro original y los latches. Evitar relanzar el supervisor anterior mientras el perfil continuo esté en uso.
2. Completar una copia local de `MULTI_DEMO_PROFILE.json` con el namespace de la DEMO vinculada, sin copiar credenciales ni estados. `deal_clock` requiere `source`, `valid_from_utc`, `valid_until_utc`, `query_offset_hours` y `deal_offset_hours` verificados para la consulta y los deals. Cada símbolo autorizado necesita `calendar` con las sesiones y rollovers fechados, `swap_snapshot` con `BUY`, `SELL`, `mode`, `triple_day`, `source`, `as_of_utc` y `valid_until_utc`, `costs` según `config.py` y ambos presupuestos de deslizamiento. El calendario fechado tiene una vigencia máxima de 24 horas. Los valores de la plantilla permanecen vacíos y todas las entradas están desmarcadas.
3. Ejecutar el preflight de solo lectura. Comprueba procesos, posiciones y órdenes, estado persistente y los deals que prueban el cierre anterior. Si falta rastro local del intento, busca ejecuciones recientes de GBPUSD del gestor anterior. Solo tras confirmar transición, reloj, exposición, costes y sesión se marcan las entradas de los símbolos autorizados. Ejecutar el mismo preflight con ese perfil antes de activar. El presupuesto del lote mínimo se calcula con el SL de cada señal válida.
4. Activar una sola instancia con el perfil validado. El launcher comprueba de nuevo la transición y exige activación explícita. El candado SQLite excluye dos gestores nuevos con el mismo namespace. El launcher GBPUSD original no comparte ese candado. Por eso el nuevo comprueba la presencia del proceso y cambios en su estado antes de iniciar y antes de enviar. La operación segura requiere mantener el launcher anterior detenido. El cierre experimental de 12 horas sigue reservado al perfil GBPUSD original con su autorización y no se aplica en este perfil continuo.
5. Para detener el gestor continuo, usar `-RequestStop` en otra consola. El marcador `STOP_MULTI_DEMO` bloquea las entradas y deja la supervisión hasta que los cierres y las órdenes queden conciliados. Una solicitud incierta puede exigir intervención de operador. Mantener los registros de intento y los latches al reiniciar. El marcador de parada solo se retira al decidir conscientemente reanudar un proceso ya conciliado.

## Comando PowerShell

Desde la sesión local de Windows donde está abierto el terminal, usar la misma carpeta de trabajo para el preflight y el arranque. El primer comando del segundo bloque es **solo de lectura**.

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
```

```powershell
.\run_multi_demo.ps1 -ProfilePath .\MULTI_DEMO_PROFILE.json
```

Este comando arranca el gestor tras completar y validar la transición y el perfil autorizado.

```powershell
.\run_multi_demo.ps1 -ProfilePath .\MULTI_DEMO_PROFILE.json -ActivateDemo
```

Este comando solicita la parada controlada.

```powershell
.\run_multi_demo.ps1 -RequestStop
```

## Archivos y verificación

**49 pruebas aprobadas con mocks en Python 3.10.** Se validó la sintaxis del launcher PowerShell y de los 21 archivos Python de la copia. Estrategia, indicadores, filtro de sesión y supervisores reutilizados coinciden con sus originales.

- `run_multi_demo.ps1` selecciona el terminal existente y ejecuta el launcher local. `continuous_demo.py` aplica el perfil en memoria, realiza el preflight y arranca el gestor único cuando se solicita.
- `MULTI_DEMO_PROFILE.json` contiene los cinco perfiles sin entradas habilitadas. `main.py`, `config.py`, `multi_demo.py`, `order_manager.py`, `position_manager.py` y `trade_manager.py` integran la validación y la recuperación con los módulos existentes.
- `tests/test_continuous_demo.py` y `tests/test_multi_demo.py` cubren el arranque, transición, riesgo de cartera y diario, tres posiciones, operaciones consecutivas, persistencia, cierre parcial, pérdida de reloj y confirmación de una solicitud incierta.

