# Acreditación del reloj del historial y P/L diario

**Estado: bloqueado.** El perfil conserva `deal_clock=null`. No existe evidencia suficiente para generar una acreditación vigente de la ventana diaria, ni para asumir que una respuesta vacía es completa.

La evidencia guardada de la apertura GBPUSD del 24 de noviembre muestra `query_offset_hours=2` y `deal_offset_hours=2` para ese evento. El diagnóstico del 25 consultó varias hipótesis y devolvió cero deals. Esa respuesta no aporta un deal actual con hora UTC independiente ni prueba que el servidor o la caché hayan entregado todo el historial. El registro de ticks y velas mide fuentes distintas y no acredita el reloj de `history_deals_get()`.

`HistoryClock` comprueba identidad, referencia temporal, vigencia de hasta 24 horas, fuentes separadas para consulta y epoch, segmentos contiguos y ambigüedad de offsets. El preflight exige cobertura desde medianoche UTC hasta el instante de comprobación. La validación estructural de un objeto no demuestra por sí misma que las fuentes declaradas sean verdaderas ni que el historial sea exhaustivo. No se ha producido un certificado ni se han modificado perfiles o estados.

Para acreditar el reloj hace falta una referencia independiente y reciente de un deal identificable, con hora UTC acotada y campos originales, y consultas por fecha que permitan contrastar inclusión y exclusión alrededor del evento. Para acreditar el P/L diario hace falta además una fuente independiente completa para la cuenta y ventana, con identificadores e importes de todos los deals, o una garantía verificable del bróker sobre completitud y sincronización aplicable a esa consulta. La comparación debe incluir límites de la ventana, duplicados, comisiones, fees y swap. Un deal reciente aislado no demuestra completitud. Si no existe tal referencia, incluso una ventana sin operaciones permanece sin acreditar. Las transiciones GMT+2/GMT+3 requieren intervalos fechados demostrados y rechazo de horas ambiguas.

Se añadieron pruebas offline para ventana vacía con evidencia previa, historial no disponible, inclusión exacta de milisegundos y duplicados contradictorios. Junto con las pruebas existentes de GMT+2, GMT+3, transición ambigua, fechas y caducidad, **37 pruebas aprobaron** en Python 3.10. Las pruebas usan mocks y no certifican datos reales.

Próximo preflight de solo lectura, desde la sesión Windows del terminal autorizado:

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
.\run_multi_demo.ps1 -ProfilePath .\MULTI_DEMO_PROFILE.json
```

Sin evidencia nueva se espera el mismo bloqueo. No ejecutar `-ActivateDemo`. No se enviaron órdenes ni se modificaron límites, estrategia, latches o estados persistentes.
