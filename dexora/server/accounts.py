"""Workspaces that people make themselves: users, guests, their limits and model keys."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from dexora.server.core.auth import is_signup
from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.engines.llm_client import ChatError, GroqClient

log = logging.getLogger(__name__)

GUEST_HOURS = 24
EVERYONE = "*"  # the row of daily_usage that counts all workspaces together
DEMO_CALLS = "demo_calls"
REPLAY_CALLS = "replay_calls"
INGEST_BYTES = "ingest_bytes"
GUESTS = "guests"
ENOUGH_CALLS = 40  # left on a free model, to give it to a workspace
MAX_GIVEN = 1000
MODEL_EMPTY_SECONDS = 3600.0  # reported when a free model has used its calls of today
FREE_CHARS = 3000  # of a prompt that a visitor wrote, when the server pays for it
# Groq's free plan counts requests for each model, so visitors are spread over these.
FREE_GROQ_MODELS = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b")
GUESTS_PER_DAY = 2000  # each holds one small run, for a day

# A fixed list: with a free address, a stranger could make this server call internal hosts.
PROVIDERS = {
    "groq": ("Groq", "https://api.groq.com/openai/v1"),
    "openai": ("OpenAI", "https://api.openai.com/v1"),
    "anthropic": ("Anthropic", "https://api.anthropic.com/v1"),
    "google": ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1"),
    "mistral": ("Mistral", "https://api.mistral.ai/v1"),
    "deepseek": ("DeepSeek", "https://api.deepseek.com/v1"),
    "together": ("Together AI", "https://api.together.xyz/v1"),
}


def chat_url(provider: str) -> str:
    return f"{PROVIDERS[provider][1]}/chat/completions"


# --- people -------------------------------------------------------------------


async def sign_in(db: DatabasePool, github_id: int, login: str) -> tuple[str, UUID]:
    """The own workspace of a GitHub user, and their id. The first sign-in makes both."""
    async with db.pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            """INSERT INTO users (github_id, login, tenant_id) VALUES ($1, $2, $3)
               ON CONFLICT (github_id) DO UPDATE SET login=EXCLUDED.login, last_login_at=now()
               RETURNING tenant_id, id""",
            github_id,
            login[:100],
            f"gh-{github_id}",
        )
        await conn.execute(
            """INSERT INTO workspace_members (tenant_id, user_id, role) VALUES ($1, $2, 'owner')
               ON CONFLICT DO NOTHING""",
            *row,
        )
    return row["tenant_id"], row["id"]


def new_guest() -> str:
    return f"guest-{secrets.token_hex(12)}"


async def delete_workspace(db: DatabasePool, blob: BlobStore, tenant_id: str) -> None:
    """Remove a workspace and everything in it. Only for workspaces people made themselves."""
    if not is_signup(tenant_id):
        raise ValueError("this tenant belongs to the server operator")
    # Close the door first, so that no app can add a run while the rows go.
    await db.execute(
        "UPDATE api_keys SET revoked_at=now() WHERE tenant_id=$1 AND revoked_at IS NULL", tenant_id
    )
    rows = await db.fetch(
        "SELECT payload_url FROM spans WHERE tenant_id=$1 AND payload_url IS NOT NULL", tenant_id
    )
    for row in rows:
        await blob.delete_payload(row["payload_url"])
    async with db.pool.acquire() as conn, conn.transaction():
        for table in (
            "traces",  # with their spans, explanations and checks
            "drift_alerts",
            "drift_baselines",
            "decision_tests",
            "model_keys",
            "workspace_invites",
            "workspace_settings",
            "workspace_members",
            "users",
            "api_keys",
        ):
            await conn.execute(f"DELETE FROM {table} WHERE tenant_id=$1", tenant_id)
    log.info("workspace deleted: %s", tenant_id)


async def delete_old_guests(db: DatabasePool, blob: BlobStore) -> int:
    """Delete the workspaces of guests whose day is over, and usage counts nobody needs."""
    rows = await db.fetch(
        """SELECT tenant_id FROM api_keys WHERE tenant_id LIKE 'guest-%'
           GROUP BY tenant_id HAVING max(expires_at) < now() LIMIT 200"""
    )
    guests = [r["tenant_id"] for r in rows if is_signup(r["tenant_id"])]
    for tenant_id in guests:
        await delete_workspace(db, blob, tenant_id)
    await db.execute("DELETE FROM daily_usage WHERE day < current_date - 7")
    return len(guests)


# --- limits -------------------------------------------------------------------


async def spend(db: DatabasePool, tenant_id: str, kind: str, amount: int, limit: int) -> bool:
    """Count something against today's limit. False, and nothing counted, when it does not fit."""
    if amount > limit:
        return False
    return bool(
        await db.fetchval(
            """INSERT INTO daily_usage (tenant_id, kind, amount) VALUES ($1, $2, $3)
               ON CONFLICT (day, tenant_id, kind) DO UPDATE
                 SET amount = daily_usage.amount + EXCLUDED.amount
                 WHERE daily_usage.amount + EXCLUDED.amount <= $4
               RETURNING 1""",
            tenant_id,
            kind,
            amount,
            limit,
        )
    )


