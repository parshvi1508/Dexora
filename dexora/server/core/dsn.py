"""Clean-up of database URLs copied from a hosting dashboard. Migrations use it too."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def asyncpg_dsn(url: str) -> str:
    """Drop `channel_binding`, which Neon adds to its connection strings.

    It is a libpq option. asyncpg passes options it does not know to the server as settings,
    and Postgres then refuses the connection.
    """
    parts = urlsplit(url.strip())
    kept = [p for p in parts.query.split("&") if p and p.split("=", 1)[0] != "channel_binding"]
    return urlunsplit(parts._replace(query="&".join(kept)))
