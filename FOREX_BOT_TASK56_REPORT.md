# Tarea 56 — Timeout de MT5 y diagnóstico de cuatro instrumentos

**Resultado.** El intento original falló en la conexión local entre Python y MT5. Los archivos no permiten identificar qué provocó el timeout. El comando preparado hace un solo intento de conexión instrumentado y, si valida la cuenta, utiliza esa misma sesión para GBPUSD, USDJPY, XAUUSD y BTCUSD.

## Comparación con Tareas 44 y 50

| Comprobación | Tarea 50, exitosa | Tarea 54, fallida |
|---|---|---|
| Terminal | Un terminal64.exe ya abierto en la sesión del escritorio. El wrapper tomó su ruta y la pasó explícitamente a MT5 | Misma selección por proceso y sesión. El valor concreto de la ruta no se guardó en ninguno de los dos intentos comparados |
| Python y arranque | Intérprete con ruta fija, ejecución del archivo de diagnóstico con -u. Los dos registros indican Python 3.10.11 y API MetaTrader5 5.0.6231 | Intérprete resuelto desde LOCALAPPDATA, ejecución con -u -B -m desde el proyecto. El intento guardado no permite verificar la ruta final, versión exacta del intérprete o versión de la API |
| Inicialización | Ruta explícita y timeout interno de 10.000 ms, sin parámetros de login, contraseña o servidor. Las dos llamadas terminaron en unos 0,139 s y 0,003 s | Misma llamada y timeout interno. El resumen registra initialize_failed y −10005 antes de verificar la cuenta |
| Límite externo | 90 s, 512 MiB de working set | 90 s, 512 MiB de working set o memoria privada y salida supervisada de 4 MiB. La evidencia no muestra que actuara el supervisor externo |
| Evidencia al terminar | Etapas de inicio, conexión, identidad y cierre de la API guardadas en los dos intentos | Inicio a las 03:50:07.003714 UTC del 19 de noviembre, más el resumen de error. stdout y stderr vacíos. Sin verificación de cuenta, cotizaciones ni especificaciones |

