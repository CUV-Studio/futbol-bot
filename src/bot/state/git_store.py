"""StateStore sobre la rama huérfana `bot-state` (checkout en ./state)."""

from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

from .models import State
from .store import FileStateStore, StatePushError

log = logging.getLogger(__name__)


class GitStateStore(FileStateStore):
    def __init__(self, root: Path, retries: list[float] | None = None, push: bool = True) -> None:
        super().__init__(root)
        self.retries = retries if retries is not None else [2, 5, 10]
        self.push_enabled = push
        self.is_repo = (self.root / ".git").exists()
        if not self.is_repo:
            log.warning("%s no es un repo git: el estado solo se guarda en disco", self.root)

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args], cwd=self.root, check=check, capture_output=True, text=True, timeout=60
        )

    def previous_version(self) -> str | None:
        if not self.is_repo:
            return None
        res = self._git("show", "HEAD~1:state.json", check=False)
        return res.stdout if res.returncode == 0 and res.stdout.strip() else None

    def commit(self, message: str) -> bool:
        """Hace commit si hay cambios. Devuelve True si se creó un commit."""
        if not self.is_repo:
            return False
        self._git("add", "-A")
        if self._git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return False
        self._git("commit", "-q", "-m", message)
        return True

    def push(self) -> None:
        if not self.is_repo or not self.push_enabled:
            return
        has_remote = self._git("remote", check=False).stdout.strip() != ""
        if not has_remote:
            return
        last_err = ""
        attempts = [0.0, *self.retries]
        for i, delay in enumerate(attempts):
            if delay:
                time.sleep(delay)
            # rebase sobre el remoto si existe la rama (primer push: no existe)
            exists = self._git("ls-remote", "--exit-code", "--heads", "origin", "bot-state", check=False)
            if exists.returncode == 0:
                pull = self._git("pull", "--rebase", "-q", "origin", "bot-state", check=False)
                if pull.returncode != 0:
                    last_err = pull.stderr
                    self._git("rebase", "--abort", check=False)
                    continue
            res = self._git("push", "-q", "origin", "HEAD:bot-state", check=False)
            if res.returncode == 0:
                return
            last_err = res.stderr
            log.warning("push del estado falló (intento %s): %s", i + 1, last_err.strip()[:300])
        raise StatePushError(f"No se pudo pushear el estado: {last_err.strip()[:300]}")

    def checkpoint(self, state: State, message: str) -> None:
        self.save(state)
        if self.commit(f"state: {message}"):
            self.push()