# The provider can refuse before our own count is used up, because the key is also used elsewhere.
_demo_refused_until: dict[str, float] = {}
_given_model: dict[str, str] = {}  # the demo model of each workspace, the latest used last


def demo_models() -> list[str]:
    """The models that the demo may use, the server's own first."""
    on_groq = urlsplit(settings.xai_llm_api_url).hostname == "api.groq.com"
    return list(dict.fromkeys([settings.xai_llm_model, *(FREE_GROQ_MODELS if on_groq else ())]))


def _of_model(model: str) -> str:
    return f"{DEMO_CALLS}:{model}"


async def calls_left(db: DatabasePool, tenant_id: str) -> int | None:
    """Repeated calls that a workspace may still make today. None without a limit."""
    if not settings.workspace_calls_per_day:
        return None
    used = await db.fetchval(
        "SELECT amount FROM daily_usage WHERE day=current_date AND kind=$1 AND tenant_id=$2",
        REPLAY_CALLS,
        tenant_id,
    )
    return max(0, settings.workspace_calls_per_day - (used or 0))


async def demo_budget(db: DatabasePool, tenant_id: str) -> dict[str, int]:
    """For each model of the demo, the calls that a workspace may still make today."""
    rows = await db.fetch(
        """SELECT kind, amount FROM daily_usage WHERE day=current_date
           AND (tenant_id=$1 AND kind=$2 OR tenant_id=$3 AND kind=ANY($4::text[]))""",
        tenant_id,
        DEMO_CALLS,
        EVERYONE,
        [_of_model(m) for m in demo_models()],
    )
    used = {r["kind"]: r["amount"] for r in rows}
    own = settings.demo_calls_per_workspace - used.get(DEMO_CALLS, 0)
    now = time.monotonic()
    return {
        m: 0
        if now < _demo_refused_until.get(m, 0)
        else max(0, min(own, settings.demo_calls_per_day - used.get(_of_model(m), 0)))
        for m in demo_models()
    }


async def demo_calls_left(db: DatabasePool, tenant_id: str, model: str | None = None) -> int:
    """Calls left on this model, or on the one that has most."""
    budget = await demo_budget(db, tenant_id)
    return budget.get(model, 0) if model else max(budget.values())


async def demo_model(db: DatabasePool, tenant_id: str) -> str:
    """The model a workspace stays on while it has calls, so that its runs can be compared.

    A provider limits the calls a minute of each model. New workspaces therefore take turns:
    two visitors on one model would wait for each other while another model is idle."""
    budget = await demo_budget(db, tenant_id)
    enough = min(ENOUGH_CALLS, max(budget.values()))
    models = [m for m, left in budget.items() if left >= enough]
    given = _given_model.pop(tenant_id, None)
    if given not in models:
        turns = list(_given_model.values())[::-1]  # the latest first
        given = max(models, key=lambda m: turns.index(m) if m in turns else len(turns))
    _given_model[tenant_id] = given  # now the latest
    if len(_given_model) > MAX_GIVEN:
        del _given_model[next(iter(_given_model))]
    return given


async def ingest_fits(db: DatabasePool, tenant_id: str, size: int) -> bool:
    limit = settings.workspace_mb_per_day * 1_000_000
    return not is_signup(tenant_id) or await spend(db, tenant_id, INGEST_BYTES, size, limit)


INGEST_FULL = "This workspace has recorded its limit for today. Try again tomorrow (UTC)."
CALLS_USED_UP = (
    "This workspace has used its limit of repeated model calls for today. "
    "Try again tomorrow (UTC), or raise WORKSPACE_CALLS_PER_DAY on your own server."
)
DEMO_USED_UP = (
    "Today's free model calls are used up. Use your own model key on the page Try a prompt, "
    "or come back tomorrow (UTC)."
)


# --- model keys ---------------------------------------------------------------


def _cipher() -> Any:
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


