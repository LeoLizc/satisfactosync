# SatisfactoSync: plan

Objetivo: que cualquiera del grupo pueda continuar el mundo compartido sin que otra persona concreta esté conectada, y sin perder ni bifurcar el progreso.

## 1. Decisiones

| Tema | Elección | Motivo |
|---|---|---|
| Almacenamiento | Repo privado de GitHub | Permite escribir el estado solo si nadie lo cambió antes; sirve de bloqueo |
| Archivos `.sav` | Assets de un Release | Hasta 2 GiB por archivo, sin engordar el historial de Git (Git bloquea más de 100 MiB) |
| Estado y bloqueo | `worlds/<id>.json` en el repo | Un solo archivo pequeño por mundo |
| Quién está jugando | Bloqueo propio | No requiere clave de Steam ni perfiles visibles |
| Steam | Solo abre el juego; consulta de amigos opcional | Es una pista, nunca decide |
| Aplicación | Python + tkinter, empaquetada en `.exe` | Los amigos no instalan Python ni Git |

### Almacenamientos descartados

- **Google Drive:** sin escritura condicional fiable, dos personas pueden creer que tienen el bloqueo. Además requiere configurar OAuth.
- **Commits de Git con los `.sav`:** el historial crece con cada partida, límite de 100 MiB por archivo y conflictos binarios.
- **Syncthing:** requiere que dos PC coincidan encendidos y no ofrece bloqueo.
- **S3/R2:** técnicamente válido; más configuración para el dueño. Queda como posible segundo backend.
- **Servidor dedicado:** elimina el problema, pero exige un equipo encendido o pagar hosting.

### Acceso de los amigos

El dueño crea un token *fine-grained* por amigo, limitado a este único repo y con permiso de contenidos. Cada amigo pega un código de invitación; no necesita cuenta de GitHub.

- No sirve que cada amigo cree el suyo: esos tokens no funcionan en repos donde solo se es colaborador.
- Todos los tokens actúan como el dueño. El nombre del jugador lo declara la app: el modelo supone confianza entre amigos.
- Conviene que el repo no contenga nada más. Un token se revoca sin afectar a los demás.
- Se guarda en el Administrador de credenciales de Windows, nunca en el archivo de configuración.

## 2. Estado de cada mundo

```json
{
  "id": "uuid", "display_name": "Fábrica del grupo", "session_name": "Fabrica", "archived": false,
  "current": {
    "version": 42, "asset": "fabrica-v42-a1b2.sav", "sha256": "...",
    "build": 418783, "saved_by": "id-miembro", "saved_at": "..."
  },
  "lock": {
    "id": "uuid", "member": "id-miembro", "device": "uuid", "base_version": 42,
    "acquired_at": "...", "expires_at": "...", "session_id": "opcional"
  }
}
```

Cada PC guarda además un diario local: versión base, hash del archivo descargado, id del bloqueo y subidas pendientes.

## 3. Control de "alguien ya está jugando"

Hay dos protecciones independientes.

**A. Bloqueo con caducidad (evita el problema)**
1. Leer el estado junto con su `sha`.
2. Si está libre o caducado, escribir el bloqueo enviando ese `sha`.
3. Si otro escribió antes, GitHub rechaza la escritura: se vuelve a leer y se muestra quién ganó.
4. Renovar cada 5 min mientras el juego esté abierto. Caduca a los 20 min sin renovar.
5. Las horas se toman del encabezado `Date` de GitHub, no del reloj del PC.

**B. Comprobación de versión al subir (evita el daño si falla A)**
- Se publica como actual solo si `current.version` es la última versión que este PC descargó o publicó **y** no hay un bloqueo vigente de otro.
- Si no, el archivo se sube como **rama de conflicto**. Nunca sobrescribe; el grupo elige cuál continúa.
- Cada publicación del host avanza su propia versión base.

**C. Regla de relevo**

Cuando un bloqueo caduca y otra persona toma el mundo, la última versión publicada pasa a ser la **línea base oficial**. Al volver el host original:

| Situación | Resultado |
|---|---|
| Su bloqueo sigue vigente | Lo recupera y publica con normalidad |
| Caducó y nadie lo tomó | Toma el bloqueo otra vez y publica con normalidad |
| Otro lo tiene ahora, aunque aún no haya publicado | Conflicto |
| Otro lo tomó y publicó | Conflicto |
| Otro lo tomó y salió sin publicar nada | Publica con normalidad: la línea base no avanzó |

