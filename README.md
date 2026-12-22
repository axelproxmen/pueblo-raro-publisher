# Pueblo Raro Publisher

**Para usar Jarvis en Windows abrí [INICIAR JARVIS.cmd](INICIAR%20JARVIS.cmd).** Seguí [la guía de conexión y primera prueba](JARVIS.md). En este modo el complemento puede solicitar la conexión de cuentas y, si lo habilitás expresamente, iniciar los envíos de la campaña confirmada. El antiguo lanzador de borradores tiene otro conjunto de herramientas.

Leé la [activación privada y el cambio de carpeta de datos](ACTIVACION.md) y la [auditoría de la versión 0.5](AUDITORIA.md). TikTok se prepara para Studio.

Prototipo de publicación con revisión humana: **MP4 validado → borrador → aprobación → trabajador de YouTube → estado verificable**. Abierto para que cualquier creador pueda instalarlo contra su propio canal. Los perfiles se aprovisionan por operador: esta versión no es un servicio multiusuario público gestionado.

| Función | Estado |
| --- | --- |
| Registrar MP4 vertical/cuadrado con audio y preparar título, descripción y destino | Implementada |
| Aprobar un lote, cancelar antes del envío, impedir duplicados en el mismo canal | Implementada |
| YouTube privado y programación pública via API oficial | Adaptador implementado; prueba real requiere OAuth, no probado contra tu cuenta |
| MCP local | Consulta, borradores y vista previa. Aprobación opcional con permiso separado |
| Instalación como plugin remoto de ChatGPT | Pendiente de hospedaje HTTPS y OAuth para ChatGPT; no expongas el servidor local a internet |
| Instagram | Adaptador de Reels v0.2, probado de forma simulada; requiere permisos de Meta y almacenamiento privado. Ver [Instagram](INSTAGRAM.md). |
| Facebook | Adaptador de Reels v0.3 con MP4 local y cola aprobada; requiere token de página. Ver [Facebook](FACEBOOK.md). |
| TikTok | [Entrega al editor por API](TIKTOK.md) con aprobación y finalización en TikTok. Studio disponible como alternativa manual |

## Panel de Windows

Abrí **PANEL PUEBLO RARO.cmd**. Usa el perfil `pueblo-raro` salvo que ya hayas configurado otro. El panel y el túnel deben usar el mismo perfil y directorio de datos. Al abrirse lee la cola local sin consultar cuentas ni iniciar envíos. Requiere Python con Tk y las dependencias de [activación](ACTIVACION.md).

1. En YouTube, elegí **Conectar**, ingresá el ID de canal y seleccioná el JSON de cliente OAuth de escritorio de Google. Completá el consentimiento en el navegador. Si ya está conectado, usá **Verificar cuenta**. El JSON de autorización queda en el directorio privado local.
2. En Facebook e Instagram, **Conectar** ofrece el flujo de navegador para apps configuradas o el ingreso local de un token oficial. Seguí [la guía de Meta](META-ACTIVACION.md). Después de verificar la identidad podés guardar la conexión por perfil en el Administrador de credenciales de Windows. El túnel no recibe esos tokens. Instagram requiere además el bucket privado de S3 y permisos AWS. Puede generar cargos.
3. Elegí **Registrar carpeta** para validar y copiar los archivos numerados al registro privado. Esto actualiza el último lote. Prepará los borradores con ChatGPT y pulsá **Actualizar** en el panel.
4. Seleccioná filas con Ctrl o Mayús. **Seleccionar borradores** incluye todos los borradores del perfil, incluso los de otras tandas. Comprobá la selección y pulsá **Revisar y aprobar**. Podés cerrar sin aprobar, solo aprobar o **Aprobar e iniciar envíos reales**. Esta última opción permite publicaciones públicas y puede iniciar transferencias de inmediato. Los trabajadores del panel quedan limitados a los IDs elegidos. Los trabajadores generales que hayas iniciado por separado pueden consumir cualquier trabajo aprobado del perfil.
5. Para ejecutar una selección ya aprobada usá **Ejecutar aprobados**. Mantené la PC encendida y conectada. Cada red se detiene al terminar su selección. Si hay un corte, revisá los estados antes de continuar. Si alguna fila queda en curso o en revisión, no la vuelvas a enviar. Usá **Consultar resultados** y luego **Ver detalle**.

