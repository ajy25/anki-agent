"""Frozen app entry point; keep logs and mutable files outside the bundle."""
from pathlib import Path
import json
import sys
import tempfile


def smoke_test(report: Path):
    # Normal startup depends on the launcher even when the backend tests pass.
    from launcher import main, settings_menu
    from PyObjCTools import AppHelper
    assert callable(main) and callable(AppHelper.callAfter) and settings_menu()
    from werkzeug.test import Client
    from werkzeug.wrappers import Response
    from ankiagent.desktop import DesktopManager, create_desktop_app
    from ankiagent.settings import SettingsStore
    import ankiagent
    import openai
    from ankiagent.llm_client import OPENROUTER_BASE_URL
    with openai.OpenAI(api_key="sk-or-smoke-not-real", base_url=OPENROUTER_BASE_URL) as client:
        assert str(client.base_url).startswith(OPENROUTER_BASE_URL)
    import importlib.util
    assert importlib.util.find_spec("webview.platforms.cocoa") is not None
    root = Path(ankiagent.__file__).parent
    for relative in ("templates/setup.html", "templates/index.html", "static/setup.js", "static/setup.css", "static/app.js",
                     "static/app.css", "ambient_addon.py", "live.py", "live_addon.py", "native_workspace.py", "native_material.py"):
        assert (root / relative).is_file(), relative
    with tempfile.TemporaryDirectory() as temporary:
        temporary = Path(temporary)
        store = SettingsStore(temporary / "preferences")
        # First run must work before any keys, profile, or add-on are present.
        manager = DesktopManager(store=store)
        application, _ = create_desktop_app(manager)
        client = Client(application, Response)
        page = client.get("/", base_url="http://127.0.0.1")
        assert b"Set up Anki Agent" in page.data
        checkbox = page.data.split(b'id="setup-ambient"', 1)[1].split(b">", 1)[0]
        assert b'type="checkbox"' in checkbox and b"checked" not in checkbox
        assert not store.root.exists()
        page.close()
        store.vault.set("sk-or-local-smoke-test-only")
        assert store.get_key() == "sk-or-local-smoke-test-only"
        assert store.vault.path.stat().st_mode & 0o777 == 0o600
        manager = DesktopManager(store=store)
        application, _ = create_desktop_app(manager)
        client = Client(application, Response)
        page = client.get("/setup", base_url="http://127.0.0.1")
        assert page.status_code == 200
        assert b"Set up Anki Agent" in page.data
        assert client.get("/api/setup/state", base_url="http://127.0.0.1").status_code == 403
        # Exercise the packaged indexer, SQLite extension, templates, and deck
        # changes using only synthetic local data and a disposable .env key.
        import sqlite3
        collection = temporary / "collection.anki2"
        with sqlite3.connect(collection) as connection:
            connection.executescript("""
                CREATE TABLE fields (ntid INTEGER, ord INTEGER, name TEXT);
                INSERT INTO fields VALUES (1,0,'Front'),(1,1,'Back');
                CREATE TABLE decks (id INTEGER, name TEXT);
                INSERT INTO decks VALUES (1,'Study'),(2,'Study'||char(31)||'GI');
                CREATE TABLE cards (nid INTEGER, did INTEGER);
                INSERT INTO cards VALUES (1,1),(2,2);
                CREATE TABLE notes (id INTEGER, guid TEXT, flds TEXT, tags TEXT, mid INTEGER);
                INSERT INTO notes VALUES (1,'first','First sample card',' Practice::A::123 ',1),(2,'second','Second sample card',' Practice::A::123 ',1);
            """)
        original = collection.read_bytes()
        for deck, expected in (("Study", 2), ("Study::GI", 1)):
            manager.config = {"deck_path": str(collection), "deck_name": deck, "enable_hotkey": False}
            manager.store.save(manager.config)
            manager._prepare()
            assert manager.status == "ready", manager.message
            result = client.get("/api/stats", base_url="http://127.0.0.1")
            assert result.get_json()["notes"] == expected, result.data
            result.close()
        page = client.get("/", base_url="http://127.0.0.1")
        assert b'openai/gpt-6-luna' in page.data
        assert b'deepseek/deepseek-v4.1-flash-1214' in page.data
        assert b'tencent/hy4.1-flash' in page.data
        assert b'openrouter/free' in page.data and b'data-efforts="auto"' in page.data
        assert b'id="effort-select"' in page.data and b'google/gemini-' not in page.data
        assert b'openai/gpt-oss-120b' not in page.data
        assert b'<optgroup label="OpenRouter">' in page.data
        assert b'google/gemini-2.5-flash-lite' not in page.data
        page.close()
        preview = client.get("/api/semantic", base_url="http://127.0.0.1")
        assert preview.get_json()["total"] == 1 and not preview.get_json()["enabled"]
        preview.close()
        # Exercise the packaged HTTP adapter, batch persistence and vector
        # ranking using synthetic inputs only, without a live OpenRouter key.
        import httpx
        import time
        from ankiagent import semantic
        index = semantic.current()
        def fake_embeddings(request):
            assert request.url.path == "/api/v1/embeddings"
            body = json.loads(request.content)
            assert len(body["input"]) == 1 and body["model"] == semantic.MODEL
            return httpx.Response(200, json={"data": [
                {"index": 0, "embedding": [1.] + [0.] * (semantic.DIM - 1)}]})
        index._client = lambda: httpx.Client(transport=httpx.MockTransport(fake_embeddings))
        index.change("update", False, index.token)
        deadline = time.monotonic() + 5
        while index.running and time.monotonic() < deadline:
            time.sleep(.01)
        assert index.status()["available"], index.status()["error"]
        hybrid = client.post("/api/hybrid-search", json={"q":"unrelatedword"},
                             base_url="http://127.0.0.1")
        assert hybrid.get_json()["semantic"] and hybrid.get_json()["total"] == 1, hybrid.data
        hybrid.close()
        index.change("delete", False, index.token)
        assert collection.read_bytes() == original, "Source collection was modified"
        page = client.get("/", base_url="http://127.0.0.1")
        assert b"setup-settings" in page.data
        assert b'id="tutor-prompt-mode"' in page.data
        assert b'id="id-search"' in page.data and b'data-mode="agent"' not in page.data
        from ankiagent.llm_client import FREE_ROUTER, available_models, reasoning_kwargs
        from ankiagent.tutor_usage import TutorUsage
        for model in available_models():
            usage = TutorUsage(model, None)
            usage.report(0, 0, {"prompt_tokens": 1000, "completion_tokens": 50}, final=True)
            assert not usage.total["estimated"] and not usage.total["unpriced"]
            if model == FREE_ROUTER:
                assert usage.total["cost_usd"] == 0 and reasoning_kwargs(model) == {}
            else:
                assert usage.total["cost_usd"] > 0
        prompts = []
        for mode in ("tutor", "ambient"):
            response = client.get(f"/api/tutor/settings?mode={mode}", base_url="http://127.0.0.1")
            prompts.append(response.get_json()["defaults"])
            response.close()
        for field in ("system_prompt", "first_turn_format"):
            assert all(p[field] for p in prompts) and prompts[0][field] != prompts[1][field]
        from ankiagent import llm
        assert llm._sanitize_answer("Explanation [1,3].") == "Explanation [1][3]."
        assert all("each comparison bullet" in p["system_prompt"] for p in prompts)
        from io import BytesIO
        from zipfile import ZipFile
        # The two-column sample cards table lacks review IDs. Setup should
        # report that locally without contacting any running Anki process.
        status = client.get("/api/ambient/status", base_url="http://127.0.0.1")
        assert status.get_json() == {"status": "no_cards"}
        status.close()
        addon = client.get("/api/ambient/addon", base_url="http://127.0.0.1")
        with ZipFile(BytesIO(addon.data)) as package:
            assert json.loads(package.read("manifest.json"))["package"] == "ankiagent_ambient"
            assert b"reviewer_did_show_answer" in package.read("__init__.py")
        addon.close()
        assert not (store.root / "AnkiAgentAmbient.ankiaddon").exists()
        search_result = client.get("/api/search?q=sample", base_url="http://127.0.0.1")
        assert search_result.get_json()["total"] == 1
        search_result.close()
        ids = client.post("/api/question-ids", json={"ids": ["123"], "tag_prefix": "Practice::A"},
                          base_url="http://127.0.0.1")
        assert ids.status_code == 200 and ids.get_json()["total"] == 1, ids.data
        ids.close()
        page.close()
    report.write_text(json.dumps({"ok": True, "architecture": __import__("platform").machine(),
                                  "launcher": True, "setup": True, "ambient_optional": True, "native_webview_module": True,
                                  "headless": True, "local_search": True, "indexing": True,
                                  "deck_switching": True, "source_read_only": True, "openrouter": True, "semantic": True,
                                  "citations": True}))


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        report = Path(sys.argv[sys.argv.index("--report") + 1])
        smoke_test(report)
    else:
        from ankiagent.settings import data_dir
        logs = data_dir() / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "desktop.log").open("a", buffering=1) as stream:
            sys.stdout = sys.stderr = stream
            from launcher import main
            main()
