"""What a person reads when the server or the page refuses their input."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parents[2] / "frontend" / "js"

SCRIPT = """
const store = { getItem: () => null, setItem() {}, removeItem() {} };
Object.assign(globalThis, {
  window: { location: { origin: 'http://x' } }, localStorage: store, sessionStorage: store,
});
const api = await import('./api.js');
const { readTools } = await import('./playground.js');
const message = async (run) => { try { await run(); return ''; } catch (e) { return e.message; } };
const answer = (body) => message(() => {
  globalThis.fetch = async () => ({ ok: false, status: 422, json: async () => body });
  return api.runPrompt({});
});
console.log(JSON.stringify({
  field: await answer({ detail: [{ loc: ['body', 'tools', 0, 'name'], msg: 'is wrong' }] }),
  text: await answer({ detail: 'not allowed' }),
  coded: await answer({ error: { message: 'too long' } }),
  empty: await answer(null),
  space: await message(() => readTools('[{"name": "bad name"}]')),
  number: await message(() => readTools('[1]')),
  many: await message(() => readTools(JSON.stringify(Array(21).fill({ name: 'a' })))),
  good: readTools('refund(amount): Pay').map((t) => t.name),
}));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_every_refusal_says_what_is_wrong(tmp_path: Path) -> None:
    shutil.copytree(JS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    (tmp_path / "check.js").write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run(
        ["node", "check.js"], cwd=tmp_path, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
    said = json.loads(done.stdout)
    assert said["field"] == "tools 1 name: is wrong"
    assert (said["text"], said["coded"]) == ("not allowed", "too long")
    assert "HTTP 422" in said["empty"]
    assert "Tool 1 has no usable name" in said["space"]
    assert "Tool 1 has no usable name" in said["number"]
    assert "20 at most" in said["many"]
    assert said["good"] == ["refund"]
