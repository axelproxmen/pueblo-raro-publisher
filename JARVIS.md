# Conectar Jarvis desde Windows

## Una vez por sesión

1. Cerrá el cliente de túnel anterior si sigue abierto. Abrí **INICIAR JARVIS.cmd**. También podés usar **Conectar Jarvis** dentro del panel. Usá este modo solo en un complemento privado al que únicamente tenga acceso el titular. Todos los usuarios de esa conexión comparten los permisos habilitados.
2. Marcá únicamente las redes que querés que puedan realizar envíos reales desde el chat. Si no marcás ninguna, solo podrás configurar, consultar y preparar borradores. Las selecciones se olvidan al desconectar. No se ejecutan aprobaciones viejas. Instagram usa S3, que puede generar cargos.
3. Iniciá la sesión. Si falta la clave de ejecución de OpenAI Tunnels, ingresala en la ventana local. El panel usa el cliente y el ID de túnel de la [instalación de Windows](ACTIVACION.md). El inicio del proceso no garantiza que el túnel tenga acceso al espacio de ChatGPT.
4. Refrescá las herramientas del complemento en ChatGPT. Pedile **«Usá jarvis_status y decime qué redes están habilitadas. Listá el lote numerado sin crear ni enviar nada»**. Si ves solo tres herramientas de borradores, aún estás en la demo. Si falta `publish_campaign`, revisá la selección de redes y refrescá las herramientas.
5. Pedile **«Usá request_setup para conectar YouTube. Esperá mi confirmación antes de pasar a otra cuenta»**. Respondé en el panel local. Podés verificar una conexión guardada o iniciar otra. Usá el JSON OAuth de escritorio de Google y el ID del canal. Para Facebook o Instagram necesitás [la configuración de Meta](META-ACTIVACION.md). Nunca envíes contraseñas, tokens ni archivos de credenciales por chat.
6. Repetí con las demás cuentas que quieras usar. La identidad verificada aparece como `destination_id` en `jarvis_status`. El indicador de almacenamiento solo comprueba la presencia de un nombre de bucket. La comprobación de permisos y la transferencia real son pasos posteriores. Si necesitás otro lote, el parámetro `folder` de `request_setup` abre el selector local.

## Prueba recomendada

Pedile a Jarvis **«Creá con create_draft una prueba privada de YouTube con un único video de prueba, sin horario. Mostrame preview_campaign y esperá mi confirmación»**. Usá un archivo distinto de los videos definitivos. La cola reserva cada archivo para cada destino y evita repetirlo. La aprobación puede iniciar una transferencia real.

## Campaña de producción

- Usá `list_numbered_batch` y `jarvis_status`. Para textos comunes usá `prepare_campaign`. Para textos diferentes por red usá `create_batch_drafts`. No asumas que se prepararon todas las redes. Comprobá los IDs obtenidos.
- Pedí `preview_campaign` con los IDs exactos por red. Revisá destino, visibilidad, textos y horarios. Tras la confirmación explícita del titular, `publish_campaign` aprueba la revisión e inicia solo esos IDs. Cada trabajador vuelve a comprobar la cuenta. El modo del panel no ofrece las antiguas herramientas de aprobación sin ejecución.
- Mantené el panel abierto y la PC despierta y conectada. `worker_started` indica que se lanzó el proceso. Verificá el progreso con `campaign_status` y `jarvis_status`. La publicación de Meta puede demorarse. YouTube puede quedar programado en el servidor.
- Una vez que el proceso de esa red termine, pedí `refresh_campaign` para comprobar los IDs remotos, especialmente después de la hora de YouTube. Luego consultá `campaign_status` para ver el resultado y fecha de la última comprobación. Si falta un ID, revisá la cuenta. Nunca reenvíes ante una respuesta incierta.
- Si el lanzamiento falla tras la aprobación, revisá el estado individual. Para los que sigan aprobados y sin envío, usá la selección del panel. **Desconectar Jarvis** cierra el acceso remoto. Los envíos ya iniciados siguen en curso. Cancelá los pendientes desde la cola local si corresponde.
