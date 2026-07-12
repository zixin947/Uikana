import asyncio
from pathlib import Path

from alembic.config import Config

from alembic import command


def get_alembic_config() -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    return config


async def run_migrations_or_fail() -> None:
    await asyncio.to_thread(command.upgrade, get_alembic_config(), "head")
