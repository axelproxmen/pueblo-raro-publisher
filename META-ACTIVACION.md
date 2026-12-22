# Activar Instagram y Facebook sin publicar por accidente

## Conexión desde Jarvis o el panel

En **Conectar**, elegí el navegador si administrás una aplicación Meta con OAuth configurado. La alternativa es ingresar un token oficial directamente en Windows, como se explica más abajo. La conexión de Facebook usa una página. La de Instagram requiere una cuenta profesional y una aplicación con Instagram Login. Usá archivos separados.

El flujo de navegador es para el operador de la app en su propio equipo. Requiere una URL HTTPS registrada que llegue al servidor local en 127.0.0.1, con un certificado válido y confiable para el nombre elegido. El servidor temporal escucha solo en loopback durante cuatro minutos. El equipo debe resolver el nombre hacia loopback y Meta debe admitir la URL exacta. No abras el puerto a internet ni desactives las verificaciones de certificados. La clave privada PEM debe ser legible por el proceso y estar protegida por permisos del sistema. No distribuyas el secreto de la aplicación.

Ejemplo de estructura para un JSON privado fuera del repositorio. Reemplazá todos los valores por los de tu app y certificado.

```json
{
  "platform": "instagram",
  "client_id": "ID_NUMERICO_DE_LA_APP",
  "client_secret": "SECRETO_LOCAL",
  "redirect_uri": "https://login.example.org:9443/oauth/instagram",
  "certificate": "C:/Privado/certificado.pem",
  "private_key": "C:/Privado/clave.pem"
}
```

Para Facebook, usá `facebook`, sus credenciales y el sufijo `/oauth/facebook`. El navegador vuelve a la dirección configurada. Elegí la cuenta o página, verificá su identidad y decidí si querés guardar la conexión en Windows. Facebook muestra hasta 100 páginas y filtra las que indican CREATE_CONTENT. La aplicación no renueva automáticamente tokens vencidos. Los flujos de navegador se probaron con respuestas simuladas.

