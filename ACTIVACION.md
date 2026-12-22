# Activar Pueblo Raro Publisher 0.5 en privado

Para que la confirmación desde ChatGPT inicie los envíos, usá [el asistente de Jarvis](JARVIS.md). Los comandos de túnel independientes que siguen son para instalaciones de borradores o aprobación sin inicio automático de trabajadores. No ejecutes los dos clientes a la vez.

La instalación actual de demostración no se actualiza por guardar código en GitHub: hay que ejecutar este servidor y refrescar sus herramientas en ChatGPT. No es una instalación pública multiusuario. El programa no incluye tokens, medios de muestra ni credenciales.

## 1. Instalar y verificar

En Windows podés usar [el panel local](README.md#panel-de-windows) con `PANEL PUEBLO RARO.cmd`. Si no existe el entorno virtual, el acceso intenta instalarlo. Verificá que el complemento actualizado muestre `prepare_campaign`, `preview_campaign` y `campaign_status`. La herramienta `approve_campaign` requiere permiso explícito de aprobación remota y está desactivada por defecto.

En la carpeta del código, con Python 3.11+, FFmpeg y ffprobe en PATH, ejecutá en PowerShell

```powershell
& ".\INSTALAR EN WINDOWS.cmd"
if ($LASTEXITCODE -ne 0) { throw "Falló la instalación o la verificación" }
$env:PUBLISHER_DATA = "$env:LOCALAPPDATA\PuebloRaroPublisher"
$env:PUBLISHER_TENANT = "pueblo-raro"
.\.venv\Scripts\python.exe -m publisher.operator check
```

El instalador crea o reutiliza `.venv`, instala el proyecto editable con los tres extras y ejecuta las pruebas. Para repetir el diagnóstico usá `VERIFICAR EN WINDOWS.cmd`. El perfil predeterminado sigue siendo `demo`. Repetí ambas asignaciones de entorno en cada terminal o servicio del perfil privado.

**Si venís de 0.5**, la carpeta predeterminada de Windows cambió de `.publisher-data` a `%LOCALAPPDATA%\PuebloRaroPublisher`. No se trasladan datos automáticamente. Si usabas la anterior, fijá `PUBLISHER_DATA` a su ruta absoluta y revisá la cola antes de registrar videos de nuevo. Para moverla, detené primero el servicio y los trabajadores y conservá juntos bases, medios, manifiestos y credenciales fuera del proyecto.

## Conexión rápida con ChatGPT en Windows

Para iniciar el túnel al entrar en Windows, cerrá cualquier cliente anterior y ejecutá `AUTOMATIZAR CHATGPT.cmd` una vez. Usá una [clave de ejecución restringida](https://platform.openai.com/api-keys) con permisos **Tunnels Read y Use** en la organización del túnel. Confirmá con `GUARDAR` e ingresala en la terminal. Se guarda en el Administrador de credenciales de tu usuario de Windows. El acceso directo de Inicio guarda el perfil y la ruta, sin la clave. Si la clave vence, repetí la configuración. No muevas la carpeta del proyecto sin volver a configurar el acceso directo.

El inicio automático permite preparar borradores y consultar la cola. No habilita aprobaciones ni arranca trabajadores. Para quitarlo, cerrá el cliente y ejecutá `.\.venv\Scripts\python.exe -m publisher.connect --tenant pueblo-raro --disable`. Esto elimina el acceso directo y la copia local de la clave. La revocación se realiza por separado en OpenAI Platform.

El acceso directo `CONECTAR CHATGPT.cmd` usa el perfil `pueblo-raro` si no definiste otro. Abre el túnel existente con la cola persistente y permite consultas, borradores y vistas previas. Cada instancia de `publisher.bridge` usa un puerto aleatorio de loopback con un token efímero. No hace falta arrancar el servidor por separado. No inicies dos clientes para el mismo túnel.

1. En este equipo ya se preparó el cliente. Para instalarlo en otro Windows x64, extraé el ZIP de [OpenAI tunnel-client v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) en `%LOCALAPPDATA%\PuebloRaroPublisher\tools\v0.0.23` y definí `CONTROL_PLANE_TUNNEL_ID`. El lanzador verifica el SHA-256 del ejecutable de esa versión.
2. Usá `.\.venv\Scripts\python.exe -m publisher.connect --check` para comprobar cliente e ID sin abrir el túnel. Al abrir el acceso directo, ingresá la clave restringida de ejecución de Tunnels solo en el indicador oculto de la terminal. Mantenela abierta. Refrescá las herramientas del complemento en ChatGPT. Comprobá que aparecen `platform_status`, `list_numbered_batch` y `prepare_tiktok_inbox`. Si solo aparecen tres herramientas seguís viendo la demo anterior.
3. Registrá los archivos con el comando de la sección 3. Pedile a ChatGPT que liste el lote y muestre el plan antes de aprobar. Los archivos se leen desde el registro local. El túnel transporta identificadores y metadatos.
4. Para aprobar desde la terminal usá `publisher.operator preview RED ID1 ID2` y luego `publisher.operator approve RED ID1 ID2 --review-id REVISION` con el mismo Python, perfil y orden. Para delegar la aprobación en ChatGPT de forma expresa, cerrá el acceso directo y ejecutá `.\.venv\Scripts\python.exe -m publisher.connect --allow-approval` con el perfil configurado. Confirmá en la terminal y refrescá las herramientas. Este modo genera una segunda credencial de aprobación. Habilitalo solo para un complemento privado del titular.
5. La aprobación permite que un trabajador activo procese el trabajo. El túnel no inicia trabajadores. Revisá todos los aprobados del perfil antes de habilitar una red. El modo continuo puede consumir también aprobaciones nuevas. Para TikTok leé [el flujo de entrega al editor](TIKTOK.md).

La configuración manual de servidor y cliente de la sección 3 es una alternativa al acceso directo.

## 2. Conectar las cuentas

- **YouTube:** seguir la sección de Google OAuth del README. El titular inicia sesión y autoriza el canal correcto. Verificá el ID correcto en YouTube Studio antes de copiarlo. El worker sí usa `videos.insert` para programar; mantiene el video privado antes de `publishAt`.
- **Instagram y Facebook:** seguir [META-ACTIVACION.md](META-ACTIVACION.md); conservá las credenciales en el entorno de tu servicio o gestor de secretos, nunca en MCP ni en mensajes. El titular tiene que conceder las autorizaciones. Instagram necesita el depósito privado compatible con S3; verificá costos, no actives recursos pagos sin permiso.
- **TikTok:** el plugin prepara un plan manual para [TikTok Studio](https://www.tiktok.com/tiktokstudio). El sandbox no habilita Publicación directa pública y una herramienta interna solo para cuentas propias o del equipo no es un caso aceptado para Direct Post. Ver [TIKTOK.md](TIKTOK.md).

```powershell
.\.venv\Scripts\python.exe -m publisher.operator check --verify youtube instagram facebook
```

Verifica identidad, no capacidad de publicar real. Un proyecto de prueba, un token válido o un test con objetos simulados no prueban acceso de producción. El flujo debería comenzar con una prueba privada de YouTube y una prueba por destino de Meta acordada con el titular (Meta puede publicar esos Reels).

## 3. Registrar los videos y conectar la versión nueva

```powershell
.\.venv\Scripts\python.exe -m publisher.operator stage-folder "$([Environment]::GetFolderPath('Desktop'))\Pueblo Raro - 15 videos 3D" --count 15
```

Solo valida y copia al registro local privado; no envía a ninguna red. `list_numbered_batch` recupera el orden y los IDs. Los títulos, destinos y horarios del lote se ven antes de aprobar.

1. Generá el token de borradores con `.\.venv\Scripts\python.exe -m publisher new-api-token`. En el **servidor local**, configurá `PUBLISHER_TENANT_TOKENS` como JSON perfil → token y ejecutá `.\.venv\Scripts\python.exe -m publisher serve` (solo loopback).
2. En el proceso MCP, configurá `PUBLISHER_API_TOKEN` con ese token y usá `.\.venv\Scripts\python.exe -m publisher.mcp_server` por stdio. Aprovechá el [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels) existente, comprobá que apunta a este comando/entorno y refrescá el plugin en ChatGPT. No abras el puerto ni uses una URL pública sin OAuth. En el modo por defecto solo se registran borradores.
3. Para aprobar **desde** el plugin, el propietario debe habilitarlo expresamente: generar otro token distinto de borradores, guardarlo en el servicio local mediante `PUBLISHER_PUBLISH_TOKENS` (mismo formato perfil → token) y activar `PUBLISHER_ALLOW_REMOTE_APPROVAL=1` tanto en el servicio como en el proceso MCP. Solo en ese proceso MCP se configura `PUBLISHER_API_TOKEN` con el token separado. Refrescá la lista de herramientas y dejá activa la confirmación de acciones de escritura. `preview_schedule` muestra destinos, fechas y textos; `approve_schedule` requiere esos mismos IDs y el identificador exacto de la revisión. Por defecto, o con el token de borradores, no se autoriza publicación.
4. Verificá en seco con `.\.venv\Scripts\python.exe -m publisher.operator work --platforms youtube instagram facebook`. Solo después de autorizar el lote y las cuentas, iniciar:

```powershell
.\.venv\Scripts\python.exe -m publisher.operator work --platforms youtube instagram facebook --live --watch
```

Podés activar una red a la vez con `--platforms youtube` y luego sumar las otras. **YouTube** programa en el servidor de YouTube. **Instagram y Facebook** necesitan que el trabajador siga abierto y la máquina despierta a la hora prevista: no se reenvía tarde fuera de su ventana. Son tres colas independientes, con cadencia de 30 minutos por defecto; preparación y confirmación de cada red se verifican por separado. Si se corta una subida y queda dudosa, buscá el ID en la red antes de intentar de nuevo. No hay reintento automático de un envío incierto.
