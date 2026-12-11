# Observación continua DEMO

Se preparó un observador independiente de lectura para EURUSD, GBPUSD, USDJPY, XAUUSD y BTCUSD. No se ha iniciado. Las entradas del perfil siguen desactivadas y el bloqueo de P/L diario permanece vigente.

`multiinstrument_demo/observe_demo.py` verifica cuenta DEMO autorizada y servidor, consulta balance, equity, posiciones, órdenes, deals en una ventana móvil y la última barra M15 cerrada disponible por símbolo. Cada muestra requiere una referencia UTC independiente vigente. Conserva los timestamps MT5 originales como no verificados. Escribe y sincroniza cada muestra en `multiinstrument_demo/observacion_demo.jsonl`, separado de los estados de trading. Los fallos se registran aparte en `observacion_demo_errores.jsonl`, con la hora del sistema expresamente no verificada. Ctrl+C detiene el observador.

La comparación entre muestras señala interrupciones, tickets repetidos, deals cambiados o ausentes de la ventana móvil y barras repetidas. Una ausencia puede ser el desplazamiento normal de la ventana, no demuestra pérdida de historial. Se señalan posiciones y órdenes con magic distinto al gestor anterior, lo que es un indicio de actividad externa, no una prueba definitiva de propiedad. Un cambio de cuenta rechaza la captura. No se infiere P/L realizado de la variación de equity. El campo de pérdida diaria permanece `blocked_unverified_history_coverage`, incluso si la consulta está vacía. Los datos observados no certifican exhaustividad ni habilitan entradas.

La comprobación offline del perfil conserva `deal_clock=null`, calendarios y costes sin acreditar y `entries=false` para los cinco símbolos. El calendario GBPUSD archivado está caducado. El modo de financiación BTC 5 conserva su modelo aislado y requiere contrato, moneda, unidad, tasas y reserva verificados. Spread Bid/Ask no se cobra dos veces. GBPUSD y USDJPY siguen requiriendo costes, sesiones y valoración vigentes, XAUUSD requiere además que el lote mínimo respete el riesgo con el SL real, BTCUSD necesita calendario y financiación específicos y EURUSD mantiene la distinción entre histórico Raw y cotización Standard. No se ha creado evidencia económica nueva.

**44 pruebas offline aprobadas** en Python 3.10, incluyendo el observador, calendario, reloj y swap BTC. Cubren cuenta equivocada, historial indisponible, interrupción, indicio externo, cobertura no acreditada, caducidad, GMT+2/GMT+3 y rollover. No se ha consultado MT5 ni enviado órdenes en esta tarea.

Para iniciar únicamente la observación desde el PowerShell local con el terminal DEMO ya abierto:

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
.\run_observe_demo.ps1
```

El observador no inicia gestores ni activa trading. La continuidad depende del equipo, terminal, conexión y referencia UTC. Los archivos crecen con el tiempo y contienen identificadores de operaciones, por lo que deben protegerse. Las consultas históricas son ventanas amplias sin semántica temporal acreditada y no sustituyen un historial completo independiente. Antes de aplicar el límite diario es necesario acreditar la cobertura, la interpretación temporal y los importes realizados con una fuente verificable.