async def save_model_key(db: DatabasePool, tenant_id: str, provider: str, key: str) -> None:
    await db.execute(
        """INSERT INTO model_keys (tenant_id, provider, key_encrypted, key_hint)
           VALUES ($1, $2, $3, $4)
           ON CONFLICT (tenant_id) DO UPDATE SET provider=EXCLUDED.provider,
             key_encrypted=EXCLUDED.key_encrypted, key_hint=EXCLUDED.key_hint, updated_at=now()""",
        tenant_id,
        provider,
        _cipher().encrypt(key.encode()).decode(),
        key[-4:],
    )


async def read_model_key(db: DatabasePool, tenant_id: str) -> tuple[str, str] | None:
    """(provider, key) of a workspace, or None. A key that cannot be read counts as none."""
    row = await db.fetchrow(
        "SELECT provider, key_encrypted FROM model_keys WHERE tenant_id=$1", tenant_id
    )
    if not row or not settings.secret_key or row["provider"] not in PROVIDERS:
        return None
    from cryptography.fernet import InvalidToken

    try:
        return row["provider"], _cipher().decrypt(row["key_encrypted"].encode()).decode()
    except InvalidToken:
        log.error("model key of %s cannot be decrypted; was SECRET_KEY changed?", tenant_id)
        return None


async def judge_key(db: DatabasePool, tenant_id: str) -> str | None:
    """The key that checks of a tenant run with. "" is the server's own, None means no checks."""
    if not is_signup(tenant_id):
        return ""
    found = await read_model_key(db, tenant_id)
    if found and urlsplit(chat_url(found[0]))[:2] == urlsplit(settings.judge_api_url)[:2]:
        return found[1]
    return None


# --- who pays for a repeated call ---------------------------------------------


@dataclass(frozen=True, slots=True)
class Payer:
    """Where the calls of one tenant go. `reason` says what is missing when there is no client."""

    kind: str  # server, own, demo, nobody
    url: str = ""
    key: str = ""
    reason: str = ""


async def payer(db: DatabasePool, tenant_id: str, is_demo: bool) -> Payer:
    if is_demo:
        return Payer("demo", settings.xai_llm_api_url)
    if found := await read_model_key(db, tenant_id):
        return Payer("own", chat_url(found[0]), found[1])
    if is_signup(tenant_id):
        return Payer("nobody", reason="Add a model key on the Connect page. Why? repeats the call "
                     "on the model your agent used, and your provider bills you.")  # fmt: skip
    return Payer("server", settings.xai_llm_api_url)


class CappedClient:
    """A client that counts every call in the database first, and stops at the limits."""

    def __init__(
        self, inner: Any, db: DatabasePool, kind: str, limits: list[tuple[str, int]], message: str
    ) -> None:
        self._inner, self._db, self._kind = inner, db, kind
        self._limits, self._message = limits, message

    @property
    def configured(self) -> bool:
        return self._inner.configured

    async def chat(
        self, model: str, messages: list[dict], tools: list[dict], params: dict
    ) -> dict:
        for tenant_id, limit in self._limits:
            if not await spend(self._db, tenant_id, self._kind, 1, limit):
                raise ChatError(self._message, fatal=True)
        return await self._inner.chat(model, messages, tools, params)


def capped(inner: Any, db: DatabasePool, tenant_id: str) -> Any:
    """The client of a workspace, for as long as its calls of today last."""
    limit = settings.workspace_calls_per_day
    if not limit:
        return inner
    return CappedClient(inner, db, REPLAY_CALLS, [(tenant_id, limit)], CALLS_USED_UP)


class DemoClient(CappedClient):
    """The server's own client, for as long as today's demo calls last."""

    def __init__(self, inner: Any, db: DatabasePool, tenant_id: str) -> None:
        limits = [(tenant_id, settings.demo_calls_per_workspace)]
        super().__init__(inner, db, DEMO_CALLS, limits, DEMO_USED_UP)

    async def chat(
        self, model: str, messages: list[dict], tools: list[dict], params: dict
    ) -> dict:
        if model not in demo_models():
            raise ChatError(f"The demo does not run on {model}.", fatal=True)
        if not await spend(self._db, EVERYONE, _of_model(model), 1, settings.demo_calls_per_day):
            # Another free model may have calls left, and `wait` makes run_paid() look for one.
            raise ChatError(self._message, fatal=True, wait=MODEL_EMPTY_SECONDS)
        try:
            return await super().chat(model, messages, tools, params)
        except ChatError as exc:
            if exc.wait:
                _demo_refused_until[model] = time.monotonic() + exc.wait
            raise


def own_client(found: Payer) -> GroqClient:
    return GroqClient(found.url, found.key)
