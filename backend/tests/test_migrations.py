import os
import tempfile

from alembic import command
from alembic.config import Config


def _config(url: str) -> Config:
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_migrations_upgrade_downgrade_and_match_models():
    url = f"sqlite:///{tempfile.mkdtemp()}/migrate.db"
    cfg = _config(url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0001")
    command.upgrade(cfg, "head")
    command.check(cfg)  # fails if models and migrations disagree
