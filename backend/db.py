import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://pan:pan@127.0.0.1:55432/pan",
)


@contextmanager
def database():
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=5) as connection:
        yield connection


def create_tables():
    with database() as connection:
        connection.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
