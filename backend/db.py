import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://pan:pan@127.0.0.1:55432/pan",
)


engine = create_engine(
    "postgresql+psycopg://",
    connect_args=conninfo_to_dict(DATABASE_URL, connect_timeout=5),
    pool_pre_ping=True,
)
sessions = sessionmaker(engine, expire_on_commit=False)


def migrate_database():
    config = Config(str(Path(__file__).with_name("alembic.ini")))
    command.upgrade(config, "head")
