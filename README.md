# SatisfactoSync

Mundos de Satisfactory que cualquiera del grupo puede continuar, sin depender de un host fijo. Windows y Linux, versión de Steam.

> **En pruebas.** Funciona con GitHub y el juego reales en un PC; falta comprobar el cambio de host entre varias personas. Empieza con un mundo de descarte y guarda una copia de los importantes.

## Crear el grupo (una sola persona)

1. En GitHub, crea un repositorio **privado** usado solo para esto. Marca «Add a README file».
2. En *Settings → Developer settings → Personal access tokens → Fine-grained tokens*, crea un token:
   - *Repository access*: **Only select repositories**, y elige ese repositorio.
   - *Permissions → Contents*: **Read and write**.
   - Elige la caducidad y apúntala: al vencer habrá que renovarlo.
3. Abre la app, elige «Voy a crear el grupo» y pega el repositorio y el token.

## Invitar

1. Crea **otro token** igual para cada persona, con su nombre.
2. En la app: *Personas → Invitar a alguien*. El código queda copiado; envíalo por privado.
3. Esa persona abre la app, elige «Tengo un código de invitación» y lo pega. No necesita cuenta de GitHub.

El código permite leer, modificar y borrar los mundos: dalo solo a gente de confianza. Para quitar a alguien, revoca su token en GitHub y pulsa *Quitar*.

## Jugar

- **Desactiva Steam Cloud** para Satisfactory: *Propiedades → General*.
- **Compartir un mundo**: guárdalo, cierra el juego y pulsa «Compartir un mundo». Dejará de verse en el juego.
- **Jugar**: la app descarga el mundo y abre Satisfactory. Carga el archivo que indica (`…_SYNC_vN`).
- **Deja la app abierta o minimizada** mientras juegas. Sube los autoguardados nuevos y, un minuto después de cerrar el juego, el mundo final.
- **No apagues el PC** hasta ver «Mundo subido».
- **Unirme**: si alguien ya hostea, abre el juego para que entres a su partida.

## Dónde está cada cosa

- **Windows**
  - `%LOCALAPPDATA%\SatisfactoSync\worlds`: mundos ocultos. `stash` guarda los de las últimas partidas; `aside`, lo apartado, que nunca se borra solo.
  - `%APPDATA%\SatisfactoSync\config.json`: configuración. El token está en el Administrador de credenciales de Windows.
- **Linux**
  - `~/.local/share/SatisfactoSync/worlds`: mundos ocultos (`stash` y `aside`, igual que en Windows).
  - `~/.config/SatisfactoSync/config.json`: configuración. El token va al llavero del sistema (GNOME Keyring, vía `secret-tool`) si está disponible; si no, a `~/.config/SatisfactoSync/secrets/*.token` con permisos `0600`.
  - Guardados del juego (Steam + Proton): `…/steamapps/compatdata/526870/pfx/drive_c/users/steamuser/AppData/Local/FactoryGame/Saved/SaveGames/<SteamID>`; la app la encuentra sola recorriendo `libraryfolders.vdf`.

## Linux

Satisfactory no tiene versión nativa: se juega con Steam + Proton y la app funciona igual que en Windows.

Requisitos: `python3`, el módulo **Tk** (paquete `tk` en Arch/CachyOS, `python3-tk` en Debian/Ubuntu) y Steam nativo. Opcional: `libsecret` (`secret-tool`) para el llavero y `libnotify` (`notify-send`) para los avisos.

```bash
# Arch / CachyOS
sudo pacman -S --needed tk libsecret libnotify
python3 -m satisfactosync     # desde la carpeta del repositorio
```

- El botón **Jugar** lanza `steam steam://rungameid/526870` (o `xdg-open` si `steam` no está en el PATH).
- La app detecta si el juego está abierto leyendo `/proc` (el proceso `FactoryGameSteam-Win64-Shipping.exe` de Proton).
- El build instalado se lee de `steamapps/common/Satisfactory/Engine/Binaries/Win64/FactoryGame*-Shipping.version`.
- Sigue haciendo falta **desactivar Steam Cloud** para Satisfactory en las propiedades del juego.
- El `.exe` de Windows (`build_exe.ps1`) no aplica en Linux: aquí se ejecuta directamente con Python.

## Desarrollo

- Pruebas (Windows y Linux): `python run_tests.py`
- Ventana con datos de ejemplo: `python -m tests.demo_ui` (las capturas con argumento solo funcionan en Windows)
- Ejecutable de Windows: `.\build_exe.ps1`, en PowerShell
- Diseño y pendientes: [PLAN.md](PLAN.md)
