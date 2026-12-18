# USB & DISK REPAIR PRO

Herramienta para Windows 10 y 11 para diagnosticar y reparar unidades de almacenamiento USB, discos duros HDD y SSD secundarios.

## Funciones
- Detecta unidades USB, HDD y SSD que no sean el disco del sistema ni el de arranque.
- Muestra letra, tipo de conexión, modelo, sistema de archivos, capacidad, espacio libre y estado informado por Windows.
- Analiza el sistema de archivos con CHKDSK (modo de análisis).
- Repara errores lógicos en volúmenes reconocidos con CHKDSK /f /x, previa confirmación.
- Incluye diagnóstico de unidades RAW: vuelve a comprobar la unidad y explica por qué CHKDSK no puede reparar un volumen RAW. Si sigue en RAW, pregunta antes de abrir la reconstrucción destructiva.
- Permite mostrar archivos ocultos y de sistema.
- Permite quitar el atributo de solo lectura por software.
- Puede formatear o reconstruir una unidad que no tenga partición utilizable.
- Prueba de lectura/escritura de archivos para ayudar a detectar errores de almacenamiento.
- Historial persistente de hasta 5.000 eventos: operaciones iniciadas, completadas o fallidas, diagnósticos RAW y cambios observados.
- Vigilancia automática cada 30 segundos mientras la aplicación está abierta: detecta conexiones/desconexiones, cambios de letra, sistema de archivos, estado reportado por Windows, solo lectura, capacidad y variaciones importantes del espacio libre.
- Ventana «Ver historial» para consultar los eventos registrados.

## Seguridad importante
- El programa excluye el disco que contiene Windows y el disco de arranque para reducir el riesgo de dañar el equipo.
- Formatear o reconstruir elimina los datos de la unidad seleccionada. No lo hagas sin copia de seguridad.
- Una unidad RAW no siempre puede repararse sin pérdida. La opción RAW no formatea ni reconstruye automáticamente: si sigue RAW, pide confirmación antes de ofrecer reconstrucción. Si necesitas archivos, cancela y usa recuperación de datos primero.
- CHKDSK puede modificar el sistema de archivos. Si la unidad hace ruidos extraños, desaparece, se desconecta o contiene datos irremplazables, deja de usarla y considera recuperación profesional antes de repararla.
- Quitar atributos ocultos no elimina malware.
- Quitar solo lectura por software no puede reparar un bloqueo físico o un dispositivo cuya memoria se haya puesto en modo protegido por desgaste.
- Una prueba de lectura/escritura no certifica que un disco esté sano ni reemplaza una prueba SMART del fabricante.
- La vigilancia registra únicamente lo que Windows informa; no equivale a SMART completo, no predice fallos y no garantiza detectar todos los problemas físicos. La aplicación debe permanecer abierta para vigilar. El historial se guarda localmente en `%LOCALAPPDATA%\\USB_DISK_REPAIR_PRO\\history.json`.
- No se puede reparar daño físico con software.

## Descargar
1. Abre la pestaña **Actions** del repositorio.
2. Entra en la ejecución más reciente que haya terminado correctamente (marca verde).
3. En **Artifacts**, descarga `USB_REPAIR_PRO`.
4. Extrae el ZIP y ejecuta `USB_REPAIR_PRO.exe`. Para operaciones de reparación, Windows puede solicitar permisos de administrador.

## Estado del proyecto
Versión en desarrollo. La compilación de Windows se realiza mediante GitHub Actions. La prueba automática comprueba que la aplicación pueda iniciar su interfaz y enumerar discos en el entorno de compilación; todavía se necesitan pruebas con unidades físicas reales antes de considerar estable cada función.

## Limitaciones
No recupera archivos borrados, no repara sectores físicamente dañados, no desbloquea protecciones físicas y no debe utilizarse como sustituto de una copia de seguridad.
