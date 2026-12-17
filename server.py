"""Ads launcher web app.

On your own Mac: python3 server.py  then open http://127.0.0.1:8765
Hosted for a team: set TEAM_PASSWORD (and the Meta settings) as environment variables.
"""
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import editor
import launcher
from meta_api import MetaClient, MetaError

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR") or ROOT
UPLOADS = os.path.join(DATA, "uploads")
RUNS = os.path.join(DATA, "runs")
TEAM_PASSWORD = os.environ.get("TEAM_PASSWORD", "")
HOSTED = bool(TEAM_PASSWORD or os.environ.get("RENDER"))
SESSION_KEY = secrets.token_bytes(32)  # a restart signs everyone out
SESSION_SECONDS = 12 * 3600
FAILED_LOGINS = {}  # address -> times of recent wrong passwords
UPLOAD_KEEP_SECONDS = 7 * 24 * 3600
PORT = int(os.environ.get("PORT", "8765"))
MAX_UPLOAD = 2 * 1024 ** 3
BUSY = set()  # run ids currently launching or activating
LOCK = threading.Lock()


def load_config():
    cfg = {}
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    cfg[k.strip()] = v.strip().strip("\"'")
    # Hosts keep secrets in environment variables; those win over the file.
    for key in SETTINGS + ["API_VERSION", "AD_ACCOUNT_IDS"]:
        if os.environ.get(key):
            cfg[key] = os.environ[key].strip()
    return cfg


# The ad accounts offered in the dropdown. AD_ACCOUNT_IDS (comma separated) replaces them.
DEFAULT_ACCOUNTS = ["5257624184259979", "391323574362391"]


def account_ids(cfg):
    listed = [a.strip().replace("act_", "") for a in cfg.get("AD_ACCOUNT_IDS", "").split(",")]
    return [a for a in listed if a] or DEFAULT_ACCOUNTS


def for_account(cfg, account_id):
    """The settings for one chosen account. Only listed accounts can be used."""
    if account_id not in account_ids(cfg):
        raise MetaError("Choose an ad account")
    return {**cfg, "AD_ACCOUNT_ID": account_id}


def accounts(client, cfg):
    """Each allowed account with its name as Meta reports it."""
    rows = []
    for account_id in account_ids(cfg):
        try:
            info = account_info(client, {"AD_ACCOUNT_ID": account_id})
            rows.append({"id": account_id, "name": info["name"], "currency": info["currency"]})
        except (MetaError, KeyError) as e:
            rows.append({"id": account_id, "error": str(e)})
    return rows


SETTINGS = ["ACCESS_TOKEN", "PAGE_ID", "IG_USER_ID", "PIXEL_ID", "APP_SECRET"]


def save_config(values):
    """Writes the settings typed into the page to .env. Blank fields keep the saved value."""
    cfg = load_config()
    for key in SETTINGS:
        value = str(values.get(key, "")).strip()
        if "\n" in value or "\r" in value:
            raise ValueError(f"{key} must be a single line")
        if value:
            cfg[key] = value
    path = os.path.join(ROOT, ".env")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in cfg.items())


def sign(expires):
    return hmac.new(SESSION_KEY, str(expires).encode(), "sha256").hexdigest()


def new_session():
    expires = int(time.time()) + SESSION_SECONDS
    return f"{expires}.{sign(expires)}"


def valid_session(cookie_header):
    match = re.search(r"(?:^|;\s*)session=(\d+)\.([0-9a-f]{64})", cookie_header or "")
    return bool(match) and int(match[1]) > time.time() \
        and hmac.compare_digest(match[2], sign(int(match[1])))


def check_password(address, attempt):
    """Returns (ok, message). Ten wrong tries lock that address out for 15 minutes."""
    now = time.time()
    with LOCK:
        recent = [t for t in FAILED_LOGINS.get(address, []) if now - t < 900]
        FAILED_LOGINS[address] = recent
        if len(recent) >= 10:
            return False, "Too many wrong tries. Wait 15 minutes."
        if hmac.compare_digest(attempt.encode(), TEAM_PASSWORD.encode()):
            return True, ""
        recent.append(now)
    return False, "Wrong password."


def remove_old_uploads():
    for name in os.listdir(UPLOADS):
        path = os.path.join(UPLOADS, name)
        try:
            if time.time() - os.path.getmtime(path) > UPLOAD_KEEP_SECONDS:
                os.remove(path)
        except OSError:
            pass


