# INGEFIX WMS y Softland: integración investigada

Revisión de fuentes oficiales: 1 de diciembre de 2026. Esta propuesta distingue funciones implementadas en INGEFIX de la conexión que debe habilitar el proveedor de Softland para la empresa.

## Lo que ya funciona

La aplicación reconoce todos los SKU del maestro al preparar un pedido. Si el producto no tiene posición codificada, permite confirmarla físicamente dentro del formulario. La ubicación y la reserva se guardan juntas después de validar todas las líneas. Un saldo desconocido o insuficiente mantiene el bloqueo y explica la causa.

La pantalla principal es la bodega 3D reconstruida desde los archivos FSM. El cálculo ROP genera tareas de conteo preventivo, las asigna a un responsable y registra su resultado. Las tareas y mensajes se deduplican por producto, saldo, versión y política. Un aviso reemplazado o atendido no se entrega como si siguiera vigente.

En **ROP · Reposición**, cada producto tiene una gráfica de su posición registrada, ROP, umbral de conteo, seguridad y consumo proyectado. La fecha del saldo y la base de demanda están visibles. La línea discontinua es una estimación sin nuevas recepciones; no se presenta como historia observada. Se puede descargar en SVG.

## Qué confirma Softland

| Fuente oficial | Lo que permite concluir | Lo que falta confirmar para INGEFIX |
|---|---|---|
| [Integración WMS](https://softland.com/cl/wp-content/uploads/2025/10/Folleto-WMS.pdf) | Softland ofrece un módulo para integrar ERP y WMS. Su folleto relaciona órdenes de compra y notas de venta con guías de entrada y salida. | Modalidad habilitada, licencia, especificación de intercambio, mapeo de documentos y tratamiento de anulaciones. |
| [Plugin e-Commerce](https://softland.com/cl/wp-content/uploads/2025/10/Folleto-ecommercel.pdf) | Ofrece webservices para consultar productos y stock por bodega, entre otras operaciones comerciales. | Si esos servicios están contratados y pueden utilizarse para el alcance de este proyecto. |
| [Catálogo de APIs e integraciones](https://softland.com/cl/recursos/apis-e-integraciones/) | El fabricante publica alternativas de integración por función. | Qué alternativa corresponde a la versión y contrato de la empresa. |
| [API Gateway público](https://api.softlandcloud.cl/Softland.Apigateway/index.html) | Existe una referencia técnica pública de servicios de Softland Chile. | URL de la empresa, autenticación y contrato aplicable. La existencia del portal no demuestra que la instalación de INGEFIX tenga todos esos servicios. |

**No se identificó en las fuentes consultadas un endpoint universal para “enviar una advertencia ROP a Softland”.** Una alerta no equivale a una guía de salida, una orden de compra ni un ajuste de inventario. Tampoco se obtuvo una especificación de escritura correspondiente a la instalación de la empresa. Por eso no se inventaron nombres de campos ni un JSON presentado como formato oficial de Softland.

## Cómo fusionar los sistemas

```mermaid
flowchart LR
  ERP[Softland: maestro, saldos y documentos] -->|Lectura aprobada| WMS[INGEFIX: bodega 3D y operación]
  WMS --> Tarea[Alerta ROP y conteo físico]
  Tarea --> Evidencia[Registro de unidades observadas]
  WMS --> Pedido[Picking y embalaje validados]
  Pedido --> Cola[Cola de salida identificada]
  Evidencia --> Avisos[Canal de avisos y conteos]
  Cola --> Puente[Conector autorizado de la empresa]
  Avisos --> Puente
  Puente -->|Formato soportado y documento autorizado| ERP
  ERP -->|Acuse, movimiento y saldo nuevo| WMS
```

Esta arquitectura es una recomendación para el proyecto, no una certificación de compatibilidad. Softland conserva el registro ERP. INGEFIX conserva la operación física y sus evidencias. El conector transforma los mensajes internos al contrato realmente habilitado y devuelve un acuse verificable.

### Ruta preferida para la operación de bodega

Pedir al proveedor una evaluación del **plugin Integración WMS**. Solicitar la especificación de salida de notas de venta/órdenes y entrada de guías para esa versión. Con esa documentación se implementa un adaptador batch o de servicios según corresponda. No se afirma que el JSON interno de INGEFIX pueda importarse directamente en el plugin.

Para alertas ROP, mantener primero la bandeja interna y la tarea del bodeguero. El proveedor debe acordar dónde registrar o mostrar la advertencia en Softland, si existe un mecanismo soportado. Una reposición o documento posterior debe respetar su procedimiento de aprobación. Mientras ese mecanismo no esté definido, el aviso permanece identificado y pendiente en INGEFIX.

### Alternativa por API o webservice

Si TI confirma una API habilitada, obtener su contrato OpenAPI o la documentación de webservices correspondiente. La nueva sección **Softland** permite inspeccionar un JSON OpenAPI 3/Swagger 2: lista rutas, métodos, parámetros requeridos y esquema de autenticación declarados. La inspección no realiza llamadas ni guarda ejemplos de credenciales. No resuelve automáticamente todos los esquemas referenciados ni genera un adaptador de escritura.

El adaptador debe mapear empresa, bodega `08`, SKU exacto, unidad, cantidad, documento de origen y resultado. Es necesario comprobar conversión de unidades, reservas ya contabilizadas y documentos parcialmente despachados. Nunca resolver una diferencia escribiendo tablas SQL directamente.

## Canales implementados en el puente

| Canal | Evento interno | Configuración de entorno |
|---|---|---|
| Despachos | `picking.dispatched` | `INGEFIX_SOFTLAND_PICKING_URL`, `INGEFIX_SOFTLAND_PICKING_TOKEN` |
| Avisos y conteos | `inventory.rop.warning`, `inventory.count.completed` | `INGEFIX_SOFTLAND_ALERT_URL`, `INGEFIX_SOFTLAND_ALERT_TOKEN` |

Estas URL son del **puente autorizado de la empresa**, no direcciones universales de Softland. Los dos canales se configuran por separado. Un aviso no se envía al endpoint de despachos por defecto. Los secretos permanecen en el entorno del servidor, no en el navegador ni en la ficha visible de integración.

El contrato interno usa JSON UTF-8, `Authorization: Bearer …` y `Idempotency-Key`. El puente debe deduplicar por `event_id` antes de crear cualquier documento. El acuse esperado es un JSON con el mismo `event_id` y un `receipt` no vacío. Este formato es **INGEFIX → puente**: autenticación y cuerpo del tramo **puente → Softland** dependen de la documentación de la empresa.

Un aviso incluye versión `ingefix.wms.event/v1`, producto, bodega, ubicación, severidad, posición, ROP, umbral de conteo, fecha del saldo y tarea. Un conteo incluye identificador, cantidad observada, responsable y referencia de tarea; indica `erp_adjustment=false`. La salida incluye pedido, documento y líneas. Ninguno de esos mensajes declara por sí solo que Softland haya actualizado sus registros.

El servidor revisa alertas y entregas cada 10 segundos; la interfaz consulta cada 5 segundos. Los fallos conservan el mensaje pendiente y programan reintentos desde 10 segundos hasta un máximo de una hora. Se registran intentos, siguiente reintento y acuse. El envío exige HTTPS salvo pruebas en localhost y no reenvía credenciales por redirecciones.

## Datos concretos para pedir a TI o al proveedor

1. Nombre del producto Softland, versión/build, empresa y modalidad local o cloud.
2. Módulos/licencias disponibles: WMS, Inventario y Facturación, Notas de Venta y otros necesarios.
3. Contrato de intercambio o API/webservice autorizado; URL de prueba y autenticación.
4. Correspondencia de bodega 08, unidades base, códigos y reservas; documentos que originan y confirman un despacho.
5. Mecanismo soportado para avisos, confirmación de documentos, errores, anulaciones y deduplicación.
6. Responsable técnico, datos de prueba y criterio de conciliación contra saldos reales.

El encargado puede registrar los datos no secretos en **Softland → Completar ficha de conexión**. Esa ficha documenta el acuerdo; no activa una conexión solamente por completarla.

## Validación y despliegue

Las pruebas usan bases temporales y un receptor HTTP local; no se realizaron escrituras en el ERP de INGEFIX. Se comprueba que un aviso no termine en el canal de picking, que el conteo no ajuste el ERP y que la reserva/posición se valide como una operación completa.

La instalación operativa necesita almacenamiento persistente de la base. Un despliegue que recree SQLite al reiniciar perdería reservas, tareas y acuses: debe configurarse almacenamiento durable antes de utilizarlo como control real. La disponibilidad de un sitio de demostración no acredita esa persistencia ni la conexión empresarial.
