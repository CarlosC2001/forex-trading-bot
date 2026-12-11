# Estado de integración DEMO PRACTICE

**Pendiente; no activable.** En esta revisión no se alteraron archivos de código, configuración ni estados existentes. No se creó un respaldo porque no se modificó ningún archivo existente. El validador PRACTICE aislado continúa devolviendo `may_send_order=false`.

## Compatibilidad comprobada en esta copia

- `main.run` acepta los parámetros nominales `entry_until_utc` y `stop_requested`, y `continuous_demo.launch` le entrega `stop_requested=STOP_FILE.exists`. No se reprodujo la incompatibilidad indicada en las versiones actuales inspeccionadas.
- `order_manager.py` define `verified_multi_position` y `multi_unreconciled_closes`. `main.py`, `trade_manager.py` y `continuous_demo.py` las referencian en esta copia. Esto no demuestra que cualquier otra copia o proceso en memoria tenga la misma versión.
- La dependencia de riesgo conservador sí existe. `multi_demo.validate_configuration` exige `ENABLE_CONSERVATIVE_RISK`, el launcher lo habilita en memoria para su perfil continuo y `order_manager.send_order` utiliza ese camino para reserva, sizing, comprobaciones antes del envío y conciliación posterior al fill. La propiedad y recuperación de posiciones se apoyan en `conservative_risk.multi_demo` y el registro de riesgo inicial.

## Verificación

Se ejecutaron `tests.test_multi_demo` y `tests.test_continuous_demo` con Python 3.10, MT5 simulado y archivos temporales. **61 pruebas aprobaron.** Incluyen el despacho M15, intentos duplicados o inciertos, límites, recuperación de posiciones y conciliación, y el contrato del launcher conservador. Estas pruebas verifican el comportamiento conservador simulado; **no son una prueba de extremo a extremo PRACTICE**. No se consultó MT5 ni se enviaron órdenes.

## Trabajo imprescindible que permanece

1. Definir una autorización PRACTICE independiente y un namespace de estados que no reutilice ni desbloquee los registros anteriores.
2. Integrar en el gestor un camino fijo de 0,01 con calendario, frescura de cotización, spread, margen, cuenta DEMO y SL/TP, conservando las comprobaciones de exposición, reserva durable y bloqueo de respuestas ambiguas.
3. Separar la atribución de fills y cierres del dimensionamiento monetario. Conservar la distancia positiva entrada–SL para BE/Trailing y una comprobación temporal suficiente para reconciliación, sin exigir el límite diario desactivado ni considerar una consulta vacía como prueba de ausencia.
4. Probar con mocks el recorrido completo de señal, envío simulado, protección, reinicio, supervisión y cierre, incluidos fills parciales, desconexión y gestión de posiciones externas. Probar regresiones conservadoras tras cualquier cambio.

Ninguno de los cinco instrumentos está habilitado para PRACTICE. El cambio solicitado no se ha completado; eliminar las dependencias actuales sin implementar ese recorrido dejaría sin verificar la recuperación de una posición ejecutada. No se ofrece un comando de activación.
