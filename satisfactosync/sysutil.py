"""Lo específico del sistema operativo, con la misma API en Windows y Linux."""
from __future__ import annotations

import sys

if sys.platform == "win32":
    from .winutil import (GAME_PREFIX, STEAM_URL, Notifier, claim_single_instance,
                          delete_token, game_running, installed_build, launch_game,
                          load_token, process_names, save_token)
else:
    from .linuxutil import (GAME_PREFIX, STEAM_URL, Notifier, claim_single_instance,
                            delete_token, game_running, installed_build, launch_game,
                            load_token, process_names, save_token)

__all__ = ["GAME_PREFIX", "STEAM_URL", "Notifier", "claim_single_instance", "delete_token",
           "game_running", "installed_build", "launch_game", "load_token", "process_names",
           "save_token"]