Referencias de Meta para [Instagram Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login), [Facebook Login](https://developers.facebook.com/docs/facebook-login/guides/advanced/manual-flow/) y [páginas](https://developers.facebook.com/docs/pages-api/getting-started/).

Son dos conexiones diferentes. Una aprobación local permite trabajar un video, pero no concede permisos en Meta. El plugin remoto prepara y consulta borradores; las credenciales y los procesos de publicación se quedan en el equipo del operador. No reutilices tokens de otra integración.

## 1. Prepará el equipo y las credenciales

- En la carpeta del proyecto: Python 3.11+, `ffprobe -version` y `python -m pip install -e ".[instagram]"`. Usá **la misma carpeta de datos y perfil** al registrar el MP4 y manejar sus trabajos. En Windows la carpeta por defecto es `%LOCALAPPDATA%\PuebloRaroPublisher` y el perfil por defecto es `demo`; para producción usá un perfil separado.
- Guardá los tokens solo como secretos del proceso que corre el trabajador. No los pegues en chats, capturas, repositorios, historial de terminal ni registros. La instalación no concede permisos en Meta ni migra autorizaciones de Upload-Post.
- Facebook es la primera prueba más sencilla si ya administrás una **Página**: recibe el archivo directamente y no requiere AWS. En ambos casos, verificá identidad antes de pensar en subir un Reel.

### Facebook Reels

1. En [Meta for Developers](https://developers.facebook.com/apps/) usá una app propia con acceso a la API, cuenta con capacidad `CREATE_CONTENT` en la Página y los permisos `pages_manage_posts`, `pages_read_engagement` y `pages_show_list`. La referencia de videos de Página lista esos permisos. Para autorizar otras páginas fuera de tus propios roles de prueba, comprobá con Meta el nivel de acceso y la revisión antes de ofrecerlo a terceros.
2. El flujo oficial [lista las páginas administradas](https://www.postman.com/meta/facebook/request/bqfxwbp/get-access-tokens-of-pages-you-manage) con un token de usuario de la app y devuelve sus tokens de Página. Elegí únicamente la Página de destino. El trabajador usa su token de **Página** (`PUBLISHER_FB_PAGE_TOKEN`) y el ID de esa Página (`PUBLISHER_FB_PAGE_ID`), no el token de usuario ni el de Instagram.
3. Ejecutá `python -m publisher.facebook_cli verify-page` y compará ID y nombre con la Página esperada. Es lectura solamente: que funcione prueba identidad, no permiso de publicación. El token debe seguir vigente; revisalo en las herramientas oficiales de Meta si se revoca el acceso, cambian los roles o falla el trabajador.

Fuentes: [permisos Page Videos](https://developers.facebook.com/docs/graph-api/reference/page/videos/), [Page Video Reels](https://developers.facebook.com/docs/graph-api/reference/page/video_reels/) y [flujo de carga directa de Reels](https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api).

### Instagram Reels

1. Usá una cuenta **profesional** (Creador o Empresa) y configurá **Instagram API with Instagram Login**, que es el modo implementado. En desarrollo, agregá o autorizá la cuenta propia en los roles de prueba de la app y aceptá la invitación si corresponde. Este modo usa un token de usuario de Instagram con `instagram_business_basic` e `instagram_business_content_publish`; no usa un token de Página. Si vas a incorporar cuentas de otros, consultá en el panel de Meta las exigencias de acceso avanzado y App Review. Un repo público no reemplaza la revisión.
2. Guardá `PUBLISHER_IG_ACCESS_TOKEN`. Ejecutá `python -m publisher.instagram_cli verify-account` para ver la identidad de la cuenta y guardá el ID devuelto en `PUBLISHER_IG_ACCOUNT_ID`. Es solo lectura: no confirma el permiso de publicación ni el almacenamiento. El trabajador no renueva tokens por su cuenta; administrá su vigencia fuera del plugin y volvé a verificar el ID al rotarlos.
3. Configurá `PUBLISHER_IG_S3_BUCKET` con un bucket AWS S3 **privado**, los cuatro controles de Block Public Access y una identidad AWS dedicada. El código necesita `s3:GetBucketPublicAccessBlock` para ese bucket y `s3:PutObject` / `s3:GetObject` solo en `pueblo-raro/instagram/<perfil>/`. Configurá caducidad de objetos y de versiones antiguas si hubiera versionado. No hagas público el bucket: Meta recibe un enlace HTTPS firmado de solo lectura de 15 minutos. Quien tenga el enlace podría leerlo hasta que venza; no lo registres ni lo compartas. S3 puede tener cargos de almacenamiento/transferencia. Si no querés asumir ningún cargo potencial de AWS, no actives esta ruta.
4. Esta versión usa `video_url` para que Meta descargue el MP4. La variante de carga reanudable documentada por Meta usa Facebook Login for Business; no reemplaces credenciales ni endpoints en esta implementación para intentar evitar S3.

Fuente: [Meta Instagram Content Publishing, requisitos por tipo de login](https://developers.facebook.com/documentation/instagram-platform/content-publishing).

## 2. Ensayo local sin publicación

1. Usá un MP4 propio vertical 9:16, 1080×1920, 30 fps, H.264/AAC, de entre 4 y 60 s (perfil conservador del validador local de Facebook). Registralo con `python -m publisher stage "RUTA.mp4"` y conservá el ID.
2. Creá un borrador local con `python -m publisher.facebook_cli draft ID_MP4 --page ID_PAGINA --title "Título" --at "2027-01-05T17:00:00-03:00"` o con `python -m publisher.instagram_cli draft ID_MP4 --account ID_INSTAGRAM --title "Título" --at "2027-01-05T17:00:00-03:00"`. Sustituí fecha, ID y título. Usá una fecha futura y zona horaria explícita.
3. Mirá el destino, horario y texto con `list`. Un borrador por sí solo no permite publicar. `work` sin `--live` muestra lo aprobado y no envía archivos. No apruebes un trabajo de prueba si ya hay un trabajador real activo en el mismo perfil.
4. Para correr las pruebas con red simulada: `python -m unittest tests.test_facebook tests.test_facebook_worker tests.test_instagram tests.test_instagram_worker tests.test_ig_storage`.

## 3. Qué falta antes de dejarlo automático

- Confirmá la app, permisos, vigencia de las credenciales y medios reales para cada destino. No se verificaron en esta revisión. Para Instagram también falta confirmar el acceso al bucket, facturación aceptada y que Meta pueda descargar.
- Solo después de autorizar explícitamente un **primer Reel real en un destino concreto**, aprobá su trabajo y encendé `work --live --watch` en ese perfil. Un Reel real puede ser público; no es una prueba privada. El manual por plataforma explica el comando. Confirmá publicación, cuenta y enlace antes de activar otra red o una tanda.
- Mantené el trabajador activo a la hora programada, con conexión y sin suspensión. Estos trabajadores arrancan la subida a la hora aprobada; no garantizan publicación en el segundo exacto. La ventana local es de 15 minutos; si se vence, revisá el trabajo. No vuelvas a aprobar otro trabajo por el mismo MP4 si el anterior quedó incierto.
- Si ves `uploading` tras un reinicio, `needs_review`, o un ID remoto sin un enlace, revisá primero la cuenta en Meta. Si tu versión del CLI expone `check ID_TRABAJO`, usalo para obtener el estado remoto sin reenviar el video. Un token que identifica la cuenta o un ID de carga no demuestran que el Reel esté publicado.
