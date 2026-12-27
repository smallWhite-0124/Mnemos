from __future__ import annotations

from dataclasses import dataclass

from .canon import CharacterCanon, load_canon
from .config import Config
from .db import Database
from .runtime import MnemosAgent


@dataclass(slots=True)
class RuntimeBundle:
    config: Config
    canon: CharacterCanon
    db: Database
    agent: MnemosAgent

    def close(self) -> None:
        self.db.close()


def create_runtime(config: Config) -> RuntimeBundle:
    canon = load_canon(config.character_file)
    db = Database(config.database_path)
    db.initialize()
    agent = MnemosAgent(config, canon, db)
    return RuntimeBundle(config=config, canon=canon, db=db, agent=agent)