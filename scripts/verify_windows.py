"""Exercise only the extracted Windows binaries, offline and outside the source checkout."""

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
import zipfile
from http.client import HTTPConnection
from pathlib import Path

CALCULATE = '/tool calculate {"left":24,"op":"*","right":17}'


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_web(exe, cwd, env, *, demo=False):
    # Let Windows assign a free port; don't guess a port or connect to an existing service.
    command = [exe, "--no-browser", "--no-update-check", "--port", "0"]
    if demo:
        command.append("--demo")
    log = cwd / "uvicorn.log"
    with (
        log.open("wb") as stream,
        subprocess.Popen(command, cwd=cwd, env=env, stdout=stream, stderr=stream) as server,
    ):
        try:
            deadline = time.monotonic() + 30
            while server.poll() is None and time.monotonic() < deadline:
                match = re.search(rb"running on http://127\.0\.0\.1:(\d+)", log.read_bytes())
                if match:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError(f"Web startup failed: {log.read_bytes()!r}")

            def request(path, body=None, status=200):
                client = HTTPConnection("127.0.0.1", int(match[1]), timeout=10)
                try:
                    headers = {"X-LoopKite": "1", "Content-Type": "application/json"}
                    client.request("POST" if body else "GET", path, body, headers)
                    response = client.getresponse()
                    data = response.read().decode("utf-8")
                    check(response.status == status and data, f"{path}: HTTP {response.status}")
                    return data
                finally:
                    client.close()

            check("LoopKite" in request("/"), "missing web console")
            request("/static/console.js")
            request("/static/console.css")
            request("/static/tools.js")
            request("/static/tools.css")
            request("/static/updates.js")
            check(json.loads(request("/api/update"))["can_install"], "updater unavailable")
            info = json.loads(request("/api/info"))
            check(info["configured"] == demo and info["demo"] == demo, "unexpected model state")
            check(set(info["tools"]) == {"calculate", "delegate", "delegate_many"}, "default tools")
            settings = json.loads(request("/api/tools"))["profile"]
            settings.update(
                workers=False,
                plugin="medical",
                documents=[str(exe.parent / "examples" / "public-notes.md")],
                rag=True,
            )
            updated = json.loads(request("/api/tools", json.dumps({"profile": settings})))
            check(
                "search_literature" in updated["tools"]
                and "read_citation" in updated["tools"]
                and "delegate" not in updated["tools"],
                "live tool settings",
            )
            if not demo:
                error = request("/api/run", json.dumps({"text": "draft"}), 409)
                check(json.loads(error)["detail"] == "model_not_configured", "missing reminder")
                request("/api/model", json.dumps({"demo": True}))
            data = request("/api/run", json.dumps({"text": CALCULATE}))
            frames = [json.loads(s[6:]) for s in data.splitlines() if s.startswith("data: ")]
            check(frames[-2].get("text") == "[offline] 408", "wrong SSE answer")
            check(frames[-1]["metrics"]["tool_calls"] == 1, "missing tool trace")
        finally:
            server.terminate()
            server.wait(timeout=10)


def verify(bundle, version, cwd):
    env = {
        k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "USERPROFILE") if k in os.environ
    }
    env["PATH"] = str(Path(env["SystemRoot"]) / "System32")
    env["USERPROFILE"] = str(cwd)  # Never load the operator's saved model.
    check((bundle / "portable.flag").is_file(), "portable marker missing")
    check((bundle / "runtime.lock").read_bytes() == b"LoopKite", "runtime marker missing")
    check((bundle / "version.txt").read_text("ascii") == version, "payload version mismatch")
    check(not (bundle / "Data").exists(), "portable archive contains user data")
    cli, web = bundle / "loopkite.exe", bundle / "loopkite-web.exe"

    def run(*args):
        return subprocess.check_output(args, cwd=cwd, env=env, timeout=30, encoding="utf-8").strip()

    check(json.loads(run(cli, "update", "status"))["current"] == version, "update version")
    for exe in (cli, web):
        check(run(exe, "--version").split()[-1] == version, f"wrong version: {exe}")
    check(run(cli, "--demo", CALCULATE) == "[offline] 408", "CLI calculation failed")
    medical = [cli, "--demo", "--plugin", "medical"]
    skill = run(*medical, '/tool load_skill {"name":"literature_review"}')
    check("PMID" in skill, "missing plugin resource")
    hit = run(
        *medical,
        "--index",
        "index.sqlite3",
        "--document",
        bundle / "examples" / "public-notes.md",
        '/tool search_literature {"query":"独立筛选"}',
    )
    check("KT-17" in hit and "public-notes.md#p1:0" in hit, "document retrieval failed")
    repl = subprocess.run(
        [cli, "--no-update-check"],
        input="/tools\nhello\n/tools\n/quit\n",
        capture_output=True,
        encoding="utf-8",
        cwd=cwd,
        env=env,
        timeout=30,
        check=True,
    )
    check(repl.stdout.count("calculate") == 2, "CLI failed to stay interactive")
    check(repl.stderr.count("LOOPKITE_MODEL") == 1, "unexpected CLI reminder")
    verify_web(web, cwd, env)
    verify_web(web, cwd, env, demo=True)
    run(cli, "--save-tools", "--no-workers")
    check((bundle / "Data" / "tools.json").is_file(), "portable storage was not selected")
    check(not (cwd / ".loopkite").exists(), "portable mode wrote into the user profile")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="LoopKite test ") as directory:
        root = Path(directory)
        with zipfile.ZipFile(args.archive) as archive:
            archive.extractall(root)
        verify(root / "LoopKite", args.version, root)
    print("ZIP passed: CLI, plugin, SQLite retrieval, web assets and streamed tool call.")
