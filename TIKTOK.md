# TikTok · entrega al editor y alternativa manual

## Entrega al editor mediante la API oficial

El destino `tiktok_inbox` permite preparar una transferencia por MP4. Requiere una app habilitada para [Upload](https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video), autorización del titular para `video.upload` y `user.info.basic`, y un token vigente. Configurá `PUBLISHER_TT_TOKEN` y `PUBLISHER_TT_OPEN_ID` en el entorno privado del operador. El identificador es el open_id de la cuenta para esa app. No uses el @usuario. No hay renovación automática. La prueba anterior en sandbox no demuestra que estos permisos estén activos.

Con autorización, verificá la identidad usando `python -m publisher.operator check --verify tiktok_inbox`. En ChatGPT usá `prepare_tiktok_inbox` y `preview_schedule` con el destino `tiktok_inbox`. El texto queda local para copiarlo al editor. No se acepta horario. Revisá y aprobá la transferencia concreta antes de iniciar el trabajador. `python -m publisher.operator work --platforms tiktok_inbox` muestra los aprobados. Solo con permiso para transferir el siguiente video, añadir `--live` inicia la carga.

El estado `inbox_delivered` indica que TikTok informó el envío de una notificación. Abrila en TikTok para editar, elegir audiencia y completar la publicación. Si figura `needs_review` o `uploading`, revisá la cuenta y el identificador de transferencia antes de intervenir. El trabajador solo repite consultas de estado durante el procesamiento. No vuelve a enviar el MP4.

## TikTok Studio · entrega manual

Este módulo **no sube, programa ni publica nada**. Prepara un plan local de
videos ya aprobados **para revisión en Studio**. No crea borradores remotos,
usa tokens, abre el navegador ni envía los MP4 a otro servicio. Las horas
son propuestas: no reservan un horario en TikTok.

## Preparar el plan

1. Usá el staging local del publicador (para el mismo perfil que usará el
   plan). Los archivos se guardan por SHA-256 en `RAÍZ/media/PERFIL`.
2. Verificá como operador los videos, captions y fechas. Guardá un manifiesto
   JSON **local** con los videos ya aprobados para esta revisión. Ejemplo
   (reemplazá el identificador por el SHA-256 real que devuelve staging):

   ```json
   [
     {
       "job_id": "reel-03",
       "asset_id": "0000000000000000000000000000000000000000000000000000000000000000",
       "caption": "En este pueblo, el helado nunca es lo que parece. #PuebloRaro",
       "publish_at": "2027-01-05T17:00:00-03:00"
     }
   ]
   ```

3. Ejecutá desde la misma computadora:

   ```text
   python -m publisher.tiktok_handoff --root RAÍZ --tenant PERFIL aprobados.json
   ```

El JSON se escribe en stdout. Incluye `manual_required`, `live: false`, la ruta
local del archivo y los horarios (con offset original y en UTC), ordenados por
instante y luego por `job_id`. Conservá el manifiesto y la salida en privado:
pueden incluir rutas, texto inédito y calendario. No los publiques en GitHub.
Se comprueba que cada MP4 coincide con el SHA-256 aprobado y sigue pasando
el perfil local de ffprobe: MP4 vertical o cuadrado, H.264/AAC, hasta tres
minutos y 250 MiB. No equivale a un control completo fotograma a fotograma
ni a una validación de elegibilidad por TikTok. No edites los archivos staged;
si hay un cambio, prepará y revisá el MP4 nuevo.

La CLI supone que quien la ejecuta controla el almacén local y ya revisó
cada elemento. Para integración autenticada, llamá a
`build_plan(root, tenant, approved_assets)` y construí registros
`ApprovedTikTokAsset(job_id, asset_id, caption, publish_at)` exclusivamente
desde aprobaciones verificadas del perfil autenticado, no desde un JSON
recibido por red. Es una operación local de solo lectura.

## Revisar en Studio

Entrá en [TikTok Studio](https://www.tiktok.com/tiktokstudio), verificá la
cuenta que está abierta y elegí **Cargar**. Seleccioná el MP4 local correcto
y pegá su caption. Revisá el video, la portada, el sonido, la audiencia y los
avisos de contenido/disclosure que correspondan. Si tu cuenta muestra una
opción de programación, verificá la zona horaria y la fecha antes de
confirmarla. Si no está disponible o ya pasó la hora del plan, volvé a elegir
el horario; no interpretes el plan como autorización para publicar ahora.
Si un intento queda incierto, revisá las publicaciones en Studio antes de
volver a subirlo. Confirmá manualmente qué quedó programado o publicado.

## Si en el futuro se desarrolla una app para terceros

La [guía oficial de Content Sharing](https://developers.tiktok.com/docs/en/content-sharing-guidelines)
no admite Direct Post como una utilidad interna para subir a las cuentas
propias o del equipo. El propósito debe ser que creadores de una audiencia
amplia compartan contenido original; el sandbox no convierte este caso de uso
en elegible. Según la [guía de Direct Post](https://developers.tiktok.com/docs/en/content-posting-api-get-started),
una app elegible tendría que registrar la app, activar Content Posting API y
Direct Post, conseguir aprobación del permiso `video.publish`, pedir su
autorización a cada creador y superar la auditoría de TikTok para levantar la
restricción de visibilidad privada de clientes no auditados. Ningún paso de
Studio sustituye esos requisitos y la auditoría no se da por concedida.

La app debería consultar los datos actuales del creador al presentar la
pantalla de publicación; mostrar la cuenta de destino, respetar los
límites de duración y disponibilidad que devuelva TikTok, ofrecer
privacidad elegida por el usuario sin un valor preseleccionado, respetar
opciones de interacción y disclosure, mostrar una vista previa, permitir
editar el texto sugerido y obtener consentimiento expreso antes de transferir
contenido. La [guía de Upload](https://developers.tiktok.com/docs/en/content-posting-api-get-started-upload)
describe otro flujo: `video.upload` entrega contenido al editor de TikTok
y el usuario debe completar el proceso en TikTok. Direct Post sigue fuera de esta versión.
