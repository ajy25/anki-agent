"""Desktop onboarding stays available even before a deck can be indexed."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import secrets
import sqlite3
import threading

from flask import Flask, jsonify, render_template, request
from werkzeug.wsgi import ClosingIterator

from .index_cleanup import clean_stale_indexes
from .settings import SettingsStore, discover_profiles
from .providers import PROVIDERS, desktop_provider
from .parse import desktop_source, list_anki_decks, looks_like_anki_collection


def validate_key(key: str, provider: str = "openrouter") -> None:
    provider = desktop_provider(provider)
    info = PROVIDERS[provider]
    label, prefix = info["label"], info["prefix"]
    if not key.startswith(prefix) or any(char.isspace() for char in key):
        raise ValueError(f"Enter your {label} API key starting with {prefix}.")
    try:
        # /models is public and cannot validate a key. /key authenticates
        # without spending credits or sending any deck content.
        import httpx
        with httpx.Client(timeout=10) as client:
            response = client.get("https://openrouter.ai/api/v1/key",
                                  headers={"Authorization": f"Bearer {key}"})
            response.raise_for_status()
            if not isinstance(response.json().get("data"), dict):
                raise RuntimeError("Invalid key response")
    except Exception as error:
        code = getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)
        if code in (401, 403):
            raise ValueError(f"{label} did not accept this key. Check it or create a new one.") from None
        raise ValueError(f"Could not reach {label} to check the key. Check your connection and try again.") from None


def collection_decks(raw: str) -> tuple[Path, list[str]]:
    path = Path(raw).expanduser().resolve()
    if not raw or not path.is_file():
        raise ValueError("Choose your Anki collection file first.")
    if path.suffix.lower() in (".apkg", ".colpkg"):
        raise ValueError("Choose collection.anki2 from an Anki profile, rather than an exported package.")
    if not looks_like_anki_collection(path):
        raise ValueError("This is not an Anki collection. Choose your profile's collection.anki2 file.")
    try:
        with desktop_source(path) as source:
            decks = list_anki_decks(source, include_subdecks=True)
    except PermissionError as exc:
        raise ValueError("Anki Agent needs access to the collection or its local cache. Check folder permissions and click Refresh.") from exc
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorname", "SQLite error")
        raise ValueError(f"Could not read the deck list ({code}). Check your Anki profile and click Refresh.") from exc
    except OSError as exc:
        raise ValueError(f"Could not open the collection or Live snapshot ({exc.strerror}). Click Refresh.") from exc
    return path, decks


class DesktopManager:
    def __init__(self, store=None, backend_factory=None):
        self.store = store or SettingsStore()
        self.config = self.store.read() or {
            "deck_path": os.environ.get("DECK_PATH", ""),
            "deck_name": os.environ.get("DECK_NAME", ""), "enable_hotkey": bool(os.environ.get("HOTKEY")),
        }
        # Older settings may name Groq. Retain the deck and read only the OpenRouter key.
        self.config["provider"] = "openrouter"
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.requests_done = threading.Condition(self.lock)
        self.active_requests = 0
        self.state_lock = threading.Lock()
        self.status = "setup"
        self.message = ""
        self.backend = None
        self.backend_factory = backend_factory or self._load_backend
        self.on_ready = None

    def state(self):
        keys = {}
        for provider in PROVIDERS:
            try:
                keys[provider] = bool(self.store.get_key(provider))
            except RuntimeError:
                keys[provider] = False
        with self.state_lock:
            return {"status": self.status, "message": self.message, "config": self.config,
                    "has_key": any(keys.values()), "saved_keys": keys,
                    "providers": PROVIDERS, "profiles": discover_profiles()}

    def _set_status(self, status, message=""):
        with self.state_lock:
            self.status, self.message = status, message

    def startup(self):
        if self.config.get("deck_path"):
            self.prepare()

    def prepare(self):
        with self.state_lock:
            if self.status == "indexing":
                raise ValueError("Your deck is still being prepared. Please wait.")
            self.status, self.message = "indexing", "Preparing your deck…"
        threading.Thread(target=self._prepare, daemon=True).start()

    def _prepare(self):
        try:
            with self.lock:
                while self.active_requests:
                    self.requests_done.wait()
                path, decks = collection_decks(self.config.get("deck_path", ""))
                name = self.config.get("deck_name") or ""
                if name and name not in decks:
                    raise ValueError("That deck is no longer in this profile. Choose a deck again.")
                key = self.store.get_key()
                if not key:
                    raise ValueError("Add an OpenRouter API key to finish setup. Your deck selection is saved.")
                from . import semantic
                semantic.detach()
                os.environ.pop("LLM_MODEL", None)
                os.environ.update(DECK_PATH=str(path), DECK_NAME=name, LLM_PROVIDER="openrouter",
                    OPENROUTER_API_KEY=key, ANKIAGENT_PROVIDERS="openrouter",
                    ANKIAGENT_CACHE_DIR=str(self.store.root / "cache"))
                from .llm_client import reset_clients
                reset_clients()
                self.backend = self.backend_factory(path, name)
            self._set_status("ready")
            if self.on_ready:
                self.on_ready()
        except Exception as error:
            self._set_status("setup", str(error))
        finally:
            # Run on the preparation worker after reporting readiness to the UI.
            clean_stale_indexes(self.store.root / "cache")

    def _load_backend(self, path, name):
        from . import ingest, search
        from .media import resolve_media_dir
        ingest.DECK_PATH, ingest.DECK_NAME = path, name or None
        ingest.CACHE_DIR = self.store.root / "cache"
        ingest.DB_PATH = ingest.CACHE_DIR / "anki.db"
        search.DB_PATH = ingest.DB_PATH
        search.reset_conn()
        module = importlib.import_module("ankiagent.app")
        ingest.ensure_built()
        from . import semantic
        semantic.attach()
        module.app.config["MEDIA_DIR"] = resolve_media_dir(path)
        return module.app


def create_desktop_app(manager: DesktopManager, key_validator=validate_key):
    setup = Flask(__name__, static_folder="static", static_url_path="/setup-assets", template_folder="templates")

    @setup.before_request
    def local_requests_only():
        if request.host.split(":", 1)[0] not in ("127.0.0.1", "localhost"):
            return jsonify(error="Local requests only."), 403
        if request.path.startswith("/api/setup/"):
            if not secrets.compare_digest(request.headers.get("X-AnkiAgent-Setup-Token", ""), manager.token):
                return jsonify(error="Reopen the setup screen and try again."), 403

    @setup.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
        return response

    @setup.route("/")
    @setup.route("/setup")
    def index():
        return render_template("setup.html", token=manager.token, providers=PROVIDERS)

    @setup.get("/api/setup/state")
    def state():
        return jsonify(manager.state())

    @setup.post("/api/setup/decks")
    def decks():
        try:
            path, names = collection_decks(str((request.get_json(silent=True) or {}).get("path", "")))
            return jsonify(path=str(path), decks=names)
        except ValueError as error:
            return jsonify(error=str(error)), 400

    @setup.post("/api/setup/test-key")
    def test_key():
        data = request.get_json(silent=True) or {}
        key = str(data.get("key", "")).strip()
        try:
            provider = desktop_provider(data.get("provider") or manager.config.get("provider"))
            if not key:
                key = manager.store.get_key(provider)
            key_validator(key, provider)
            return jsonify(ok=True)
        except (ValueError, RuntimeError) as error:
            return jsonify(error=str(error)), 400

    @setup.post("/api/setup/save")
    def save():
        data = request.get_json(silent=True) or {}
        try:
            if manager.status == "indexing":
                raise ValueError("Your deck is still being prepared. Please wait.")
            path, names = collection_decks(str(data.get("path", "")))
            name = str(data.get("deck", "")).strip()
            if name and name not in names:
                raise ValueError("Choose a deck from the list.")
            submitted = data.get("keys", {"openrouter": data.get("key", "")})
            if data.get("provider", "openrouter") != "openrouter" or not isinstance(submitted, dict) or set(submitted) - {"openrouter"}:
                raise ValueError("Use the OpenRouter key field in Setup.")
            key = str(submitted.get("openrouter", "")).strip()
            if key:
                key_validator(key, "openrouter")
            else:
                key = manager.store.get_key()
            if not key:
                raise ValueError("Add an OpenRouter API key.")
            config = {"deck_path": str(path), "deck_name": name,
                      "enable_hotkey": data.get("enable_hotkey") is True, "provider": "openrouter"}
            manager.store.save(config, keys={"openrouter": key})
            manager.config = config
            manager.prepare()
            return jsonify(ok=True)
        except (ValueError, RuntimeError, OSError) as error:
            return jsonify(error=str(error)), 400

    class DesktopApp:
        def __call__(self, environ, start_response):
            if environ.get("HTTP_HOST", "").split(":", 1)[0] not in ("127.0.0.1", "localhost"):
                return setup.response_class("Local requests only.", status=403)(environ, start_response)
            path = environ.get("PATH_INFO", "/")
            if path == "/setup" or path.startswith(("/api/setup/", "/setup-assets/")):
                return setup(environ, start_response)
            if manager.status != "ready":
                return setup(environ, start_response)
            with manager.lock:
                backend = manager.backend if manager.status == "ready" else None
                if backend is not None:
                    manager.active_requests += 1
            if backend is None:
                return setup(environ, start_response)
            if path == "/api/ambient/events":
                # An idle reviewer subscription must release the old index
                # when Setup starts preparing a different profile or deck.
                environ["ankiagent.ready"] = lambda: manager.status == "ready"
            def release():
                with manager.lock:
                    manager.active_requests -= 1
                    manager.requests_done.notify_all()
            try:
                result = backend(environ, start_response)
                # A deck change waits for active streamed answers to finish.
                return ClosingIterator(result, release)
            except BaseException:
                release()
                raise

    return DesktopApp(), setup