Al resolver un conflicto, elegir la rama del host original la publica como versión nueva; la línea reemplazada también se conserva.

Límite: la app no puede impedir que alguien abra Satisfactory por su cuenta y cargue una copia local. En ese caso actúa B.

## 4. Flujo

**Jugar**
1. Recuperar pendientes del diario local.
2. Bloqueo ajeno vigente: mostrar "Ana está hosteando", con su Session ID si lo compartió, y abrir el juego en **modo invitado** (no bloquea ni sube).
3. Libre: tomar el bloqueo **antes** de descargar.
4. Descargar al almacén de la app si hace falta, verificar SHA-256 y copiar a la carpeta de guardados del juego (sección 5).
5. Abrir `steam://rungameid/526870` e indicar qué partida cargar.

**Durante la partida:** renovar el bloqueo y subir cada autoguardado nuevo cuando lleve unos segundos sin cambiar, con un mínimo configurable de 5 min entre subidas. Cuanto más frecuente, menos se pierde en un relevo.

**Al cerrar:** esperar 60 s por si es un reinicio, buscar el `.sav` más reciente de esa sesión, subirlo, publicar la versión, ocultar los archivos locales y liberar el bloqueo.

**Orden de publicación:** primero el asset, después el puntero en el JSON. Un corte a mitad deja como mucho un archivo huérfano, nunca un estado que apunte a algo incompleto.

El `.sav` correcto se identifica por su cabecera (nombre de sesión, fecha, tiempo jugado y build), no por el nombre del archivo.

## 5. Ocultar los mundos compartidos

