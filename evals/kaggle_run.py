"""Run the benchmarks on both GPUs of a free Kaggle session, and continue in the next one.

    python -m evals.kaggle_run push you/dexora-why --commit <hash>   # start, or continue
    python -m evals.kaggle_run pull you/dexora-why                   # fetch what is finished

Needs the `kaggle` command, signed in. Finished cases are kept in evals/out/<commit>/. `push` sends
them along, so a session that was stopped loses only the cases it was working on. The commit is
fixed when you start: a result of one version of Dexora is never added to that of another.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "out"
MODEL = "gpt-oss:20b"

# Runs on Kaggle. Each GPU gets a model server; the benchmarks give a free one the next case.
SESSION = """
import base64, io, os, subprocess, sys, tarfile, time
COMMIT, MODEL, MINUTES, DONE = "@COMMIT@", "@MODEL@", @MINUTES@, "@DONE@"
BEGAN, OUT, SRC = time.time(), "/kaggle/working", "/tmp/Dexora"
def sh(c, **k):
    print("$", c, flush=True)
    return subprocess.run(c, shell=True, check=True, **k)
if DONE:
    tarfile.open(fileobj=io.BytesIO(base64.b64decode(DONE)), mode="r:gz").extractall(OUT, filter="data")
sh(f"git clone -q https://github.com/parshvi1508/Dexora {SRC} && cd {SRC} && git checkout -q {COMMIT}")
sh(f"{sys.executable} -m pip install -q '{SRC}[server]'")
sh("apt-get update -qq && apt-get install -y -qq zstd >/dev/null")
sh("curl -fsSL https://ollama.com/install.sh | sh 2>&1 | tail -1")
GPUS = range(len(subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True).stdout.splitlines()))
def serve(slots):
    found = []
    for gpu in GPUS:
        env = {**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu), "OLLAMA_HOST": f"127.0.0.1:{11434 + gpu}",
               "OLLAMA_NUM_PARALLEL": str(slots), "OLLAMA_CONTEXT_LENGTH": "8192",
               "OLLAMA_KEEP_ALIVE": "-1", "OLLAMA_MODELS": "/tmp/models"}
        log = open(f"{OUT}/ollama{gpu}.log", "w")
        found.append(subprocess.Popen(["ollama", "serve"], env=env, stdout=log, stderr=log))
    time.sleep(8)
    sh(f"ollama pull {MODEL} 2>&1 | tail -1")
    ready = True
    for gpu in GPUS:
        host = f"OLLAMA_HOST=127.0.0.1:{11434 + gpu}"
        sh(f"{host} ollama run {MODEL} hi >/dev/null 2>&1")
        seen = sh(f"{host} ollama ps", capture_output=True, text=True).stdout
        print(seen, flush=True)
        ready = ready and "100% GPU" in seen
    return found, ready
SLOTS = 6
servers, ready = serve(SLOTS)
if not ready:  # part of the model is on the CPU, which is many times slower
    for s in servers:
        s.terminate(); s.wait()
    SLOTS = 3
    servers, ready = serve(SLOTS)
urls = ",".join(f"http://127.0.0.1:{11434 + gpu}/v1/chat/completions" for gpu in GPUS)
env = {**os.environ, "PYTHONPATH": SRC, "XAI_LLM_API_URL": urls, "XAI_LLM_API_KEY": "",
       "XAI_TIMEOUT_SECONDS": "900", "XAI_MAX_CONCURRENT": str(SLOTS)}
for name, extra in (("causes", ""), ("agents", "--cases 60"), ("hotpot", "--cases 200")):
    left = MINUTES - (time.time() - BEGAN) / 60
    print(f"--- {name}, {left:.0f} minutes left", flush=True)
    cmd = f"{sys.executable} -u -m evals.{name} --model {MODEL} --jobs 2 --minutes {left} {extra} --out {OUT}/{name}.json"
    subprocess.run(cmd, shell=True, cwd=SRC, env=env)
sh("nvidia-smi --query-gpu=index,memory.used,utilization.gpu --format=csv")
"""


def pack(folder: Path) -> str:
    """The finished cases as text that fits in the script."""
    found = sorted(folder.glob("*.items.json"))
    if not found:
        return ""
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        for path in found:
            archive.add(path, path.name)
    return base64.b64encode(packed.getvalue()).decode()


def session(commit: str, minutes: float, done: str) -> str:
    values = {"COMMIT": commit, "MODEL": MODEL, "MINUTES": str(minutes), "DONE": done}
    script = SESSION
    for name, value in values.items():
        script = script.replace(f"@{name}@", value)
    return script


def keep(new: Path, folder: Path) -> None:
    """Take over downloaded results. Never replaces a file with one that has fewer cases."""
    folder.mkdir(parents=True, exist_ok=True)
    for path in sorted(new.glob("*.items.json")):
        old = folder / path.name
        fresh = json.loads(path.read_text("utf-8"))
        done = json.loads(old.read_text("utf-8"))["done"] if old.exists() else {}
        if len(fresh["done"]) >= len(done):
            old.write_text(json.dumps(fresh, indent=1), "utf-8")
            report = new / path.name.replace(".items", "")
            if report.exists():
                (folder / report.name).write_bytes(report.read_bytes())
        print(f"{path.name}: {max(len(fresh['done']), len(done))} cases")


def kaggle(*args: str) -> None:
    subprocess.run(["kaggle", "kernels", *args], check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmarks on Kaggle")
    parser.add_argument("action", choices=("push", "pull"))
    parser.add_argument("kernel", help="owner/name of the Kaggle script")
    parser.add_argument("--commit", help="version of Dexora, by default the last pushed one")
    parser.add_argument("--minutes", type=float, default=100, help="start no case after this")
    args = parser.parse_args()
    named = args.commit or "origin/master"
    commit = subprocess.run(
        ["git", "rev-parse", named], capture_output=True, text=True, check=True, cwd=HERE
    ).stdout.strip()
    folder = OUT / commit[:12]
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        if args.action == "pull":
            kaggle("output", args.kernel, "-p", str(work))
            keep(work, folder)
            return
        (work / "run.py").write_text(session(commit, args.minutes, pack(folder)), "utf-8")
        about = {
            "id": args.kernel,
            "title": args.kernel.split("/")[1],
            "code_file": "run.py",
            "language": "python",
            "kernel_type": "script",
            "is_private": True,
            "enable_gpu": True,
            "enable_internet": True,
            "machine_shape": "NvidiaTeslaT4",
        }
        (work / "kernel-metadata.json").write_text(json.dumps(about), "utf-8")
        kaggle("push", "-p", str(work))


if __name__ == "__main__":
    main()
