# Teléfono WMS y simulación de escaneo

Desde la pantalla principal de bodega 3D, pulsar **Simulador WMS**. Se abre una pantalla con marco de smartphone. Si se abrió previamente el recorrido de un pedido, se usa una copia de sus líneas; de lo contrario se prepara un ejemplo con productos que tienen saldo informado.

## Demostración para la comisión

1. En la pestaña **Validar SKU**, pulsar **Simular escaneo de producto** para mostrar código, descripción y disponibilidad registrada.
2. Volver a **Pedido** y pulsar **Probar producto incorrecto**. La pantalla debe rechazarlo sin avanzar.
3. Pulsar **Simular lectura y validar** para cada producto del retiro. Se simulan la ubicación y el SKU y se valida la cantidad del bulto mostrada.
4. Al terminar el retiro, la pantalla pasa al **Embalaje**. Repetir la lectura de cada producto.
5. Pulsar **Confirmar pedido simulado**. Aparece la confirmación y puede repetirse la demostración.

La etiqueta **SIMULACIÓN** y el aviso de aislamiento identifican este modo. Sus lecturas, cantidades y confirmación viven en la pantalla: no descuentan existencias, no alteran el pedido que se usó como referencia y no generan mensajes ERP.

## Operar un pedido real

En **Pedidos y picking**, emitir una orden válida y pulsar **Validar en teléfono** en su tarjeta. La etiqueta cambia a **OPERACIÓN REAL**. Se siguen las posiciones de la ruta y se ingresan ubicación, SKU, cantidad y responsable. Se admite lector USB/Bluetooth tipo teclado, código escrito y lectura de una foto Code 128.

Los botones de simulación no aparecen en operación real. El retiro y el embalaje se guardan en el servidor. La confirmación final registra el despacho WMS y crea un mensaje en la cola del puente de Softland. No se presenta como enviado o aplicado en Softland mientras no exista un acuse y conciliación correspondientes.

La confirmación se bloquea hasta completar todas las cantidades retiradas y embaladas. Las lecturas conservan un identificador mientras se reintenta la misma operación para evitar duplicarlas por una respuesta de red perdida. La pantalla de escritorio recibe las actualizaciones del teléfono.

Prueba: `python tests/browser_wms_phone.py`. Usa una base SQLite temporal y verifica aislamiento de la demostración, rechazo de producto ajeno y un único despacho en la operación de prueba. Las capturas `artifacts/wms-smartphone-*.png` corresponden a esa prueba.
