# Pueblo Raro para Codex

En una conversación nueva de Codex escribí:

> $pueblo-raro Mostrame el lote registrado y qué cuentas están configuradas. No publiques nada.

Se usa el servidor local `pueblo_raro_local`. El chat de Codex inicia el proceso Python por stdio. No se necesita un cliente de túnel ni abrir una aplicación de escritorio. Esta instalación corresponde al usuario local de Codex. El complemento privado de ChatGPT web se administra por separado.

## Instalar en otro equipo Windows

Con Codex CLI, Python 3.11 o posterior, FFmpeg y ffprobe en PATH, ejecutá en la raíz de la copia de código:

```powershell
py -3 -m pip install --user -e ".[mcp,oauth,instagram]"
codex plugin marketplace add "$PWD"
codex plugin add pueblo-raro@pueblo-raro
codex plugin list -m pueblo-raro
codex mcp get pueblo_raro_local
```

Conservá la carpeta de código. El catálogo es local y la instalación de Python es editable. Para actualizar el manifiesto de una versión instalada, volvé a instalar el plugin después de revisar el cambio. Si Codex estaba abierto, iniciá una conversación nueva o reiniciá el cliente para recargarlo.

## Conectar y publicar

1. Pedí `account_status` para consultar la configuración sin contactar a las redes. Usá `verify_account` para comprobar la identidad de una cuenta ya conectada.
2. Pedí conectar YouTube con el ID UC del canal. Seleccioná el JSON de cliente de escritorio de Google cuando se abra el selector del sistema. Completá el consentimiento en el navegador. Para Facebook e Instagram usá el ID de página o de cuenta profesional y el [JSON privado de la app Meta con su retorno HTTPS](META-ACTIVACION.md). La extensión puede reutilizar las conexiones de Meta guardadas en Windows. No adjuntes claves al chat. Instagram sigue requiriendo almacenamiento S3 privado y puede generar cargos.
3. Consultá `list_numbered_batch`. Solo si querés reemplazar la selección, pedí registrar una carpeta con videos numerados desde 1.mp4.
4. Pedí preparar los borradores y ver la campaña completa. Antes de confirmar comprobá que aparezcan todas las redes, horarios y textos. Para una prueba privada de YouTube usá un archivo separado del lote final.
5. La herramienta `publish_campaign` requiere los IDs y la revisión obtenida en esa sesión. Comprueba las identidades y lanza procesos solo para esa selección. Mantené la PC encendida y conectada durante la ejecución. Cerrar el chat no cancela una transferencia ni anula las autorizaciones.
6. Consultá `campaign_status` para ver la cola o `refresh_campaign` para actualizar los resultados desde las redes. Si se interrumpe un envío, comprobá su estado antes de cualquier intervención. No se vuelve a subir automáticamente.

La extensión usa el perfil `pueblo-raro` por defecto y el almacenamiento privado de Windows. Los videos, SQLite y credenciales quedan fuera del paquete del plugin.
