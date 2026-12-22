# Auditoría local de Pueblo Raro Publisher 0.5

## Segunda revisión del 22 de diciembre

Se vinculó la copia de trabajo al historial de GitHub en una rama separada. Se añadió un flujo de GitHub Actions para ejecutar la suite sin credenciales. La ejecución local en Windows pasó 77 pruebas, incluida la comunicación por stdio con cuatro trabajadores simulados y la aprobación remota opcional de una revisión exacta. El cliente de túnel pasó el control de integridad local. Falta probar la conexión externa, refrescar el complemento y autorizar las cuentas. TikTok incorpora entrega al editor, sin Direct Post. El resto del informe describe la primera revisión.

22 de diciembre de 2026 · Windows · Python 3.15.2

## Alcance y comprobaciones

Se revisaron el mapa, los seis manuales, los módulos de Python, las pruebas, el empaquetado, el verificador y las páginas estáticas. Esta copia carece de historial Git. Antes de sincronizar hay que comparar con GitHub y seleccionar los archivos publicables. No se sincronizó ni desplegó el complemento.

| Área | Archivos y requisitos |
| --- | --- |
| Entrada y gestión | __main__, operator, control, api y mcp_server. API en loopback y MCP por stdio |
| Persistencia y archivos | queue, assets y service. SQLite con WAL, SHA-256 y ffprobe |
| YouTube | oauth y youtube. Cliente OAuth de escritorio |
| Meta | facebook, facebook_cli, instagram, instagram_cli e ig_storage. S3 solo en el flujo real de Instagram |
| TikTok | tiktok_handoff. Plan local para Studio |

El paquete base requiere Python 3.11 o superior. La suite completa necesita FFmpeg, ffprobe y el extra MCP. En el entorno limpio se instalaron mcp 1.30.0, google-auth-oauthlib 1.6.0 y boto3 1.45.6. Las versiones permitidas están en pyproject.toml. No hay bloqueo de versiones transitivas.

Pasaron las 63 pruebas iniciales. La instalación del paquete y la instalación editable mediante el nuevo CMD se probaron en entornos temporales distintos. El instalador pasó 68 pruebas y el diagnóstico local. Tras añadir dos casos de configuración y orden, la suite final pasó 70 de 70. Se usaron medios sintéticos, API local, MCP por stdio y proveedores simulados. Para reproducirlo seguí [ACTIVACION.md](ACTIVACION.md).

## Cambios y límites

- Cada trabajador del operador abre su cola y comprueba su configuración por separado. Si una red falla al iniciar, emite el error y las demás elegidas pueden continuar. El modo de una sola pasada devuelve error si falla alguna.
- Los trabajadores guardan el ID devuelto antes de consultar el resultado. Facebook lo guarda al terminar la transferencia e Instagram también conserva el contenedor durante la preparación. Una interrupción puede dejar el trabajo en `uploading`. Si el corte ocurre antes de recibir o guardar el ID, puede faltar. Revisá la cuenta y la cola antes de intervenir. Ni `uploading` ni `needs_review` se reclaman automáticamente.
- YouTube prioriza el horario más próximo, exige un canal configurado y vuelve a comprobar el margen de cinco minutos antes de transferir. Meta vuelve a comprobar la ventana de quince minutos tras las últimas consultas y antes de solicitar publicación. Una demora posterior de la plataforma sigue siendo posible. Los lotes rechazan desplazamientos horarios con segundos que antes se redondeaban.
- Se unificó la ruta privada predeterminada y se ampliaron las exclusiones de Git. No se migraron datos. El JSON OAuth local todavía requiere protección del usuario del sistema. Quedan pendientes la custodia cifrada y la revisión multiusuario.

## Próximo paso

El diagnóstico sin red del perfil privado no detectó configuración completa en las tres redes. No determina si existen credenciales en otro entorno. Primero corresponde autorizar OAuth de YouTube y comparar el canal exacto. La prueba privada requiere autorización aparte. Después hay que contrastar ID y estado en Studio. Queda pendiente consultar de nuevo el estado tras la hora programada para distinguir programación y publicación efectiva. Meta requiere autorizaciones independientes y TikTok conserva la entrega manual.
