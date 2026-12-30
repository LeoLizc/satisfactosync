# SatisfactoSync

Mundos de Satisfactory que cualquiera del grupo puede continuar, sin depender de un host fijo. Windows, versión de Steam.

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

- `%LOCALAPPDATA%\SatisfactoSync\worlds`: mundos ocultos. `stash` guarda los de las últimas partidas; `aside`, lo apartado, que nunca se borra solo.
- `%APPDATA%\SatisfactoSync\config.json`: configuración. El token está en el Administrador de credenciales de Windows.

## Desarrollo

- Pruebas: `python run_tests.py`
- Ventana con datos de ejemplo: `python -m tests.demo_ui`
- Ejecutable: `.\build_exe.ps1`, en PowerShell
- Diseño y pendientes: [PLAN.md](PLAN.md)
