from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from flight_agent.settings import settings


def make_pool() -> AsyncConnectionPool:
    return AsyncConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0,
                "options": "-c timezone=Asia/Kolkata"},
    )
