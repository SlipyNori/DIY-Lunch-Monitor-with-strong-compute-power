"""In-memory session: the shots shown in the UI and their summary stats."""
import threading

from diylm.openflight.launch_monitor import Shot, summarize_shots
from diylm.shots import shot_to_dict


class SessionState:
    """Thread-safe list of shots with OpenFlight's numbering and stats.

    Shot numbers keep counting across ``clear()``, as in OpenFlight, where
    clearing rows does not restart the session's shot sequence.
    """

    def __init__(self, mode: str = "mock"):
        self._mode = mode
        self._lock = threading.Lock()
        self._shots: list[Shot] = []
        self._seq = 0

    def add_shot(self, shot: Shot) -> dict:
        with self._lock:
            self._seq += 1
            shot.shot_number = self._seq
            # The UI scopes shots to the active profile; the server has one, "default".
            shot.profile_id = "default"
            self._shots.append(shot)
        return shot_to_dict(shot)

    def shots(self) -> list[dict]:
        with self._lock:
            shots = list(self._shots)
        return [shot_to_dict(s) for s in shots]

    def stats(self) -> dict:
        with self._lock:
            shots = list(self._shots)
        return summarize_shots(shots, self._mode)

    def clear(self) -> None:
        with self._lock:
            self._shots.clear()
