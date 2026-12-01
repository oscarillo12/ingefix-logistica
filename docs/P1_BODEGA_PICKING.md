# P1 · Bodega 3D, ubicaciones y picking

**Teléfono WMS:** el botón **Simulador WMS** abre una pantalla smartphone con lectura correcta/incorrecta, retiro, embalaje y confirmación en modo aislado. Cada pedido activo tiene **Validar en teléfono** para registrar su operación real. [Guía del teléfono y la demostración](WMS_TELEFONO.md).

**Actualización:** la bodega 3D es la pantalla principal. Preparar pedido reconoce cualquier código del maestro y permite confirmar una posición faltante dentro del mismo formulario. ROP genera tareas persistentes para el bodeguero; su resultado queda trazado sin ajustar automáticamente Softland. En Reposición hay una gráfica por SKU con posición registrada, umbrales y consumo proyectado, descargable en SVG. Ver [integración Softland investigada](INTEGRACION_SOFTLAND_INVESTIGADA.md).

Abrir `INICIAR_P1.bat` para entrar directamente al plano, o `INICIAR.bat` y **Bodega 3D · Picking**. Dirección local: `http://127.0.0.1:8765/#warehouse`. En teléfono: `INICIAR_MOVIL.bat`, dirección `/bodega#warehouse` y código exclusivo de bodega.

## Presentación a la comisión

1. Mostrar el **Plano 3D**, girarlo arrastrando y seleccionar una caja. La ficha muestra descripción real, SKU, clase, ubicación y saldo disponible. Buscar también por código o descripción.
2. Abrir **Ubicaciones · ABC**. Confirmar una posición comprobada en terreno con nombre del responsable. Ejemplo de formato: `TCO-R3-M06-N1-C3`: Temuco, rack 3, módulo 6, nivel 1, casillero 3. El sistema impide compartir una posición y mover productos comprometidos en un picking.
3. En **Picking y embalaje**, emitir una orden con referencia documental y uno o varios SKU. Las unidades reservadas dejan de estar disponibles para otro pedido. Un saldo desconocido o insuficiente bloquea la emisión.
4. Abrir el recorrido desde la mesa de packing. El picker sigue las posiciones y escanea ubicación, SKU y cantidad al retirar. El recorrido pasa por los pasillos y el corredor lateral; es una heurística y requiere validar accesos y transitabilidad física.
5. Escanear nuevamente el producto al embalar. Probar un código equivocado para mostrar el bloqueo. Solo se permite despachar cuando todas las líneas están retiradas y embaladas.
6. Confirmar despacho. Se registra una única salida WMS y un mensaje pendiente para Softland. Si se agota el saldo físico digital de un SKU, su posición se libera en ese momento; la ruta histórica conserva el código original.
7. Mostrar **Señal a Softland**: mensaje JSON, estado y acuse. Una señal pendiente no se presenta como envío exitoso. La conciliación requiere un movimiento importado que coincida en SKU, cantidad y documento, y un nuevo saldo ERP que incluya el despacho.
8. En **Orden y limpieza · 5S**, mostrar los 51 SKU sin salidas del archivo, registrar separación o solicitud de devolución y descargar la lista. Un producto separado queda bloqueado para nuevos pickings. Una solicitud no crea por sí sola un traslado ERP.

## Qué representa el plano

Los dos originales FlexSim permanecen intactos. `app/extract_flexsim.py` descomprime sus árboles y extrae transformaciones de R1–R4, mesa de packing, puertas, portón y despacho. `app/warehouse-layout.json` conserva nombres, dimensiones, posiciones y SHA256 de cada original. La geometría de los racks coincide en ambos modelos suministrados.

La subdivisión de 390 posiciones —3 casilleros por módulo de 1 m y 5 niveles— es una propuesta de codificación; no se leyó una correspondencia producto–casillero en los modelos. Deben confirmarse capacidad, medidas, alturas y accesos. La prioridad operativa P1 cubre los **147 SKU de mayor salida** en niveles 1 y 2 y acerca los de mayor movimiento a packing. Esta selección explícita permite trabajar con la meta del estudio sin cambiar las clases ABC calculadas. Las sugerencias no se guardan como ubicaciones reales hasta que el responsable las confirme.

