"""Installed package assets and the process's writable fleet layout."""

import os
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parent.parent


class DataPaths:
    def __init__(self, root: Path) -> None:
        self.fleet = root / "fleet"
        self.agents = self.fleet / "agents"
        self.transcripts = self.fleet / "transcripts"
        self.lessons = self.fleet / "skill-lessons"
        self.secrets = self.fleet / ".secrets"
        self.exports = root / "exports"

    @classmethod
    def from_environment(cls) -> "DataPaths":
        configured = os.environ.get("ZEROBOT_DATA_DIR", "").strip()
        root = Path(configured).expanduser().resolve() if configured else PACKAGE_ROOT
        return cls(root)

    def ensure_dirs(self) -> None:
        for directory in (self.agents, self.transcripts, self.lessons, self.secrets, self.exports):
            directory.mkdir(parents=True, exist_ok=True)


data = DataPaths.from_environment()
