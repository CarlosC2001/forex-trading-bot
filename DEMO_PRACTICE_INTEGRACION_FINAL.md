# DEMO PRACTICE — estado de integración

**Implementación incompleta y no activable.** El validador PRACTICE existente sigue aislado del gestor de órdenes. En esta ejecución se añadió un preflight estático de lectura y su wrapper, sin acceso a MT5 ni camino de envío. No se modificó el modo conservador, la estrategia ni los estados persistentes.

## Cambios y pruebas

- `multiinstrument_demo/practice_preflight.py` inspecciona el perfil y la vigencia de sus calendarios. Señala expresamente que no comprobó cuenta ni terminal y siempre devuelve `may_send_orders=false`.
- `multiinstrument_demo/run_practice_preflight.ps1` ejecuta esa inspección con Python 3.10. No acepta una opción de activación.
- `multiinstrument_demo/test_demo_practice.py` incluye una prueba de que el preflight no autoriza órdenes ni siquiera con entradas marcadas en el perfil. Pasaron **7 pruebas aisladas con mocks**, relativas a identidad DEMO/REAL, volumen, exposición, sesión, margen y preflight. No son pruebas del ciclo completo solicitado.

## Bloqueo técnico

El gestor existente acopla el tamaño conservador, la reserva de intentos, el registro de riesgo post-fill, la atribución de posición y la supervisión de financiación. También usa `deal_clock` para normalizar fills y cierres, además del límite diario. Desactivar simplemente sus condiciones monetarias podría dejar una posición ejecutada sin atribución o recuperación verificable. Falta implementar y probar un camino PRACTICE completo que persista intentos antes del envío, reconcilie fills completos y parciales, confirme SL/TP, recupere posiciones y cierres manuales, supervise BE/Trailing y mantenga los bloqueos ante resultados ambiguos. Debe aislar el control diario del reloj necesario para atribución sin tratar un historial vacío como prueba de ausencia.

No existe launcher operativo ni comando de activación PRACTICE. Los cinco instrumentos permanecen sin autorización de entradas. Cada uno necesita calendario vigente, cotización y spread verificados, contrato compatible con 0,01, margen y confirmación de que su historial permite atribución. La excepción de calendario desconocida debe conservar el bloqueo. Antes de una activación futura, además de completar y aprobar las pruebas de extremo a extremo, hará falta autorización explícita independiente para PRACTICE y un preflight conectado de la cuenta DEMO autorizada.

## Preflight estático

Desde PowerShell:

```powershell
Set-Location -LiteralPath 'C:\Users\carlo\Proyecto Visual Studio\Forex Bot\multiinstrument_demo'
.\run_practice_preflight.ps1
```

El comando termina al imprimir el informe; no inicia un gestor y no requiere parada controlada. No verifica conexión, cuenta, órdenes o cotizaciones. No se ejecutaron órdenes ni se habilitó trading en esta tarea.
