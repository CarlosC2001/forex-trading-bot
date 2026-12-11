# Forex Bot — validación BTCUSD swap_mode=5 (25 nov 2026)

## Alcance del cambio

Se modifica exclusivamente `multi_demo.check_swap()` cuando el símbolo es `BTCUSD` y `symbol_info.swap_mode == 5` (SYMBOL_SWAP_MODE_CURRENCY_PROFIT), cuyo swap se expresa en la divisa de beneficios. En esta cuenta la captura mostró `currency_profit=USD` y `trade_contract_size=1.0`. El cálculo existente para swap por puntos (`swap_mode=1`) no se cambia.

El código **no crea** `swap_snapshot`, `deal_clock`, calendarios ni costes, y **no habilita entradas**. El modo nuevo solo puede superar `check_swap()` si ya existe un `swap_snapshot` vigente y acreditado con los campos adicionales:

- `currency_profit`: `USD`
- `contract_size`: mismo valor que `symbol_info.trade_contract_size`
- `swap_amount_unit`: `USD_per_lot_per_rollover`

Más los campos que `check_swap()` ya exigía: `source`, `as_of_utc`, `valid_until_utc`, `mode`, `triple_day`, `BUY` y `SELL`. Se siguen aplicando las reservas de costes monetarios de `costs["swap_worst_case_debit_per_rollover_by_direction"]`.

Esto **no** certifica un snapshot mediante la mera captura actual y no sustituye la evidencia del bróker, la validación de los rollovers o la equivalencia DEMO/real. Tampoco soporta automáticamente otros símbolos o modos de swap.

## Instalación segura en Windows

1. Coloca `aplicar_swap_btc_seguro.py`, `multi_demo_swap5_propuesto.py` y `test_swap_btc_aislado.py` junto al archivo original `multi_demo.py`, dentro de `Forex Bot\multiinstrument_demo`.
2. Ejecuta:

```powershell
python .\aplicar_swap_btc_seguro.py --check
python .\aplicar_swap_btc_seguro.py --apply
python -m unittest test_swap_btc_aislado -v
```

El instalador exige que el SHA-256 del `multi_demo.py` local sea **idéntico** al archivo que revisamos. Si no coincide, **no** modifica nada. Si coincide, crea `multi_demo.py.bak_antes_swap5`, valida sintaxis y reemplaza el archivo de forma atómica. También admite segunda ejecución sin repetir cambios.

En caso de fallo de pruebas, **no ejecutes** ningún launcher operativo y comunícalo para conciliar el archivo. No borres ni restaures automáticamente estados.

## Estado de operación

El perfil actual mantiene `entries=false` para los cinco instrumentos y `deal_clock=null`, por lo que `safe_to_activate=false`. No uses `-ActivateDemo`. El próximo trabajo pendiente es obtener evidencia horaria actual y suficiente del historial y validar calendarios/costes/swap de cada símbolo con pruebas nuevas.