LOGIN_PAGE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in - Manuj's Meta Ads Launcher</title>
<style>:root{color-scheme:light dark}body{font:15px system-ui;max-width:300px;margin:18vh auto;
padding:0 16px}input,button{width:100%;box-sizing:border-box;padding:10px;margin-top:10px;
font:inherit}</style>
<h2>Manuj's Meta Ads Launcher</h2><form method="post" action="/login">
<input type="password" name="password" placeholder="Team password" autofocus required>
<button>Sign in</button></form><p>MESSAGE</p>"""


def make_client(cfg, **options):
    if not cfg.get("ACCESS_TOKEN"):
        raise MetaError("Add ACCESS_TOKEN to the settings")
    return MetaClient(cfg["ACCESS_TOKEN"], cfg.get("APP_SECRET", ""),
                      cfg.get("API_VERSION") or "v27.0", **options)


def account_info(client, cfg):
    account = "act_" + cfg.get("AD_ACCOUNT_ID", "").replace("act_", "")
    return client.get(account, fields="name,currency,account_status,timezone_name")


def listing(url):
    cfg = load_config()
    client = make_client(cfg)
    if url.path != "/api/adsets":
        cfg = for_account(cfg, parse_qs(url.query).get("account", [""])[0])
    account = "act_" + cfg.get("AD_ACCOUNT_ID", "")
    live = ["ACTIVE", "PAUSED", "CAMPAIGN_PAUSED", "IN_PROCESS", "WITH_ISSUES"]
    if url.path == "/api/apps":
        return client.get_all(f"{account}/advertisable_applications",
                              fields="id,name,object_store_urls")
    if url.path == "/api/campaigns":
        return client.get_all(f"{account}/campaigns", effective_status=live,
                              fields="id,name,objective,effective_status")
    campaign_id = parse_qs(url.query)["campaign_id"][0]
    if not campaign_id.isdigit():
        raise ValueError("bad id")
    return client.get_all(f"{campaign_id}/adsets", effective_status=live,
                          fields="id,name,effective_status")


def safe_id(value):
    if not re.fullmatch(r"[0-9a-f]{32}", value or ""):
        raise ValueError("bad id")
    return value


def file_path(file_id):
    return os.path.join(UPLOADS, safe_id(file_id))


def run_path(run_id):
    return os.path.join(RUNS, safe_id(run_id) + ".json")


def save_run(state):
    tmp = run_path(state["run_id"]) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, run_path(state["run_id"]))


def load_run(run_id):
    with open(run_path(run_id)) as f:
        return json.load(f)


def claim(run_id):
    with LOCK:
        if run_id in BUSY:
            raise MetaError("This run is already in progress")
        BUSY.add(run_id)


def targets_for(client, spec):
    """The chosen existing ad sets, checked to be in the chosen account."""
    if spec.get("mode") != "existing":
        return None
    return launcher.lookup_adsets(client, spec.get("adset_ids", []), spec.get("account_id"))


def start_launch(spec, run_id):
    cfg = for_account(load_config(), spec.get("account_id"))
    client = make_client(cfg)
    targets = targets_for(client, spec)
    errors = launcher.validate(spec, cfg, targets)
    if errors:
        return {"errors": errors}
    currency = account_info(client, cfg)["currency"]
    state = load_run(run_id) if run_id else {"run_id": uuid.uuid4().hex}
    if state.get("mode", spec.get("mode", "new")) != spec.get("mode", "new"):
        return {"errors": ["Press 'Start over' before switching between new and existing"]}
    if state.get("account_id", spec["account_id"]) != spec["account_id"]:
        return {"errors": ["Press 'Start over' before switching ad account"]}
    claim(state["run_id"])
    state["account_id"] = spec["account_id"]
    state["mode"] = spec.get("mode", "new")
    state["status"] = "running"
    save_run(state)

    def work():
        try:
            launcher.launch(client, cfg, spec, state, file_path, save_run, currency, targets)
        finally:
            BUSY.discard(state["run_id"])

    threading.Thread(target=work, daemon=True).start()
    return {"run_id": state["run_id"]}


def start_download(body):
    """Downloads in the background; the page polls /api/run for progress and the data."""
    cfg = for_account(load_config(), body.get("account"))
    state = {"run_id": uuid.uuid4().hex, "kind": "download", "status": "running",
             "progress": "Starting download"}

    def say(text):
        state["progress"] = text
        save_run(state)

    client = make_client(cfg, retries=2, on_wait=lambda s: say(
        f"Meta is limiting requests; waiting {s} seconds before trying again"))
    claim(state["run_id"])
    save_run(state)

    def work():
        try:
            state["data"] = editor.download(
                client, "act_" + cfg["AD_ACCOUNT_ID"], body.get("preset") or "last_7d",
                body.get("scope") or "live", body.get("name") or "", say)
            state["status"] = "finished"
        except Exception as e:
            state["status"], state["error"] = "stopped", str(e)
        finally:
            save_run(state)
            BUSY.discard(state["run_id"])

    threading.Thread(target=work, daemon=True).start()
    return {"run_id": state["run_id"]}


def start_edits(body):
    cfg = for_account(load_config(), body.get("account_id"))
    changes = body.get("changes") or []
    if not changes or len(changes) > 2000:
        raise ValueError("Send between 1 and 2000 changes")
    client = make_client(cfg)
    currency = account_info(client, cfg)["currency"]
    state = {"run_id": uuid.uuid4().hex, "kind": "editor", "account_id": cfg["AD_ACCOUNT_ID"]}
    claim(state["run_id"])
    save_run(state)

    def work():
        try:
            editor.apply(client, cfg["AD_ACCOUNT_ID"], currency, changes, state, save_run)
        finally:
            BUSY.discard(state["run_id"])

    threading.Thread(target=work, daemon=True).start()
    return {"run_id": state["run_id"]}


def dry_run(spec):
    cfg = load_config()
    if spec.get("account_id"):
        cfg = for_account(cfg, spec["account_id"])
    # Let people preview before the .env file is filled in.
    for key in ("AD_ACCOUNT_ID", "PAGE_ID", "IG_USER_ID", "PIXEL_ID"):
        cfg[key] = cfg.get(key) or f"<{key}>"
    # Existing ad sets are read from Meta (read only); nothing is created.
    targets = targets_for(make_client(cfg), spec) if spec.get("mode") == "existing" else None
    errors = launcher.validate(spec, cfg, targets)
    if errors:
        return {"errors": errors}
    client = launcher.DryRunClient()
    state = launcher.launch(client, cfg, spec, {}, file_path, lambda s: None, "INR", targets)
    return {"calls": client.calls, "error": state["error"]}


class Handler(BaseHTTPRequestHandler):
    timeout = 120  # drop connections that stall

    def login_page(self, message="", code=200):
        self.send(code, LOGIN_PAGE.replace("MESSAGE", message).encode(),
                  "text/html; charset=utf-8")

    def redirect(self, to, cookie=None):
        self.send_response(303)
        self.send_header("Location", to)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def signed_in(self):
        return not TEAM_PASSWORD or valid_session(self.headers.get("Cookie"))

    def login(self):
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 4096:
            self.close_connection = True
            return self.login_page("Wrong password.", 400)
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        # The last forwarded address is the one added by the host's own proxy.
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
        ok, message = check_password(forwarded or self.client_address[0],
                                     form.get("password", [""])[0])
        if not ok:
            time.sleep(1)
            return self.login_page(message, 401)
        secure = "; Secure" if os.environ.get("RENDER") else ""
        self.redirect("/", f"session={new_session()}; Path=/; Max-Age={SESSION_SECONDS}; "
                           f"HttpOnly; SameSite=Strict{secure}")

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, writing):
        # Blocks other websites in your browser from driving this server. On a host,
        # the password and the same-site cookie do that job instead of the Host check.
        local = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        if not HOSTED and self.headers.get("Host") not in local:
            return False
        return not writing or self.headers.get("X-Launcher") == "1"

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/healthz":
            return self.send(200, {"ok": True})
        if not self.allowed(False):
            return self.send(403, {"error": "forbidden"})
        if url.path == "/login":
            return self.login_page()
        if not self.signed_in():
            if url.path in ("/", "/editor"):
                return self.redirect("/login")
            return self.send(401, {"error": "Sign in again"})
        try:
            if url.path in ("/", "/editor"):
                page = "editor.html" if url.path == "/editor" else "index.html"
                with open(os.path.join(ROOT, page), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/api/status":
                cfg = load_config()
                missing = [k for k in ("ACCESS_TOKEN", "PAGE_ID") if not cfg.get(k)]
                if missing:
                    return self.send(200, {"connected": False, "hosted": HOSTED,
                                           "message": "Missing settings: " + ", ".join(missing)})
                rows = accounts(make_client(cfg, retries=0, timeout=20), cfg)
                working = [r for r in rows if not r.get("error")]
                return self.send(200, {
                    "connected": bool(working), "hosted": HOSTED, "accounts": rows,
                    "message": "" if working else rows[0]["error"]})
            if url.path in ("/api/campaigns", "/api/adsets", "/api/apps"):
                return self.send(200, {"data": listing(url)})
            if url.path == "/api/run":
                state = load_run(parse_qs(url.query)["id"][0])
                if state["status"] == "running" and state["run_id"] not in BUSY:
                    state.update(status="stopped", error="The server was restarted during this "
                                 "run. Check Ads Manager for half-created ads, then retry.")
                return self.send(200, state)
        except (MetaError, OSError, ValueError, KeyError) as e:
            return self.send(200, {"connected": False, "hosted": HOSTED,
                                   "message": str(e), "error": str(e)})
        except Exception as e:  # never leave the page waiting for an answer
            message = f"Unexpected problem: {type(e).__name__}: {e}"
            return self.send(500, {"connected": False, "message": message, "error": message})
        self.send(404, {"error": "not found"})

    def do_PUT(self):
        """Receives one creative file as the raw request body."""
        if not self.allowed(True) or urlparse(self.path).path != "/api/upload":
            return self.send(403, {"error": "forbidden"})
        if not self.signed_in():
            self.close_connection = True
            return self.send(401, {"error": "Sign in again"})
        remove_old_uploads()
        remaining = int(self.headers.get("Content-Length", 0))
        if not 0 < remaining <= MAX_UPLOAD:
            self.close_connection = True
            return self.send(400, {"error": "File is empty or larger than 2 GB"})
        file_id = uuid.uuid4().hex
        with open(file_path(file_id), "wb") as f:
            while remaining:
                chunk = self.rfile.read(min(remaining, 1 << 20))
                if not chunk:
                    return self.send(400, {"error": "Upload was interrupted"})
                f.write(chunk)
                remaining -= len(chunk)
        self.send(200, {"file_id": file_id})

    def do_POST(self):
        if TEAM_PASSWORD and self.path == "/login":
            return self.login()
        if not self.allowed(True) or not self.signed_in():
            self.close_connection = True
            code, message = (403, "forbidden") if self.signed_in() else (401, "Sign in again")
            return self.send(code, {"error": message})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= 2 * 1024 ** 2:
                self.close_connection = True
                return self.send(400, {"error": "Request is too large"})
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/settings":
                if HOSTED:
                    return self.send(403, {"error": "Settings are managed on the hosting service"})
                save_config(body)
                return self.send(200, {"saved": True})
            if self.path == "/api/preview":
                return self.send(200, dry_run(body["spec"]))
            if self.path == "/api/launch":
                return self.send(200, start_launch(body["spec"], body.get("run_id")))
            if self.path == "/api/editor/download":
                return self.send(200, start_download(body))
            if self.path == "/api/editor/apply":
                return self.send(200, start_edits(body))
            if self.path == "/api/activate":
                cfg = load_config()
                state = load_run(body["run_id"])
                claim(state["run_id"])
                try:
                    launcher.activate(make_client(cfg), state, save_run)
                finally:
                    BUSY.discard(state["run_id"])
                return self.send(200, state)
        except (MetaError, OSError, ValueError, KeyError) as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:  # never leave the page waiting for an answer
            return self.send(500, {"error": f"Unexpected problem: {type(e).__name__}: {e}"})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    if HOSTED and len(TEAM_PASSWORD) < 12:
        raise SystemExit("Set TEAM_PASSWORD to at least 12 characters before hosting")
    os.makedirs(UPLOADS, exist_ok=True)
    os.makedirs(RUNS, exist_ok=True)
    host = "0.0.0.0" if HOSTED else "127.0.0.1"
    print(f"Manuj's Meta Ads Launcher running on {host}:{PORT}  (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer((host, PORT), Handler).serve_forever()