Fuera de una partida, los archivos se **mueven** de `SaveGames` a `%LOCALAPPDATA%\SatisfactoSync\worlds\<id>\`. Es preferible a renombrarlos: el juego no los ve y Steam Cloud no los sincroniza.

- Se mueven todos los guardados de esa sesión: manuales, autoguardados y copias de `SaveGames_backup`.
- Nunca se toca una sesión no registrada en la app.
- Se copia, se verifica el hash y solo entonces se borra el original.
- Si la subida falla, se oculta igual y queda pendiente en el almacén.
- Tras un corte los archivos quedan visibles; la app los recoge al volver a abrirse. Opcionalmente puede iniciarse con Windows.
- "Exportar copia" devuelve un mundo a `SaveGames` para usarlo sin la app. Desinstalar ofrece lo mismo para todos.

Es una barrera contra descuidos, no una protección: quien busque el archivo puede copiarlo. La regla B sigue protegiendo al grupo.

## 6. Casos límite

| Caso | Comportamiento |
|---|---|
| Dos personas pulsan Jugar a la vez | Solo una escritura es aceptada; la otra pasa a invitado |
| El PC se apaga o el juego se cuelga | El bloqueo caduca y se aplica la regla de relevo; quien releva parte de la última subida |
| El PC se suspende y otro toma el mundo | Al despertar se detecta la pérdida del bloqueo, se avisa y lo local va a rama de conflicto |
| Se corta internet durante la partida | Se puede seguir jugando; se reintenta. Si otro tomó el mundo, rama de conflicto |
| Sin internet al empezar | Se bloquea por defecto; jugar offline exige confirmarlo |
| La app se cierra y el juego sigue | Al reabrirla recupera el bloqueo desde el diario |
| Bloqueo atascado | Botón "Forzar", con confirmación y registro de quién lo hizo |
| Falla la subida al cerrar | Se mantiene el bloqueo mientras se reintenta y se avisa de no apagar |
| El host sale y otro quiere seguir | Debe esperar a que termine la subida; recibe un aviso cuando el mundo queda libre |
| Alguien jugó sin la app (tras un corte o con una copia exportada) | Se detecta local distinto de la última versión sincronizada; se pregunta antes de reemplazar |
| Se cargó otro mundo o no se guardó | Si no hay guardado nuevo de la sesión, se libera sin subir |
| Se cargó un autoguardado antiguo | Si el tiempo jugado es menor que el de la versión base, se pide confirmación |
| Dos mundos compartidos con el mismo nombre de sesión | Se rechaza al registrar el segundo |
| Un mundo privado se llama igual que uno compartido | Se detecta antes de copiar u ocultar; no se toca nada hasta que el jugador lo resuelva |
| Dos personas usan la misma invitación | Aparecen como un miembro con dos dispositivos; se avisa al administrador |
| Builds distintas o experimental/estable | Se compara la build de la cabecera y se avisa antes de abrir |
| Mods | Se avisa si la cabecera indica mods; la app no los sincroniza |
| Steam Cloud repone un guardado viejo | Se recomienda desactivarla para el juego; el hash detecta el cambio |
| Descarga o guardado corruptos | Se verifica el hash; se conserva el archivo anterior |
| Varias cuentas de Steam en el PC | Se elige la carpeta en la configuración inicial |
| Mismo jugador en dos PC | El bloqueo es por dispositivo |
| Token caducado o revocado | Error claro; el progreso queda pendiente en local |
| Crecimiento del almacenamiento | Se conservan las 10 últimas versiones, la final de las 10 últimas partidas y los conflictos sin resolver |

## 7. Grupo, personas y mundos

**Grupo:** un repo privado equivale a un grupo y contiene `group.json` (miembros) y `worlds/` (mundos). Una app puede pertenecer a varios grupos.

**Personas**
- El administrador añade a alguien con su nombre, crea su token en la web de GitHub y lo pega en la app, que genera el código de invitación.
- El código contiene repo, token e id de miembro. Es secreto y se envía por privado.
- Cada persona tiene un id fijo; el nombre visible puede cambiar. Cada PC tiene su propio id de dispositivo.
- El SteamID es opcional: se detecta en el PC, se confirma y solo se usa para avisos de Steam.
- Expulsar: revocar su token en GitHub y desactivarlo en la app. Renovar un token conserva el id.
- Límite: GitHub ve a todos como el dueño, así que la identidad y los roles los aplica la app. No resisten a un miembro malintencionado.

**Mundos**
- **Compartir uno existente:** la app lista los mundos locales leyendo sus cabeceras; se elige uno y se publica como v1.
- **Crear uno nuevo:** se crea y guarda en el juego, y después se comparte.
- **Catálogo común:** los mundos nuevos aparecen a todos. Cada quien puede ocultar de su lista los que no juega.
- Se identifican por un id propio; el nombre visible es independiente del nombre de sesión del juego.
- Cualquiera puede compartir, renombrar o jugar. Archivar, borrar y resolver conflictos corresponde al administrador o a quien compartió el mundo.
- Archivar impide jugar y es reversible. Borrar pide confirmación y exige que nadie esté jugando.
- Un PC solo puede hostear un mundo a la vez.

**Configuración local:** `%APPDATA%\SatisfactoSync\config.json` guarda grupos, dispositivo, carpeta de guardados y preferencias. Los tokens van al Administrador de credenciales. Se edita desde la ventana.

## 8. Steam (opcional, fase 3)

Con la clave de API y los SteamID, si un amigo figura jugando y no hay bloqueo, se avisa: "Ana está en Satisfactory, pero no registró este mundo". No bloquea, porque puede estar en otra partida y un perfil privado no da información.

## 9. Fases

Estado: **fases 1 y 2 construidas** en `satisfactosync/` y probadas con almacenamiento simulado y una imitación local de la API de GitHub. El lector y el ciclo de sincronización también se comprobaron con copias de un guardado real (build 588266). También se ha usado en un PC con GitHub y el juego reales; falta el cambio de host entre personas. Pruebas: `python run_tests.py`.

1. **Núcleo:** lector de cabecera, backend de GitHub, bloqueo, relevo, almacén local y diario. Pruebas con un backend simulado: carreras, caducidad y cortes en cada paso.
2. **Uso real:** ventana, detección del juego, avisos, invitaciones, gestión de mundos y `.exe`.
3. **Extras:** avisos de Steam, varios grupos, restaurar versiones, borrar mundos (hoy se archivan), ocultar mundos de la lista propia e inicio con Windows.

## 10. Por comprobar

Confirmado: el proceso es `FactoryGameSteam-Win64-Shipping.exe`; los autoguardados observados son `<sesión>_autosave_0..2`, cada 5 min; un mundo recién creado ocupa unos 140 KB.

- Que GitHub rechace siempre una escritura con `sha` antiguo, con peticiones simultáneas reales.
- Que un `.sav` con otro nombre aparezca en el menú dentro de su sesión.
- Qué ocurre con el personaje y el inventario al cambiar de host: probar con dos personas y un mundo de descarte.
- Que el juego deje de listar un mundo al mover sus archivos y lo recupere al devolverlos, con Steam Cloud activado y desactivado.
- Si el identificador de la cabecera es estable por mundo; permitiría distinguir dos con el mismo nombre.
- Tamaño de los guardados en mundos avanzados, para ajustar el intervalo de subida.
- Avisos de SmartScreen o antivirus con el `.exe` sin firmar.
