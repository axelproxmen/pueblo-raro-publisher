# Facebook Reels · v0.3

El publicador envía el MP4 directamente a Meta, sin S3 ni un servicio de
crossposting. La cola está separada de Instagram y YouTube. No crea
publicaciones mientras no haya una orden aprobada y un trabajador activo.

## Primero, verificar la página sin subir nada

1. En [Meta for Developers](https://developers.facebook.com/apps/), prepará una
   app con acceso a la API de Facebook. Autorizala desde una cuenta que pueda
   crear contenido en la página. El token tiene que ser **de la página**, no
   de un perfil personal ni de Instagram. Meta documenta para videos de página
   los permisos de publicación, lectura de interacción y listado de páginas
   (`pages_manage_posts`, `pages_read_engagement`, `pages_show_list`).
   Para otros usuarios o modos de producción puede requerirse revisión.
2. Colocá el token de la página como secreto de entorno
   `PUBLISHER_FB_PAGE_TOKEN` en la máquina que corre el programa, y el ID
   como `PUBLISHER_FB_PAGE_ID`. No pegues el token en chats ni en GitHub.
   La versión de Graph se puede fijar con `PUBLISHER_FB_API_VERSION`.
3. Corré `python -m publisher.facebook_cli verify-page`. Solo devuelve ID
   y nombre. Si no es la página correcta, no sigas con una publicación.

## Programar el Reel

```text
python -m publisher stage ARCHIVO.mp4
python -m publisher.facebook_cli draft ID_MP4 --page ID_PAGINA --title "Título" --description "Descripción" --at 2027-01-05T17:00:00-03:00
python -m publisher.facebook_cli approve ID_TRABAJO
python -m publisher.facebook_cli work
```

Usá una fecha futura con zona. Esta v0.3 adopta el perfil de la colección
oficial de Meta: video 9:16 de al menos 540×960, 23 fps o más, 4–60 segundos;
nuestro export usa H.264/AAC. No recorta ni cambia el video sin que lo decidas.

`work` solo muestra lo aprobado; **no publica**. `python -m
publisher.facebook_cli work --live --watch` requiere el token y deja un
trabajador activo: empieza la subida a la hora aprobada, publica al completar y
consulta a Meta antes de marcar `published`. No se usa la agenda nativa del
proveedor para este flujo; si el servicio está apagado o pasa la ventana de
15 minutos, queda para revisión. Un envío incierto conserva el ID remoto
cuando se conoce y no crea un segundo Reel automáticamente.

Esto usa la API oficial y no contrata ningún plan. Igual necesitás una
computadora o servidor activo y permisos vigentes. No se probó con una página
real en esta versión; las pruebas de red son simuladas.

- [Colección oficial Meta: Facebook Reels](https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api)
- [Graph: Page Video Reels](https://developers.facebook.com/docs/graph-api/reference/page/video_reels/)
- [Permisos para publicar videos en páginas](https://developers.facebook.com/docs/graph-api/reference/page/videos/)
