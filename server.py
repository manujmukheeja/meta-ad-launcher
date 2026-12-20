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
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import editor
import launcher
from meta_api import RATE_LIMIT_CODES, MetaClient, MetaError

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR") or ROOT
UPLOADS = os.path.join(DATA, "uploads")
RUNS = os.path.join(DATA, "runs")
TEAM_PASSWORD = os.environ.get("TEAM_PASSWORD", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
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
    for key in SETTINGS + ["API_VERSION", "AD_ACCOUNT_IDS", "EXTRA_TOKENS"]:
        if os.environ.get(key):
            cfg[key] = os.environ[key].strip()
    return cfg


# The ad accounts offered in the dropdown. AD_ACCOUNT_IDS (comma separated) replaces them.
DEFAULT_ACCOUNTS = ["5257624184259979", "391323574362391"]


def account_ids(cfg):
    listed = [a.strip().replace("act_", "") for a in cfg.get("AD_ACCOUNT_IDS", "").split(",")]
    return [a for a in listed if a] or DEFAULT_ACCOUNTS


TOKEN_FOR = {}  # ad account id -> name of the token that reaches it


def tokens(cfg):
    """[(name, token)]: the main token first, then the ones added in the admin page."""
    out = [("Main", cfg["ACCESS_TOKEN"])] if cfg.get("ACCESS_TOKEN") else []
    try:
        extra = json.loads(cfg.get("EXTRA_TOKENS") or "{}")
    except ValueError:
        extra = {}
    return out + [(n, t) for n, t in extra.items() if isinstance(t, str) and t]


def try_account(cfg, account_id):
    """Finds a token that can open this account. Returns (info, token name) or raises the
    first token's error."""
    first = None
    for name, token in tokens(cfg):
        try:
            info = account_info(make_client({**cfg, "ACCESS_TOKEN": token}, retries=0, timeout=20),
                                {"AD_ACCOUNT_ID": account_id})
            TOKEN_FOR[account_id] = name
            return info, name
        except (MetaError, KeyError) as e:
            first = first or e
    raise first or MetaError("Add an access token")


def for_account(cfg, account_id):
    """The settings for one chosen account, with the token that reaches it.
    Only listed accounts can be used."""
    if account_id not in account_ids(cfg):
        raise MetaError("Choose an ad account")
    available = dict(tokens(cfg))
    if TOKEN_FOR.get(account_id) not in available and len(available) > 1:
        try_account(cfg, account_id)
    token = available.get(TOKEN_FOR.get(account_id)) or cfg.get("ACCESS_TOKEN") or \
        next(iter(available.values()), "")
    return {**cfg, "AD_ACCOUNT_ID": account_id, "ACCESS_TOKEN": token}


def accounts(cfg):
    """Each allowed account with its name as Meta reports it, and which token reaches it."""
    rows = []
    for account_id in account_ids(cfg):
        try:
            info, name = try_account(cfg, account_id)
            rows.append({"id": account_id, "name": info["name"], "currency": info["currency"],
                         "token": name})
        except (MetaError, KeyError) as e:
            limited = getattr(e, "code", None) in RATE_LIMIT_CODES
            rows.append({"id": account_id, "error": str(e), "limited": limited})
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


def sign(expires, kind="session"):
    return hmac.new(SESSION_KEY, f"{kind}:{expires}".encode(), "sha256").hexdigest()


def new_session(kind="session", seconds=SESSION_SECONDS):
    expires = int(time.time()) + seconds
    return f"{expires}.{sign(expires, kind)}"


def valid_session(cookie_header, kind="session"):
    match = re.search(rf"(?:^|;\s*){kind}=(\d+)\.([0-9a-f]{{64}})", cookie_header or "")
    return bool(match) and int(match[1]) > time.time() \
        and hmac.compare_digest(match[2], sign(int(match[1]), kind))


def check_password(address, attempt, expected=None):
    """Returns (ok, message). Ten wrong tries lock that address out for 15 minutes."""
    now = time.time()
    with LOCK:
        recent = [t for t in FAILED_LOGINS.get(address, []) if now - t < 900]
        FAILED_LOGINS[address] = recent
        if len(recent) >= 10:
            return False, "Too many wrong tries. Wait 15 minutes."
        if hmac.compare_digest(attempt.encode(), (expected or TEAM_PASSWORD).encode()):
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


# ---- Admin: tokens and ad accounts ----

def mask(token):
    return f"…{token[-6:]}" if len(token) > 10 else "…"


def admin_state():
    cfg = load_config()
    reach = {}
    for account_id, name in TOKEN_FOR.items():
        reach.setdefault(name, []).append(account_id)
    return {"tokens": [{"name": n, "ends": mask(t), "main": n == "Main", "reaches": reach.get(n, [])}
                       for n, t in tokens(cfg)],
            "accounts": account_ids(cfg), "storage": storage_kind()}


def storage_kind():
    if not HOSTED:
        return "file"
    if os.environ.get("RENDER_API_KEY") and os.environ.get("RENDER_SERVICE_ID"):
        return "render"
    return "none"


def test_token(token):
    """What a token can reach, so the admin sees it works before saving it."""
    client = MetaClient(token.strip(), load_config().get("APP_SECRET", ""),
                        load_config().get("API_VERSION") or "v27.0", retries=0, timeout=20)
    me = client.get("me", fields="name")
    rows = client.get_all("me/adaccounts", fields="account_id,name")
    return {"user": me.get("name"), "accounts": [{"id": r["account_id"], "name": r.get("name")}
                                                  for r in rows]}


def admin_save(body):
    cfg = load_config()
    extra = dict((n, t) for n, t in tokens(cfg) if n != "Main")
    for name in body.get("remove_tokens") or []:
        extra.pop(name, None)
    for item in body.get("add_tokens") or []:
        name, token = str(item.get("name", "")).strip(), str(item.get("token", "")).strip()
        if not re.fullmatch(r"[\w .-]{1,40}", name) or name == "Main":
            raise ValueError("Give the token a short name (letters, numbers, spaces), not 'Main'")
        if not re.fullmatch(r"[A-Za-z0-9]{40,600}", token):
            raise ValueError("That doesn't look like a Meta access token")
        test_token(token)  # refuses tokens Meta doesn't accept
        extra[name] = token
    ids = [str(a).strip().replace("act_", "") for a in body.get("accounts") or []]
    if not ids or not all(a.isdigit() for a in ids):
        raise ValueError("Ad account IDs must be numbers, and keep at least one")
    values = {"EXTRA_TOKENS": json.dumps(extra), "AD_ACCOUNT_IDS": ",".join(dict.fromkeys(ids))}
    persist(values)
    TOKEN_FOR.clear()


def persist(values):
    """Saves settings where they survive a restart: Render's environment, or .env locally."""
    kind = storage_kind()
    if kind == "none":
        raise ValueError("To save from this page on Render, add RENDER_API_KEY in Render's "
                         "Environment settings (see DEPLOY.md)")
    if kind == "render":
        service = os.environ["RENDER_SERVICE_ID"]
        for key, value in values.items():
            req = urllib.request.Request(
                f"https://api.render.com/v1/services/{service}/env-vars/{key}",
                data=json.dumps({"value": value}).encode(), method="PUT",
                headers={"Authorization": f"Bearer {os.environ['RENDER_API_KEY']}",
                         "Content-Type": "application/json", "Accept": "application/json"})
            try:
                urllib.request.urlopen(req, timeout=30).close()
            except urllib.error.HTTPError as e:
                raise ValueError(f"Render refused to save {key} (HTTP {e.code})") from None
            os.environ[key] = value  # takes effect now, and Render keeps it for restarts
        return
    cfg = load_config()
    cfg.update(values)
    path = os.path.join(ROOT, ".env")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.writelines(f"{k}={v}\n" for k, v in cfg.items())


ADMIN_LOGIN = LOGIN_PAGE.replace('action="/login"', 'action="/admin/login"').replace(
    "Team password", "Admin password").replace("<h2>", "<h2>Admin · ")


def make_client(cfg, **options):
    if not cfg.get("ACCESS_TOKEN"):
        raise MetaError("Add ACCESS_TOKEN to the settings")
    return MetaClient(cfg["ACCESS_TOKEN"], cfg.get("APP_SECRET", ""),
                      cfg.get("API_VERSION") or "v27.0", **options)


def account_info(client, cfg):
    account = "act_" + cfg.get("AD_ACCOUNT_ID", "").replace("act_", "")
    return client.get(account, fields="name,currency,account_status,timezone_name")


def listing(url):
    cfg = for_account(load_config(), parse_qs(url.query).get("account", [""])[0])
    client = make_client(cfg)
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


LOST = ("The server restarted and lost this launch's progress (Render's free plan clears its "
        "files on every restart or redeploy).")


def get_run(run_id, saved=None):
    """A run's progress. If the server restarted and lost it, the copy the page kept is used
    instead, once everything in it is checked to belong to that ad account."""
    try:
        return load_run(run_id)
    except FileNotFoundError:
        pass
    if not (isinstance(saved, dict) and saved.get("run_id") == run_id
            and str(saved.get("account_id", "")).isdigit()):
        raise MetaError(LOST + " Check Ads Manager for what was already created, then press "
                        "Start over.")
    digits = lambda v: str(v) if str(v).isdigit() else None
    state = {"run_id": safe_id(run_id), "account_id": str(saved["account_id"]),
             "mode": "existing" if saved.get("mode") == "existing" else "new",
             "campaign_id": digits(saved.get("campaign_id", "")),
             "adsets": {str(k): digits(v) for k, v in (saved.get("adsets") or {}).items()
                        if digits(v)},
             "creatives": {str(k): digits(v) for k, v in (saved.get("creatives") or {}).items()
                           if digits(v)},
             "ads": {}, "media": {}, "activated": bool(saved.get("activated")),
             "status": "stopped", "error": None,
             "total": int(saved["total"]) if str(saved.get("total", "")).isdigit() else 0}
    if not state["campaign_id"]:
        state.pop("campaign_id")
    for key, entry in (saved.get("ads") or {}).items():
        if isinstance(entry, dict):
            kept = {k: str(v) for k, v in entry.items() if k in ("name", "step") and v}
            for k in ("ad_id", "adset_id"):
                if digits(entry.get(k, "")):
                    kept[k] = str(entry[k])
            state["ads"][str(key)] = kept
    ids = [state.get("campaign_id")] + list(state["adsets"].values()) + \
        list(state["creatives"].values()) + \
        [e[k] for e in state["ads"].values() for k in ("ad_id", "adset_id") if k in e]
    cfg = for_account(load_config(), state["account_id"])
    editor.owned(make_client(cfg), state["account_id"], [i for i in ids if i])
    save_run(state)
    return state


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


def start_launch(spec, run_id, saved=None):
    cfg = for_account(load_config(), spec.get("account_id"))
    client = make_client(cfg)
    targets = targets_for(client, spec)
    errors = launcher.validate(spec, cfg, targets)
    if errors:
        return {"errors": errors}
    currency = account_info(client, cfg)["currency"]
    state = get_run(run_id, saved) if run_id else {"run_id": uuid.uuid4().hex}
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

    def is_admin(self):
        """On your own Mac anyone at the keyboard is the admin; hosted, it takes ADMIN_PASSWORD."""
        if not HOSTED:
            return True
        return bool(ADMIN_PASSWORD) and valid_session(self.headers.get("Cookie"), "admin")

    def admin_login(self):
        length = int(self.headers.get("Content-Length", 0))
        if not ADMIN_PASSWORD or not 0 < length <= 4096:
            self.close_connection = True
            return self.send(400, b"Admin sign-in is off: set ADMIN_PASSWORD in Render.",
                             "text/plain; charset=utf-8")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
        forwarded = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
        ok, message = check_password("admin:" + (forwarded or self.client_address[0]),
                                     form.get("password", [""])[0], ADMIN_PASSWORD)
        if not ok:
            time.sleep(1)
            return self.send(401, ADMIN_LOGIN.replace("MESSAGE", message).encode(),
                             "text/html; charset=utf-8")
        secure = "; Secure" if os.environ.get("RENDER") else ""
        self.redirect("/admin", f"admin={new_session('admin', 3600)}; Path=/; Max-Age=3600; "
                                f"HttpOnly; SameSite=Strict{secure}")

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
            if url.path in ("/", "/editor", "/admin"):
                return self.redirect("/login")
            return self.send(401, {"error": "Sign in again"})
        try:
            if url.path == "/admin" or url.path.startswith("/api/admin/"):
                if not self.is_admin():
                    if url.path != "/admin":
                        return self.send(403, {"error": "Admin sign-in needed"})
                    if HOSTED and not ADMIN_PASSWORD:
                        return self.send(200, b"<p style='font:15px system-ui;margin:20vh auto;"
                                         b"max-width:420px'>The admin page is off. Add an "
                                         b"ADMIN_PASSWORD in Render's Environment settings, then "
                                         b"reload.</p>", "text/html; charset=utf-8")
                    return self.send(200, ADMIN_LOGIN.replace("MESSAGE", "").encode(),
                                     "text/html; charset=utf-8")
                if url.path == "/api/admin/state":
                    return self.send(200, admin_state())
            if url.path in ("/", "/editor", "/admin"):
                page = {"/editor": "editor.html", "/admin": "admin.html"}.get(url.path, "index.html")
                with open(os.path.join(ROOT, page), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/api/status":
                cfg = load_config()
                missing = [k for k in ("PAGE_ID",) if not cfg.get(k)] + \
                    ([] if tokens(cfg) else ["ACCESS_TOKEN"])
                if missing:
                    return self.send(200, {"connected": False, "hosted": HOSTED,
                                           "message": "Missing settings: " + ", ".join(missing)})
                rows = accounts(cfg)
                working = [r for r in rows if not r.get("error")]
                return self.send(200, {
                    "connected": bool(working), "hosted": HOSTED, "accounts": rows,
                    "message": "" if working else rows[0]["error"]})
            if url.path in ("/api/campaigns", "/api/adsets", "/api/apps"):
                return self.send(200, {"data": listing(url)})
            if url.path == "/api/run":
                run_id = parse_qs(url.query)["id"][0]
                try:
                    state = load_run(run_id)
                except FileNotFoundError:
                    return self.send(200, {"run_id": safe_id(run_id), "status": "lost",
                                           "error": LOST})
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
        if self.path == "/admin/login" and self.signed_in():
            return self.admin_login()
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
            if self.path.startswith("/api/admin/"):
                if not self.is_admin():
                    return self.send(403, {"error": "Admin sign-in needed"})
                if self.path == "/api/admin/test":
                    return self.send(200, test_token(str(body.get("token", ""))))
                if self.path == "/api/admin/save":
                    admin_save(body)
                    return self.send(200, admin_state())
            if self.path == "/api/settings":
                if HOSTED:
                    return self.send(403, {"error": "Settings are managed on the hosting service"})
                save_config(body)
                return self.send(200, {"saved": True})
            if self.path == "/api/preview":
                return self.send(200, dry_run(body["spec"]))
            if self.path == "/api/launch":
                return self.send(200, start_launch(body["spec"], body.get("run_id"), body.get("state")))
            if self.path == "/api/editor/download":
                return self.send(200, start_download(body))
            if self.path == "/api/editor/creatives":
                cfg = for_account(load_config(), body.get("account"))
                return self.send(200, editor.creatives(
                    make_client(cfg, retries=1), cfg["AD_ACCOUNT_ID"], (body.get("ad_ids") or [])[:1000]))
            if self.path == "/api/editor/audiences":
                cfg = for_account(load_config(), body.get("account"))
                return self.send(200, make_client(cfg, retries=1).get_all(
                    f"act_{cfg['AD_ACCOUNT_ID']}/customaudiences", page_size=500,
                    fields="id,name,subtype,approximate_count_lower_bound"))
            if self.path == "/api/editor/apply":
                return self.send(200, start_edits(body))
            if self.path == "/api/activate":
                state = get_run(body["run_id"], body.get("state"))
                cfg = for_account(load_config(), state["account_id"]) \
                    if state.get("account_id") else load_config()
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
