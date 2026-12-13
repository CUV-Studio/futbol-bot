"""Alojamiento gratuito de los JPEG en el propio repo público (rama `bot-media`).

Sube con la API de contenidos de GitHub y sirve desde raw.githubusercontent.com, que responde
`Content-Type: image/jpeg` [VERIFICADO con curl, dic. 2026]. Requiere que el repo sea PÚBLICO para
que Meta pueda descargar la imagen. La limpieza diaria reescribe la rama (huérfana) solo con los
archivos de los últimos días, para que el historial no crezca sin límite.
"""

from __future__ import annotations

import base64
import logging
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

from .base import MediaError

log = logging.getLogger(__name__)
API = "https://api.github.com"


class GitHubMediaHost:
    def __init__(self, repo: str, token: str, branch: str = "bot-media", client: httpx.Client | None = None) -> None:
        if not repo or not token:
            raise MediaError("GitHubMediaHost necesita GITHUB_REPOSITORY y GITHUB_TOKEN")
        self.repo, self.token, self.branch = repo, token, branch
        self.client = client or httpx.Client(timeout=60)
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28"}
        self._branch_ok = False

    def _ensure_branch(self) -> None:
        if self._branch_ok:
            return
        r = self.client.get(f"{API}/repos/{self.repo}/branches/{self.branch}", headers=self.headers)
        if r.status_code == 404:
            # rama huérfana con un README: blob -> tree -> commit sin padres -> ref
            blob = self.client.post(f"{API}/repos/{self.repo}/git/blobs", headers=self.headers,
                                    json={"content": "Imágenes publicadas por el bot (se limpian a diario).\n",
                                          "encoding": "utf-8"}).json()
            tree = self.client.post(f"{API}/repos/{self.repo}/git/trees", headers=self.headers,
                                    json={"tree": [{"path": "README.md", "mode": "100644", "type": "blob",
                                                    "sha": blob["sha"]}]}).json()
            commit = self.client.post(f"{API}/repos/{self.repo}/git/commits", headers=self.headers,
                                      json={"message": "init bot-media", "tree": tree["sha"], "parents": []}).json()
            rr = self.client.post(f"{API}/repos/{self.repo}/git/refs", headers=self.headers,
                                  json={"ref": f"refs/heads/{self.branch}", "sha": commit["sha"]})
            if rr.status_code not in (200, 201, 422):
                raise MediaError(f"no se pudo crear la rama {self.branch}: HTTP {rr.status_code}")
        elif r.status_code != 200:
            raise MediaError(f"GitHub HTTP {r.status_code} al consultar la rama {self.branch}")
        self._branch_ok = True

    def upload(self, path: Path, public_id: str) -> str:
        self._ensure_branch()
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        # ruta única por subida: evita la cache de 5 min de raw.githubusercontent.com al re-subir
        rel = f"{day}/{public_id.split('/', 1)[-1]}-{int(time.time())}.jpg"
        content = base64.b64encode(path.read_bytes()).decode()
        url = f"{API}/repos/{self.repo}/contents/{rel}"
        for attempt in range(3):
            r = self.client.put(url, headers=self.headers,
                                json={"message": f"media {rel}", "content": content, "branch": self.branch})
            if r.status_code in (200, 201):
                return f"https://raw.githubusercontent.com/{self.repo}/{self.branch}/{rel}"
            if r.status_code == 409 and attempt < 2:   # carrera con otro commit: reintenta
                time.sleep(2)
                continue
            raise MediaError(f"GitHub contents HTTP {r.status_code}: {r.text[:200]}")
        raise MediaError("no se pudo subir la imagen a GitHub")

    def verify(self, url: str) -> None:
        for _ in range(3):
            r = self.client.head(url, follow_redirects=True)
            if r.status_code == 200 and "image/jpeg" in r.headers.get("content-type", ""):
                return
            time.sleep(3)
        raise MediaError(f"la imagen no está disponible en {url}")

    def cleanup(self, older_than: datetime) -> int:
        """Reescribe la rama como huérfana con solo las carpetas de fecha >= older_than."""
        keep_from = older_than.strftime("%Y-%m-%d")
        remote = f"https://x-access-token:{self.token}@github.com/{self.repo}.git"
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(["git", *args], cwd=tmp, capture_output=True, text=True, timeout=120)
            if git("clone", "--depth", "1", "--branch", self.branch, remote, ".").returncode != 0:
                return 0
            removed = 0
            for d in Path(tmp).iterdir():
                if d.is_dir() and d.name[:4].isdigit() and d.name < keep_from:
                    subprocess.run(["rm", "-rf", str(d)], check=False)
                    removed += 1
            git("config", "user.name", "football-bot")
            git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
            git("checkout", "--orphan", "tmp-media")
            git("add", "-A")
            git("commit", "-q", "-m", f"media: limpieza {datetime.now(UTC):%Y-%m-%d}")
            res = git("push", "-f", "origin", f"tmp-media:{self.branch}")
            if res.returncode != 0:
                raise MediaError("no se pudo reescribir la rama de medios")
        log.info("bot-media: %s carpetas de días viejos eliminadas", removed)
        return removed