La Tarea 44 también usó la ruta del terminal ya abierto y el Python de ruta fija, con un timeout interno de 8.000 ms. El fallo de la Tarea 54 ocurrió incluso con un límite interno mayor que el de la Tarea 44 y con el mismo que el de la Tarea 50. El arranque como módulo y la resolución de Python son diferencias verificables. El registro histórico no demuestra que afectaran a IPC. El código −10005 corresponde a un timeout interno de IPC. No hay evidencia de rechazo de cuenta o de fallo del bróker. [Registro T50, primera ejecución](backtesting/diagnostics/tarea50_runs/20261118T171737Z_fcb951d6/stages.jsonl) · [Registro T50, segunda ejecución](backtesting/diagnostics/tarea50_runs/20261118T173147Z_8cbad6c7/stages.jsonl) · [Resumen original T54](backtesting/diagnostics/tarea54_runs/20261119T035002Z_c8a4dab13c4b4376b82bff2d7811d734/summary.json) · [Códigos de error de MetaQuotes](https://www.mql5.com/en/docs/python_metatrader5/mt5lasterror_py)

### Verificación local posterior

PowerShell mostró el terminal en la sesión 7, en C:\Program Files\MetaTrader 5\terminal64.exe, con Responding=True. Esa propiedad comprueba la respuesta de la interfaz. El resultado no comprueba el canal que usa initialize() ni describe su estado en el intento anterior. [Microsoft, Process.Responding](https://learn.microsoft.com/en-us/dotnet/api/system.diagnostics.process.responding?view=netframework-4.8)

Se contrastó el diario local del perfil cuya instalación de origen coincide con la ruta indicada. El 18 de noviembre, hora de Bogotá, el inicializador comenzó a las 22:50:07 y el archivo de resultado se escribió a las 22:50:18. El diario no contiene entradas de IPC, Python o initialize en los dos días examinados. Su primera anotación de cierre próxima al incidente es de las 22:52:41, posterior al fallo. El diario no permite atribuir el timeout a ese cierre. El registro de aplicaciones de Windows no estuvo disponible desde el entorno de Codex por falta de acceso.

No se encontró un defecto adicional que justifique cambiar el código o los límites. Se conserva el lanzador probado anteriormente y la próxima ejecución registrará el entorno y la etapa exactos.

## Cambios aplicados

- El wrapper reutiliza la ruta fija de Python 3.10 de la Tarea 50. Requiere un solo terminal abierto en la sesión actual y pasa al auxiliar su PID, ruta y hora de creación. Python vuelve a comprobar esos datos y la vida del proceso antes de intentar IPC.
- La API de MT5 puede iniciar el terminal por sí misma. El auxiliar se incorpora a un Job Object de Windows de un solo proceso, sin permiso de separar procesos hijos, para impedir que abra otro terminal como hijo. Solo el auxiliar pertenece al Job Object. Si la comprobación o el límite de Windows fallan, se registra la etapa y termina antes de llamar a initialize(). [MetaQuotes, comportamiento de initialize](https://www.mql5.com/en/docs/python_metatrader5/mt5initialize_py) · [Microsoft, Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) · [Microsoft, límite de procesos activos](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information)
- Se mantienen **10 s internos** para comparar con la Tarea 50 y **90 s externos** para todo el auxiliar, con supervisión de 512 MiB y 4 MiB de archivos. Ante timeout externo, pérdida del terminal o exceso de recursos, PowerShell solicita terminar solo el auxiliar y espera hasta 2 s para confirmar. El informe del supervisor registra si se confirmó la terminación.
- El registro initialize.jsonl identifica el intérprete, la API, el terminal, las etapas y la duración de initialize(). Si vuelve el −10005, el resumen lo marca como ipc_timeout y ningún símbolo se consulta. Si conecta, sigue el control de identidad ICMarketsSC-Demo, cuenta DEMO, USD y namespace. Solo una identidad válida permite consultar símbolos. Un fallo aislado se registra y no obliga a repetir la conexión. Los informes ya escritos se conservan si una llamada nativa bloquea el auxiliar.

La prueba mínima está integrada en el arranque del mismo diagnóstico. Un fallo de la verificación de Windows, de importación o de IPC se distingue de un fallo posterior de identidad, referencia UTC o datos de mercado. Un nuevo −10005 permitiría localizar la etapa y el entorno con mayor precisión, pero no identificaría por sí solo su causa de fondo.

## Ejecución local preparada

Usar PowerShell del escritorio con la cuenta autorizada abierta en MT5. Esta tarea preparó el comando y lo dejó pendiente de una única ejecución autorizada.

```powershell
& 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\backtesting\diagnostics\run_tarea54_local.ps1'
```

Cada intento guarda evidencia en un directorio nuevo bajo backtesting/diagnostics/tarea54_runs. Revisar initialize.jsonl para IPC y versiones, supervisor.json si actuó un límite, summary.json para identidad y estados por símbolo, y los JSON individuales cuando existan. Ni la contraseña ni el login se incluyen en el resumen.

## Qué debe devolver la lectura por símbolo

| Símbolo | Resultado esperado si el terminal y el mercado permiten la consulta | Pendiente aunque conecte |
|---|---|---|
| GBPUSD | Especificaciones, cotización viva, comparación de pequeñas ventanas históricas, offset candidato y margen y pérdida bruta de un lote mínimo para BUY y SELL | Confirmar base de precios y reloj históricos, costes y reserva de carry. Explicar la diferencia OHLC del histórico guardado |
| USDJPY | La misma evidencia y valoración del lote mínimo en USD desde un contrato con moneda de beneficio JPY | Acreditar conversión y costes históricos por periodo y aclarar las discrepancias OHLC |
| XAUUSD | Especificaciones, niveles de stops, cotizaciones recientes y una comprobación de si MT5 devuelve ticks en una ventana acotada con mercado activo | Una ventana reciente con ticks no completa la muestra de septiembre que quedó vacía. Confirmar cobertura y calendario de metales |
| BTCUSD | Especificaciones del CFD, modo y valores de swap, ticks vivos e históricos comparables y cálculos monetarios del lote mínimo | Confirmar financiación, precio de referencia de M15 y cobertura. Aclarar los cierres discrepantes del histórico |

En todos los casos se guardan las muestras que permitan comparar Bid/Ask, flags y epoch. Una ventana sin coincidencias, un símbolo sin ticks nuevos o una cotización fuera de tolerancia puede dejar evidencia parcial. La pérdida del lote mínimo se estima para stops hipotéticos, antes de comisiones, fees, slippage y swap. Conectar no certifica el coste Standard de un histórico ni habilita operaciones. EURUSD queda fuera de este sondeo y de las nuevas pruebas de entrada.

## Validación y archivos

**10 pruebas Python y 15 comprobaciones PowerShell con mocks aprobadas.** Se cubrieron terminal único, ausente, múltiple o en otra sesión, cambio de proceso, timeout del auxiliar y su terminación acotada, inicialización correcta, −10005 sin reintento, cuenta incorrecta, fallo aislado de un símbolo, preservación de configuración y latches y bloqueo en modo signals. Se comprobó la sintaxis y se ejecutaron los mocks con PowerShell 7.6.9. La comprobación adicional con Windows PowerShell 5.1 bajo Codex se detuvo en AuthorizationManager antes de correr el archivo de pruebas. Se conservó la política de ejecución. La conexión real y el guard nativo del escritorio quedan pendientes del sondeo autorizado. No se repitieron los backtests ni las 53 pruebas de la Tarea 55.

| Archivo | Cambio |
|---|---|
| backtesting/diagnostics/run_tarea54_local.ps1 | Intérprete fijo, evidencia del terminal, supervisión y salida de error |
| backtesting/diagnostics/tarea54_launcher_helpers.ps1 | Selección del terminal y terminación acotada del auxiliar |
| backtesting/diagnostics/mt5_existing_terminal.py | Verificación del proceso original y Job Object de un solo proceso |
| backtesting/diagnostics/tarea54_readonly.py | Registro por etapas, un intento de IPC y reutilización de la sesión |
| backtesting/diagnostics/test_tarea54_connection.py | Pruebas con mocks de IPC, proceso, cuenta y estados |
| tests/test_tarea54_launcher.ps1 | Comprobaciones PowerShell con procesos simulados |

Configuración verificada: TRADING_MODE="signals", ALLOW_REAL_TRADING=False y ENABLE_CONSERVATIVE_RISK=False.