## Preparar y seguir un lote en tres redes

Con el puente actualizado y los MP4 registrados, pedile a ChatGPT que use `list_numbered_batch` y `prepare_campaign`. Indicá los IDs de destino, los títulos, las descripciones, una hora futura con zona y el intervalo en minutos. Un lote de 15 archivos produce hasta 45 borradores. Para adaptar los textos a cada red usá `create_batch_drafts` por separado.

Cada red guarda el lote completo en su propia transacción. Si una devuelve `unconfirmed`, consultá `list_platform_jobs` antes de repetir. Conservá los IDs que devolvieron las demás. Usá `preview_campaign` con las listas de IDs por red para revisar el conjunto en UTC y UTC−03:00. Si habilitaste la aprobación remota, `approve_campaign` acepta las mismas listas y el identificador de esa revisión tras el consentimiento del titular. La aprobación remota no inicia trabajadores. También se puede seguir usando `preview_schedule` para una red.

Una cancelación, cambio de selección u horario vencido invalida la revisión. La aprobación conjunta bloquea las bases elegidas mientras actualiza el lote. Ante un apagón durante el guardado, revisá cada cola antes de continuar. SQLite en modo WAL no garantiza la recuperación conjunta de varios archivos ante un corte. La ejecución de los envíos es independiente por red.

### Consultar resultados

Con autorización para consultar la cuenta, el operador puede actualizar los resultados de hasta 30 trabajos locales por red. Sustituí los IDs por los del lote correspondiente y usá el mismo perfil y carpeta de datos.

```powershell
.\.venv\Scripts\python.exe -m publisher.operator verify-jobs youtube ID1 ID2
.\.venv\Scripts\python.exe -m publisher.operator verify-jobs instagram ID3 ID4
.\.venv\Scripts\python.exe -m publisher.operator verify-jobs facebook ID5 ID6
```

Estas consultas usan las credenciales del operador, guardan el último resultado localmente y nunca reenvían archivos. Si falla la conexión inicial, queda el informe anterior. Mirá siempre la fecha de consulta. Un trabajo sin ID remoto requiere revisión manual.

Desde ChatGPT, `campaign_status` recibe un diccionario de redes y listas de IDs locales. Lee la cola y la última consulta guardada. El campo `state` conserva el estado del envío. Los campos `remote_state`, `verified_at` y `verified_url` se completan según las comprobaciones disponibles. Una entrega incierta sigue bloqueada aunque después aparezca el video.

| Resultado remoto | Interpretación |
| --- | --- |
| `scheduled` / `private` | YouTube conserva el horario futuro o la privacidad solicitada |
| `still_private` / `unexpected_public` | Revisá YouTube Studio por una diferencia de horario o visibilidad |
| `published` | YouTube confirmó video público procesado o Facebook confirmó publicación en la página esperada |
| `reel_confirmed` | Instagram devolvió el Reel y su enlace. No certifica el alcance de la audiencia |
| `unconfirmed` / `failed` / `owner_unconfirmed` | Verificá la cuenta antes de intervenir. Evitá repetir la carga |

## Probar sin tocar redes

Python 3.11+ y FFmpeg/ffprobe en PATH. En Windows usá `py -3` si `python` no está disponible.

```powershell
python -m pip install -e ".[mcp,oauth,instagram]"
python -m unittest discover -s tests -v
python -m publisher --help
ffmpeg -f lavfi -i color=c=0x433277:s=360x640:r=30 -f lavfi -i anullsrc=r=48000:cl=mono -t 2 -c:v libx264 -c:a aac demo.mp4
python -m publisher stage demo.mp4
python -m publisher draft ID_DEL_ARCHIVO --channel ID_DEL_CANAL --title "Prueba privada"
python -m publisher list
python -m publisher approve ID_DEL_TRABAJO
python -m publisher work
```

