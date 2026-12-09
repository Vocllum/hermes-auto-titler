"""Exercise Hermes 1.0 hooks, persistence and credential routing without network calls.

Run with the Hermes 1.0 interpreter and checkout on PYTHONPATH. Both profiles are
temporary. The OpenAI HTTP boundary returns deterministic replies for dummy keys.
"""

import json
import multiprocessing
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "hermes-auto-titler"
ENDPOINT = "http://127.0.0.1:32123/v1"
sys.path.insert(0, str(ROOT))


def wait_for(predicate, description, timeout=40):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(description)
        time.sleep(0.02)


def scanners():
    return {thread for thread in threading.enumerate() if thread.name == "autotitler-retry"}


def check_profiles(root, *, restart=False):
    import httpx
    from agent.aux_accounting import reset_accounting_context, set_accounting_context
    from agent.runtime_scope import bind_state, bind_turn, scope_for_profile
    from agent.secret_scope import UnscopedSecretError, get_secret, set_multiplex_active
    from hermes_cli.plugins import get_plugin_manager
    from hermes_cli.plugins_manifest import parse_manifest_file
    from hermes_scope import Fence, TurnScope, current_scope
    from persistence.conversation.messages import NewMessage
    from persistence.conversation.sessions import NewSession, TitleSource
    from persistence_assembly import open_persistence, profile_scope

    manifest = parse_manifest_file(ROOT / "plugin.yaml", ROOT, source="user", prefix="")
    assert manifest is not None
    homes = {name: root / name for name in ("alpha", "beta")}
    managers = {}
    requests = []
    fail_operator_request = True
    current = {"alpha": "first", "beta": "first"}

    def scope(name):
        return bind_state(
            scope_for_profile(homes[name]),
            secrets={"OPENAI_BASE_URL": ENDPOINT, "OPENAI_API_KEY": f"fake-{name}-{current[name]}"},
            terminal=False,
        )

    def load(name):
        with scope(name):
            manager = get_plugin_manager()
            # Load only this plugin through the real manager, with no other plugins or jobs.
            manager._discovered = True
        manager._load_plugin(manifest)
        loaded = manager._plugins[PLUGIN]
        assert loaded.enabled, loaded.error
        managers[name] = manager

    def open_store(name):
        with scope(name):
            return open_persistence(profile_scope(), eager=True)

    def seed(name, session_id, subject, title=None):
        with open_store(name) as store:
            store.sessions.create(NewSession(session_id=session_id, source="cli"))
            store.messages.append(session_id, NewMessage(role="user", content=f"Plan {name}-{subject} in detail"))
            store.messages.append(session_id, NewMessage(role="assistant", content="Here is the plan."))
            if title:
                assert store.sessions.set_title(session_id, title)

    def title(name, session_id):
        with open_store(name) as store:
            return store.sessions.get_title(session_id), store.sessions.get_title_source(session_id)

    def fire(name, hook, session_id="foreground", **payload):
        with scope(name), open_store(name) as store:
            token = set_accounting_context(store, session_id, persistence=store)
            try:
                turn = f"{session_id}-turn"
                with bind_turn(session_id, turn, Fence(1, 1)):
                    managers[name].invoke_hook(hook, session_id=session_id, turn_id=turn, platform="cli", **payload)
            finally:
                reset_accounting_context(token)

    def fake_send(client, request, **kwargs):
        assert str(request.url) == f"{ENDPOINT}/chat/completions", str(request.url)
        body = json.loads(request.content)
        prompt = body["messages"][-1]["content"]
        name, subject = next(
            (name, subject)
            for name in homes
            for subject in ("foreground", "history", "finalize", "manual", "operator")
            if f"Plan {name}-{subject}" in prompt
        )
        bearer = request.headers["Authorization"]
        requests.append((name, subject, bearer))
        assert bearer == f"Bearer fake-{name}-{current[name]}", (name, subject, bearer)
        if subject in {"history", "finalize"}:
            assert not isinstance(current_scope(), TurnScope)
        if subject == "operator" and fail_operator_request:
            return httpx.Response(400, request=request, json={"error": {"message": "injected provider failure"}})
        if subject == "foreground":
            candidate = f"{name} initial plan" if "(none)" in prompt else f"{name} updated plan"
        else:
            candidate = f"{name} {subject} plan"
        content = json.dumps({"action": "rename", "title": candidate})
        return httpx.Response(200, request=request, json={
            "id": "title-check",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-4o-mini",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        })

    if not restart:
        for name, home in homes.items():
            home.mkdir()
            (home / "config.yaml").write_text(f"""
model:
  provider: custom
  default: gpt-4o-mini
  base_url: {ENDPOINT}
auxiliary:
  title_generation:
    provider: custom
    model: gpt-4o-mini
    base_url: {ENDPOINT}
plugins:
  entries:
    {PLUGIN}:
      settings:
        every_n_turns: 1
        min_interval_minutes: 0
        rename_confirmations: 0
      llm:
        allow_task_override: true
""", encoding="utf-8")
    set_multiplex_active(True)
    try:
        try:
            get_secret("OPENAI_API_KEY")
        except UnscopedSecretError:
            pass
        else:
            raise AssertionError("test expected unscoped credential reads to fail closed")

        with patch.object(httpx.Client, "send", fake_send):
            if restart:
                load("alpha")
                assert not scanners() and not requests
                assert title("alpha", "closed") == (None, None)
                fire("alpha", "pre_llm_call")
                assert len(scanners()) == 1
                wait_for(
                    lambda: title("alpha", "closed") == ("alpha finalize plan", TitleSource.LLM),
                    "persisted finalize intent did not resume in a fresh process",
                )
                assert title("beta", "closed") == (None, None)
                print("fresh process stays idle and restores finalize intent on the next foreground turn | OK", flush=True)
                return

            for name in homes:
                seed(name, "history", "history")
                load(name)

            managers["alpha"].invoke_hook("pre_llm_call", session_id="cron", platform="cron")
            assert not scanners() and not requests
            assert all(not (home / "plugin-data" / PLUGIN / "state.json").exists() for home in homes.values())
            print("unscoped load and internal hooks leave scanner dormant | OK", flush=True)

            with ThreadPoolExecutor(max_workers=2) as workers:
                starts = [workers.submit(fire, "alpha", "pre_llm_call", sid) for sid in ("first", "second")]
                for start in starts:
                    start.result()
            first_scanner, = scanners()
            assert title("beta", "history") == (None, None)
            current["alpha"] = "rotated"
            fire("alpha", "pre_llm_call")
            assert scanners() == {first_scanner}
            fire("beta", "pre_llm_call")
            beta_scanner, = scanners() - {first_scanner}
            wait_for(
                lambda: all(title(name, "history") == (f"{name} history plan", TitleSource.LLM) for name in homes),
                "30-second compensation failed for one or more profiles",
            )
            assert ("alpha", "history", "Bearer fake-alpha-rotated") in requests
            assert ("beta", "history", "Bearer fake-beta-first") in requests
            print("30-second compensation, isolated profile credentials and credential refresh | OK", flush=True)

            seed("alpha", "foreground", "foreground")
            seed("alpha", "manual", "manual", title="Pinned by user")
            fire("alpha", "pre_llm_call")
            fire("alpha", "on_session_end", completed=True)
            wait_for(lambda: title("alpha", "foreground") == ("alpha initial plan", TitleSource.LLM), "first title missing")
            fire("alpha", "pre_llm_call")
            fire("alpha", "on_session_end", completed=True)
            wait_for(lambda: title("alpha", "foreground") == ("alpha updated plan", TitleSource.LLM), "dynamic title missing")

            seed("alpha", "operator", "operator")
            with scope("alpha"):
                handler = managers["alpha"]._plugin_commands["autotitler"]["handler"]
                assert "user title" in handler("rename-now man")
                assert "model call failed" in handler("rename-now op")
                assert title("alpha", "operator") == (None, None)
                fail_operator_request = False
                assert "renamed" in handler("rename-now op")
            assert title("alpha", "operator") == ("alpha operator plan", TitleSource.LLM)
            assert title("alpha", "manual") == ("Pinned by user", TitleSource.USER)
            assert all(subject != "manual" for _, subject, _ in requests)
            assert scanners() == {first_scanner, beta_scanner}
            print("normal title, dynamic rename, manual protection and rename-now failure/recovery | OK", flush=True)

            seed("alpha", "closed", "finalize")
            fire("alpha", "on_session_finalize", "closed")
            state_path = homes["alpha"] / "plugin-data" / PLUGIN / "state.json"
            assert json.loads(state_path.read_text())["sessions"]["closed"]["finalize_intent"]
            assert title("alpha", "closed") == (None, None)
            assert managers["alpha"].unload(PLUGIN)
            first_scanner.join(timeout=5)
            assert scanners() == {beta_scanner}
            print("unloading one profile stops only its scanner | OK", flush=True)
    finally:
        for manager in managers.values():
            manager.unload(PLUGIN)
        for scanner in scanners():
            scanner.join(timeout=5)
        set_multiplex_active(False)
        assert not scanners()


def main():
    with tempfile.TemporaryDirectory(prefix="autotitler-profiles-") as directory:
        root = Path(directory)
        os.environ["HERMES_HOME"] = str(root)
        check_profiles(root)
        process = multiprocessing.get_context("spawn").Process(
            target=check_profiles, args=(root,), kwargs={"restart": True},
        )
        process.start()
        process.join(timeout=60)
        if process.is_alive():
            process.terminate()
            process.join()
        assert process.exitcode == 0, f"restart check exited with {process.exitcode}"


if __name__ == "__main__":
    main()
