# Forex Bot · Integración DEMO multiinstrumento

La copia aislada procesa EURUSD, GBPUSD, USDJPY, XAUUSD y BTCUSD en un solo ciclo M15. Los cinco perfiles permiten análisis de forma predeterminada y tienen las entradas desactivadas. **El perfil nuevo queda en NO GO.** GBPUSD es el primer candidato para una validación posterior a la conciliación de la prueba original.

## Arquitectura y controles

- El ciclo solicita las velas del mismo intervalo para cada símbolo y utiliza exclusivamente el último cierre M15 esperado. Una discrepancia de tiempo o una fuente sin datos deja a ese símbolo fuera del ciclo. Las llamadas MT5 se ejecutan en serie en un mismo proceso para que dos señales no puedan reservar simultáneamente el mismo margen o presupuesto.
- El gestor existente valida el contrato, Bid/Ask, antigüedad, spread, pasos de precio y volumen, SL/TP, margen y riesgo. Usa valoración de MT5 en USD, también para símbolos con otra moneda de beneficio. El cálculo redondea el volumen hacia abajo y rechaza el mínimo cuando rebasa el presupuesto. Los límites siguen siendo 0,25 % por operación, 1 % agregado, máximo tres posiciones y pérdida diaria del 1 %.
- Cada símbolo requiere su propio calendario fechado de sesiones, descansos, excepciones y rollovers, además de costes, deslizamiento y tasas de swap con procedencia y vigencia. El cálculo utiliza Bid/Ask directamente e incorpora por separado los costes de ejecución y la reserva de swap. La tasa se coteja con MT5 y se valora en USD. El modo de financiación por puntos es el implementado. Otros modos se rechazan mientras falte un modelo verificado.
- El horizonte de financiación permite comprobar si la reserva cubre las sesiones, los rollovers y una demora modelada. Si se agota la cobertura, el gestor bloquea nuevas entradas y conserva la supervisión posible. La política de cierre a las 12 horas pertenece a la prueba GBPUSD anterior. Los cinco perfiles de esta copia tienen la duración sin configurar. Un valor de duración en el perfil nuevo bloquea su admisión hasta contar con una política implementada y autorizada específicamente.
- El estado multiinstrumento utiliza el namespace de la cuenta autorizada, archivos propios, magic separado y una exclusión SQLite por proceso. El registro de intentos reserva el par símbolo–vela antes de enviar. Una respuesta ambigua, un fallo de persistencia o una posición sin atribución verificable impiden el reenvío. La reserva se resuelve tras un rechazo definitivo o después de conciliar y guardar el fill, junto con sus protecciones y riesgo efectivo. Un intento ambiguo pendiente requiere conciliación del operador y el código no lo libera automáticamente.
- El supervisor conserva las reglas existentes de Break Even y Trailing. La recuperación y las modificaciones de SL requieren coincidencia entre la cuenta, el identificador, los deals de apertura y el volumen. Detecta exposición ajena o mezclada en netting. La salida se concilia por identificador de posición e historial antes de liberar el registro de riesgo activo. La comprobación de pérdida diaria incluye fees, excluye movimientos de balance y usa un día UTC cuya consulta y epochs requieren evidencia explícita. [MetaQuotes, historial de deals](https://www.mql5.com/en/docs/python_metatrader5/mt5historydealsget_py)

## Preparación por instrumento

| Instrumento | Evidencia ya disponible | Estado del perfil nuevo |
|---|---|---|
| **GBPUSD** | Primer candidato. Seis SL de la estrategia se evaluaron con el lote de 0,01 y costes parciales. En la Tarea 58 resultaron USD 1,016–1,734 con 5+5 puntos y el swap ilustrativo, antes de fees adicionales. | **Puede pasar primero a preflight de solo lectura tras la transición.** Renovar y validar el calendario, los costes y la cobertura, el riesgo por señal y la autorización nueva. La evidencia y autorización de la prueba en curso solo aplican a aquella prueba. |
| **USDJPY** | Tres escenarios BUY históricos dieron USD 1,809–1,990 bajo la valoración ilustrativa anterior. Hay evidencia de especificaciones y precios vivos, con la pérdida expresada en USD por MT5. | **Segundo candidato de validación.** Pendientes los fees, la financiación por dirección, el calendario y la valoración vigente de conversión, SL y margen. |
| **EURUSD** | El caso IC Markets 06494053 confirma base Raw en los históricos, markup en el flujo Standard y hora del servidor en el historial examinado. El perfil operativo evalúa el Bid/Ask vivo. | **Bloqueado para entradas.** Se mantiene la exclusión anterior. Hacen falta autorización, costes y calendario del perfil nuevo. La simulación histórica de Standard sigue condicionada a reconstruir sus precios ejecutables y reloj correctamente. |
| **XAUUSD** | Las 52 señales examinadas superaron USD 2,50 solo por distancia de precio bajo el snapshot de USD 1.000. Los ticks de septiembre faltan y el swap BUY puede ser material. | **Bloqueado por riesgo en los casos medidos y por cobertura insuficiente.** Un eventual preflight debe revalorar el mínimo con equity, SL, costes y margen del momento. |
| **BTCUSD** | La evidencia más reciente lo identificó como disponible y no seleccionado. Quedaron sin confirmar la cotización utilizable y el margen. El modo de swap observado fue 5, pendiente de modelado monetario. | **Bloqueado por datos y financiación.** Hacen falta cotización, reloj, margen, calendario y financiación verificados. La copia no selecciona el símbolo automáticamente. |

Los importes y spreads archivados sirven para ordenar una validación. Los límites y presupuestos de una futura entrada se calculan con el equity, las especificaciones y la cotización del momento. Los resultados de mocks no acreditan rentabilidad, latencia, disponibilidad del historial o ejecución de MT5. [Evidencia multisímbolo](../FOREX_BOT_TASK57_MULTI_SYMBOL_ANALYSIS.md) · [Riesgo de señales archivadas](../FOREX_BOT_TASK58_READINESS.md) · [Preflight GBPUSD](../FOREX_BOT_TASK66_PREFLIGHT_REPORT.md) · [Caso EURUSD](../FOREX_BOT_TASK55_REPORT.md) · [Calendario de la prueba GBPUSD](../FOREX_BOT_TASK67_ACTIVE_SESSION_REPORT.md)

## Archivos y configuración

| Archivo | Cambio en la copia |
|---|---|
| [config.py](config.py) | Perfiles por símbolo, rutas dentro de la copia, identidad sin asignar, autorización nueva sin asignar y estado separado. |
| [multi_demo.py](multi_demo.py) | Exclusión por proceso, reservas persistentes, fecha de vela, calendario, cobertura de financiación y conciliación de propiedad y reloj. |
| [main.py](main.py), [mt5_data.py](mt5_data.py) | Ciclo común M15, selección respetada y supervisión restringida a posiciones atribuidas. |
| [order_manager.py](order_manager.py), [conservative_risk.py](conservative_risk.py) | Preflight compartido, valoración de swap con un volumen válido y conciliación post-fill. |
| [trade_manager.py](trade_manager.py), [position_manager.py](position_manager.py) | Recuperación de posiciones, cierre por historial e identidad verificada antes de gestionar un SL. |
| [tests/test_multi_demo.py](tests/test_multi_demo.py) | Pruebas dirigidas con bróker simulado y estado temporal. |

`TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False`, `ENABLE_DEMO_TIME_LIMIT=False` y `ENABLE_MULTI_DEMO=False`. Todos los perfiles tienen `entries=False`. Se omitieron identidades, credenciales, calendarios activos, señales y estados de la instalación anterior. Se conserva el código original de estrategia, indicadores, sesión de señales y gestores Break Even/Trailing.

## Pruebas con mocks

**37 pruebas aprobadas con Python 3.10.** Fueron 29 pruebas nuevas y ocho regresiones dirigidas del flujo conservador y del controlador GBPUSD. La batería verifica los cinco contratos simulados y el mismo ciclo M15, exposición máxima, riesgo agregado y diario, mínimo y margen, conversión JPY/USD, spread y stops, costes ausentes, financiación, ventanas y rollovers, identidad, reloj, exclusión por proceso, cierre atribuido, reservas y reinicios. Compilaron en memoria los 19 archivos Python de la copia. Siete módulos reutilizados coinciden byte por byte con los originales. Las pruebas sustituyen los métodos de MT5 de conexión, consulta y envío donde se ejercitan.

Desde esta carpeta, las 29 pruebas nuevas se reproducen con `python -B -m unittest discover -s tests -p test_multi_demo.py` usando Python 3.10.

## Transición supervisada

1. Acordar el momento de transición. Desde el controlador original, detener admisión de nuevas entradas y mantener la supervisión GBPUSD hasta que la posición y las órdenes queden conciliadas. Confirmar el cierre en el historial o la ausencia de ejecución, y que no quedan solicitudes ambiguas ni órdenes pendientes. Si permanece una posición o una incertidumbre, aplazar el despliegue y conservar el gestor original.
2. Con el proceso original detenido tras conciliar, conservar su configuración, registros y latches como evidencia. Mantenerlos en su directorio y namespace. Verificar en un preflight de lectura que la cuenta autorizada está libre de exposición previa y que un solo proceso supervisará el perfil nuevo.
3. Revisar en la copia la identidad de la DEMO, el reloj UTC independiente, la semántica del historial para el límite diario y las condiciones por símbolo. Validar cotización y margen vigentes, el SL/TP de estrategia, los costes y la cobertura de sesiones y financiación. Cualquier respuesta pendiente o dato inválido conserva el bloqueo.
4. Solicitar autorización separada para las entradas del perfil nuevo y limitarla a los símbolos y alcance acordados. Mantener el resto en análisis. Si el primer despliegue debe volver a limitarse a **un intento total**, conservar el launcher de intento único o añadir y probar ese límite para el perfil nuevo antes de autorizarlo. El registro nuevo limita a un intento por símbolo y vela, sujeto a los topes de cartera. Cuando una futura prueba requiera cierre por duración, su política debe aprobarse e integrarse para ese perfil antes del despliegue.

La transición y el preflight de lectura quedan pendientes. La integración se validó en la copia con mocks y la prueba GBPUSD anterior no fue inspeccionada en ejecución ni intervenida.