`work` **sin** `--live` solo muestra qué está aprobado: no reclama la tarea y no hace llamadas a YouTube. Sin `--at`, cualquier subida real queda **privada**; no hay opción de publicar inmediatamente desde esta versión. Para programar, el borrador puede incluir `--at 2027-01-05T17:00:00-03:00` (usá una fecha futura y confirmá la aprobación). El worker puede subirlo antes; YouTube lo mantiene privado hasta `publishAt`. El horario se guarda en UTC. Usá el ID de canal `UC...`, no el @handle. La clasificación como Short queda en YouTube; el validador limita a 3 minutos, con imagen vertical o cuadrada y audio.

## Conectar YouTube para una primera prueba privada

1. En Google Cloud habilitá YouTube Data API v3, configurá la pantalla de consentimiento y agregá tu cuenta como usuario de prueba si corresponde. Creá un cliente **aplicación de escritorio** para OAuth. Descargá el JSON a una carpeta **fuera del repo**.
2. Instalá `python -m pip install -e ".[oauth]"`. Ejecutá `python -m publisher.oauth RUTA_AL_JSON --channel UC_ID_DE_TU_CANAL`. Elegí el canal correcto en el navegador y aceptá el acceso. El retorno solo se escucha en localhost. No pegues credenciales en mensajes.
3. Luego de aprobar un borrador privado, ejecutá `python -m publisher work --live`. Solo este comando autoriza al trabajador a llamar a YouTube; no corre por instalar el proyecto. Revisá `python -m publisher list`; si la carga queda dudosa, figura `needs_review` y **no se vuelve a enviar** automáticamente. Un envío interrumpido puede quedar `uploading`; comprobá si llegó a YouTube antes de cualquier intervención.
4. Para usar una carpeta de datos distinta, definí `PUBLISHER_DATA` igual en el enrolamiento y el worker. Para varios perfiles usá un `PUBLISHER_TENANT` distinto por creador y un worker por perfil separado. En un servidor, el operador también puede inyectar `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` y el canal esperado `YOUTUBE_CHANNEL_ID` vía su almacén de secretos, un proceso por perfil.

El archivo OAuth local se guarda bajo el directorio de datos, no se imprime y no se incluye en el ZIP ni en Git. Ese archivo contiene un secreto: restringí acceso al usuario del proceso y excluilo de exportaciones. Los tokens de una app externa en modo Testing pueden vencer antes de que termine una prueba extensa; reconectar pasa por Google. Revisión de políticas, transporte HTTPS, autenticación de cada usuario y custodia cifrada de secretos son requisitos **antes** de ofrecer hosting a terceros.

## Usar el adaptador MCP

Instalá `python -m pip install -e ".[mcp]"`. Generá un token con `python -m publisher new-api-token`, nunca lo pegues en el repo.
- Servidor local: configurá `PUBLISHER_TENANT_TOKENS` como JSON `{"demo":"TOKEN_PRIVADO"}` y ejecutá `python -m publisher serve`.
- Cliente MCP de escritorio: registrá un servidor **stdio** con comando `python`, args `["-m","publisher.mcp_server"]`, y pasá `PUBLISHER_API_TOKEN` como variable de entorno privada. La URL predeterminada del API es `http://127.0.0.1:8787`.
- El cliente puede consultar la cola. La aprobación sigue en la terminal del operador. No expongas el puerto de loopback al público.

GitHub está pensado para código, pruebas y documentación. El render, videos inéditos, base SQLite, claves y datos de usuarios quedan en almacenamiento local/privado. Esta app no usa cookies de las redes, navegadores automatizados ni scraping para subir.

### Referencias

- [YouTube videos.insert](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert)
- [Propiedades de programación y privacidad en YouTube](https://developers.google.com/youtube/data/reference/rest/v3/videos)
- [Requisitos para conectar un plugin de ChatGPT](https://developers.openai.com/plugins/deploy/connect-chatgpt)
- [Políticas de Direct Post de TikTok](https://developers.tiktok.com/docs/en/content-sharing-guidelines)
