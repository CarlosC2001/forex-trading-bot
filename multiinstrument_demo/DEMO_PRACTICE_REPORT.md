# DEMO PRACTICE: preparación parcial, no activable

Se añadió `demo_practice.py` como validador aislado que siempre devuelve `may_send_order=false`. Comprueba cuenta DEMO autorizada en ICMarketsSC-Demo/USD, permisos, símbolo, volumen fijo de 0,01, exposición máxima de tres, ausencia de otra posición del símbolo u órdenes pendientes, spread, calendario fechado y margen mediante la función simulable de MT5. No está conectado al gestor existente y no modifica el modo conservador.

Pasaron seis pruebas con mocks: cuenta DEMO y REAL, identidad incorrecta, lote mínimo, exposición duplicada y máximo de posiciones, sesión cerrada y margen ausente. No se ha conectado MT5 ni enviado órdenes.

La implementación solicitada sigue incompleta. El gestor actual vincula dimensionamiento, costes, persistencia, conciliación post-fill, supervisión de financiación y reloj de deals. Falta integrar un camino PRACTICE separado que use 0,01 sin límites monetarios, pero conserve reserva persistente de intentos, SL/TP confirmados, atribución y recuperación de posiciones, reconexión, controles de cotización y calendario, y rechazo de resultados inciertos. También falta demostrar con pruebas integrales que la ausencia de P/L diario no debilita la recuperación y que ninguna cuenta real puede enviar órdenes. Una comprobación parcial de estos requisitos no autoriza activar el modo.

No existe todavía launcher ni comando de activación PRACTICE. El preflight multiinstrumento existente es de lectura, pero evalúa el modo conservador y no debe presentarse como preflight PRACTICE. La configuración existente permanece sin cambios y las entradas continúan desactivadas.
