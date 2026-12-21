# Instagram Reels · v0.2

Cola independiente de YouTube. No se reutilizan autorizaciones de Upload-Post.
El operador configura el acceso a una cuenta profesional; el programa comprueba
el ID de esa cuenta antes de enviar un archivo y antes de publicar.

## Preparar la primera conexión sin publicar

1. En [Meta for Developers](https://developers.facebook.com/apps/), usá tu
   cuenta de desarrollador y agregá Instagram con Instagram Login a una app de
   desarrollo. Agregá tu cuenta profesional como cuenta de prueba y aceptá la
   invitación si aparece. Meta debe conceder acceso básico y publicación de
   contenido para esa cuenta. Para cuentas de otros creadores puede requerirse
   revisión y acceso avanzado.
2. Instalá `python -m pip install -e ".[instagram]"`. Configurá de forma
   privada `PUBLISHER_IG_ACCESS_TOKEN` con el token de usuario de Instagram
   de esta app (no el de Facebook, ni el de Upload-Post). No lo pegues en
   ChatGPT, GitHub ni un historial de comandos. Usá variables secretas del
   entorno o un gestor de secretos. `PUBLISHER_IG_API_VERSION` es opcional.
3. Corré `python -m publisher.instagram_cli verify-account`. Solo consulta el
   ID y nombre de usuario; no envía archivos, no crea un Reel. Guardá el ID
   correcto como `PUBLISHER_IG_ACCOUNT_ID` en el entorno del trabajador.
4. Para subir video, configurá un bucket S3 privado con **los cuatro controles
   de Block Public Access activos** y `PUBLISHER_IG_S3_BUCKET`. Usá identidad
   AWS de mínimo alcance: `s3:GetBucketPublicAccessBlock` para ese bucket y
   `s3:PutObject` / `s3:GetObject` bajo `pueblo-raro/instagram/<perfil>/`.
   El trabajador cifra el objeto en S3 y da a Meta un enlace de lectura
   firmado que vence en 15 minutos. No hay enlace público permanente. No se
   imprimen los enlaces. Poné una regla de expiración de 1 día para ese
   prefijo (y versiones antiguas si activás versionado). S3 puede tener
   cargos: no se crea un bucket ni se activa facturación automáticamente.

## Preparar y aprobar

Registrá un MP4 con `python -m publisher stage RUTA.mp4` (mismo perfil y
directorio de datos). Luego:

```text
python -m publisher.instagram_cli draft ID_MP4 --account ID_INSTAGRAM --title "En este pueblo..." --description "Descripción del Reel" --at 2027-01-05T17:00:00-03:00
python -m publisher.instagram_cli list
python -m publisher.instagram_cli approve ID_DEL_TRABAJO
python -m publisher.instagram_cli work
```

Usá una fecha futura local con zona. Los últimos dos comandos **no publican**:
la aprobación habilita el trabajo y `work` por defecto muestra la cola.
Solo `python -m publisher.instagram_cli work --live --watch` ejecuta un
trabajador real que reclama trabajos aprobados a partir de su hora. La API de
contenedores no acepta una hora de publicación: el proceso debe seguir activo
y puede haber demora de procesamiento. Después de 15 minutos el sistema no
publica tarde sin revisión. Si la publicación resulta dudosa conserva los
datos de reconciliación y **no reintenta** automáticamente.

No hay subida privada equivalente a YouTube en este adaptador. Para verificar
sin publicar usá `verify-account` y las pruebas simuladas.
Carpeta de datos, SQLite, tokens y MP4 se mantienen fuera de GitHub. El código
sigue siendo local; no se instaló como plugin remoto de ChatGPT.

Fuentes: [Instagram Login y permisos](https://developers.facebook.com/docs/instagram/platform/instagram-api/changelog/),
[colección oficial de Meta para Instagram](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api).