**147 SKU A es la línea base solicitada; los archivos y umbrales ABC actuales calculan 19 SKU A.** No se cambió la clasificación para forzar esa cifra. Hace falta confirmar el listado ABC usado en el estudio o acordar su criterio. La lista de 51 SKU sin salidas sí coincide con el maestro actual. Las cifras cambian con el maestro y la política importada.

La vista consulta los registros cada 5 segundos mientras está abierta. No hay RFID, sensores ni reconocimiento automático de existencias: el escáner valida identidad y el operador confirma cantidad y presencia. Los saldos iniciales provienen de las exportaciones existentes y conservan su fecha.

## Disponibilidad y trazabilidad

- Al emitir: disponible WMS = saldo ERP menos reservas ERP, reservas de picking y salidas WMS aún no conciliadas.
- Al retirar y embalar: se registra avance, sin un segundo descuento.
- Al despachar: la reserva pasa a salida WMS pendiente de conciliación. Si se agota físicamente el SKU, se libera la posición.
- Con acuse del conector: se confirma recepción del mensaje; el descuento local se mantiene hasta conciliar el movimiento y el nuevo saldo ERP.
- Al conciliar: se retira el descuento local que ya refleja el ERP para evitar duplicarlo.
- Cancelar libera reserva solo antes de retirar productos. Un retiro iniciado requiere resolver el retorno físico con el encargado.

El maestro conserva el SKU y el saldo ERP histórico para auditoría aunque su disponible WMS llegue a cero. Los pedidos, lecturas y mensajes tienen identificadores únicos para tolerar reintentos.

## Activar envío automático a Softland

TI debe proporcionar un puente autorizado para la instalación de Softland de la empresa. No se supone que Softland disponga de una URL universal ni se escriben sus tablas SQL.

Configurar en el entorno del servidor `INGEFIX_SOFTLAND_PICKING_URL` y `INGEFIX_SOFTLAND_PICKING_TOKEN`, y reiniciar INGEFIX. El servidor intenta entregar mensajes pendientes cada 10 segundos. Se exige HTTPS, excepto para pruebas en localhost. El token viaja en `Authorization: Bearer …`. No se guarda en el repositorio ni se muestra en la interfaz.

Cada POST lleva `Idempotency-Key` con el ID del evento y un JSON con `event_id`, `type=picking.dispatched`, `order_id`, `reference`, `warehouse=08`, `operator`, `created_at` y `lines` con `code`, `quantity`, `location`.

El puente debe deduplicar por `event_id` **antes de crear cualquier documento ERP** y responder con el mismo `event_id` y un `receipt` no vacío. Un error de red o un acuse inválido conserva el mensaje pendiente, con reintento gradual. No se siguen redirecciones con el token. Los avisos ROP y conteos utilizan otro canal: `INGEFIX_SOFTLAND_ALERT_URL` y `INGEFIX_SOFTLAND_ALERT_TOKEN`. Son contratos internos del puente; no se presentan como un formato nativo universal de Softland.

Consulta manual de la cola: `python integration/send_picking.py`. Entrega manual, con entorno configurado: `python integration/send_picking.py --send`. Utilizar un solo despachador y mantener la deduplicación del receptor.

**No se ha probado la escritura con el Softland real de INGEFIX.** Las pruebas del puente usan un receptor HTTP local aislado. El endpoint, mapeo documental y permisos reales deben validarse con TI.

## Verificación

`python -m unittest discover -s tests -v` verifica reglas de inventario, reservas, bloqueo de posición, cancelación, escaneo, despacho único, cola durable, conciliación y puente HTTP. `python tests/browser_p1.py` recorre emisión, retiro, rechazo al embalar, despacho, actualización entre navegadores y vista móvil, con base temporal separada.

Capturas: `artifacts/p1-bodega-3d.png`, `artifacts/p1-ruta-picking.png`, `artifacts/p1-validacion-embalaje.png`, `artifacts/p1-bodega-movil.png`. Son evidencias de QA con pedido ficticio y saldo aislado de prueba; no son operaciones reales.
