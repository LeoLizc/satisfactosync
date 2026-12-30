class SyncError(Exception):
    """Base de los errores que la interfaz debe saber explicar."""


class NetworkError(SyncError):
    """Fallo transitorio: el resultado de la operación puede ser desconocido."""


class AuthError(SyncError):
    """Token inválido, caducado o sin permisos."""


class NotFound(SyncError):
    pass


class WriteConflict(SyncError):
    """El documento cambió desde que se leyó."""


class CorruptDownload(SyncError):
    pass


class InvalidSave(SyncError):
    pass


class DuplicateSession(SyncError):
    pass


class WorldArchived(SyncError):
    pass


class RecoveryNeeded(SyncError):
    """Hay una partida anterior sin cerrar: llamar antes a recover()."""


class WorldBusy(SyncError):
    def __init__(self, lock):
        super().__init__(f"El mundo lo está usando {lock.member}")
        self.lock = lock


class LockLost(SyncError):
    """Otra persona relevó al host: lo que se juegue desde ahora es conflicto."""


class LocalChanges(SyncError):
    """Hay guardados locales del mundo que la app no conoce."""

    def __init__(self, files):
        super().__init__("Hay guardados locales de este mundo hechos sin la app")
        self.files = files


class RegressionNeedsConfirmation(SyncError):
    """El guardado tiene menos tiempo jugado que la versión de partida."""

    def __init__(self, base_seconds, new_seconds):
        super().__init__("El guardado es anterior a la versión de partida")
        self.base_seconds = base_seconds
        self.new_seconds = new_seconds
