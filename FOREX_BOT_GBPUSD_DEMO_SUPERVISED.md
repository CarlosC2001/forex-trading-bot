# Primera operación DEMO supervisada de GBPUSD

**Procedimiento actualizado en la Tarea 67.** El launcher vigente recibe un calendario fechado mediante `-CalendarPath`. Las instrucciones de esta página corresponden al flujo anterior. [Procedimiento vigente](FOREX_BOT_TASK67_ACTIVE_SESSION_REPORT.md)

**Preparada para autorización final.** La prueba se mantiene desactivada en disco. El arranque autorizado usa GBPUSD M15 y el generador de señales original. La cuenta debe ser la Standard/USD ya vinculada a ICMarketsSC-Demo. El launcher limita la prueba a una cuenta hedging, un intento persistente y 0,01 lote. Los controles normales de SL/TP, Break Even y Trailing siguen a cargo de sus gestores existentes.

## Qué impide iniciar ahora

| Control | Estado |
|---|---|
| Autorización | Pendiente. El arranque exige el parámetro explícito de autorización. `config.py` conserva `TRADING_MODE="signals"`, `ALLOW_REAL_TRADING=False`, `ENABLE_CONSERVATIVE_RISK=False` y `ENABLE_DEMO_TIME_LIMIT=False`. |
| Identidad, terminal y permisos | El preflight verifica el proceso MT5 existente, el namespace, el login DEMO exacto, el servidor, la moneda, hedging y los permisos de la cuenta y del terminal. Se comprobará en vivo al arrancar. |
| Exposición y estado | La primera entrada exige cero posiciones y órdenes, estado legible y ningún bloqueo de riesgo ni intento previo. En el directorio del proyecto no aparecieron archivos locales del intento, órdenes o latches correspondientes al namespace activo. Este hallazgo es local. La cuenta se comprueba al arrancar. |
| Señal y riesgo | Se espera una vela M15 nueva y válida. Cada candidato debe pasar el cálculo de SL/TP, spread de Bid/Ask, precios adversos, margen y presupuesto de 0,25 % del equity vigente. También pasan los controles diario y agregado existentes. Se rechaza la señal si 0,01 lote excede el tope. |
| Reloj y sesión | El preflight contrasta UTC con NTP y vigila las discrepancias del reloj durante el proceso. La ventana UTC debe corresponder a la sesión efectiva de GBPUSD y cubrir ingreso, 12 h desde el fill y margen para el cierre. El programa comprueba los límites ordinarios y evita un rollover ordinario proyectado. Se bloquea si falta evidencia de frescura, si vence en mercado cerrado o si no alcanza la sesión. [Horario oficial](https://www.icmarkets.sc/en/trading-pricing/trading-hours) |

## Presupuesto para esta prueba virtual

| Concepto | Valor utilizado |
|---|---|
| Comisión de referencia | USD 0 del plan Standard publicado y ya documentado. |
| Fees adicionales | Provisión hipotética de USD 0,10 por lado a 0,01 lote, USD 0,20 total. El ledger recogerá el cargo informado. |
| Spread | Bid/Ask vigente, incluido una sola vez al valorar la distancia al SL. |
| Deslizamiento | 20 puntos adversos al entrar y 20 en el SL. Este escenario fue evaluado antes para GBPUSD y aquí se propone para la única prueba. |
| Swap | Por dirección, dos veces el débito observado en MT5 por unidad ordinaria, con un piso de USD 1 por lote/unidad. La reserva cubre tres unidades, redondeadas hacia arriba al céntimo para 0,01. La prueba solo admite un vencimiento dentro de la misma sesión ordinaria. |

El peor de los seis SL archivados habría consumido **USD 2,36 de USD 2,50** con USD 1.000 de equity ilustrativo y los costes propuestos, usando las tasas de swap de referencia de la Tarea 66. Quedaban USD 0,14. La estimación vigente puede ser diferente. Los márgenes adversos, los fees y la reserva son supuestos aprobables para la operación virtual. El bróker puede ejecutar fuera de estos márgenes y los gaps pueden elevar la pérdida. [Escenarios y evidencia económica](FOREX_BOT_TASK66_PREFLIGHT_REPORT.md)

## Procedimiento único

1. Tras la autorización final, mantener abierto el MT5 local con la DEMO vinculada y disponible para supervisión hasta que la posición quede cerrada y conciliada. Confirmar en **Observación del mercado → GBPUSD → Especificación** los límites de la sesión efectiva y cualquier excepción. Convertir esa sesión a UTC con el offset aplicable. Antes de arrancar debe quedar una ventana para una vela nueva más 12 h y 17 min de margen. [Sesiones en la plataforma](https://www.icmarkets.sc/en/trading-pricing/trading-hours)
2. Ejecutar desde PowerShell en esa misma sesión de Windows. Sustituir las dos fechas por los límites UTC verificados, con segundos y sufijo `Z`.

   ```powershell
   & 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\run_demo_gbpusd_trial.ps1' -AuthorizeVirtualDemo -SessionStartUtc '<inicio UTC verificado>' -SessionEndUtc '<fin UTC verificado>'
   ```

3. El mismo proceso pasa el preflight y, si se cumplen las condiciones, espera una señal nueva. La activación vive solo en ese proceso y mantiene prohibido el modo real. Si se agota la ventana, termina la búsqueda. Al reservar el primer intento se detienen las nuevas entradas. Si no se consuma un intento y se desea ensayar en otra sesión, hace falta autorizar y verificar esa sesión.
4. Con una posición, vigilar los avisos a 60 y 15 minutos. El controlador registra el plazo desde el primer deal cuya hora puede relacionarse de forma única con la orden y la ventana UTC contrastada del envío. Ante desconexión o vencimiento sin mercado, conservar la supervisión posible y confirmar el estado del ticket en MT5. Tras un reinicio del proceso, el mismo comando con `-Recover` solo supervisa el intento persistido en una sesión confirmada. Si el ticket es ambiguo, el cierre se rechazó, la respuesta es incierta o queda un remanente parcial, conciliar primero con el bróker. No borrar latches ni reenviar manualmente una orden de cierre sin verificar el deal y el volumen que sigue abierto. El cierre por tiempo usa el ticket de la posición. [Especificación de solicitud MT5](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py)

## Evidencia y pruebas

La solicitud original, los precios de referencia, los tickets y la respuesta se conservan en el estado del intento. El registro SQLite del controlador conserva precio medio ejecutado, diferencia adversa frente a la referencia de apertura, fuente de UTC, hora bruta y offset observado, vencimiento, referencia de salida por tiempo y deals conciliados con comisión, fee, swap, P/L y motivo cuando estén disponibles. Para una salida por SL/TP se conserva el nivel de ejecución informado, si el deal lo expone. Un campo ausente en el bróker se guarda como desconocido. El cierre total se confirma por historial y ausencia de posición.

Se añadió el launcher local y el perfil de sesión, se validó el volumen fijo dentro del sizing existente y se amplió la auditoría de los deals. Pasaron **13 pruebas dirigidas con mocks**. También pasó el análisis de sintaxis de PowerShell y de los ocho archivos Python revisados. El terminal, la secuencia IPC del launcher y los fills efectivos quedan por verificar en el arranque autorizado.

[Launcher PowerShell](run_demo_gbpusd_trial.ps1) · [Perfil y preflight](demo_gbpusd_trial.py) · [Controlador](demo_time_limit.py) · [Pruebas de preflight](tests/test_demo_gbpusd_trial.py)
