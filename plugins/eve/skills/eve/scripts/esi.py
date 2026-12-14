#!/usr/bin/env python3
"""Read-only EVE Online (ESI) client for your own characters.

  esi.py login                      add a character (opens your browser)
  esi.py chars                      list the characters you added
  esi.py get PATH... [--char NAME]  read data, e.g. get /characters/{id}/skills --char Ann
  esi.py names ID...                turn type, system, station or character IDs into names
  esi.py logout NAME                revoke access and forget a character

You need your own EVE app: save its client ID in ~/.config/dopamisk/client_id.
Only the Python standard library and `secret-tool` (libsecret) are used.

Safety rules:
  - ESI is only called with GET, so nothing in the game can be changed. The one
    exception is `names`: a fixed POST that looks up public names, without a token.
  - Refresh tokens live in GNOME Keyring. Access tokens are never saved.
  - Tokens are never printed, and are only sent to the two hosts below.
"""

import argparse
import base64
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PORT = 17865
CALLBACK = f"http://localhost:{PORT}/callback"  # Must match the EVE app exactly.

SSO = "https://login.eveonline.com"
ESI = "https://esi.evetech.net"
USER_AGENT = "Dopamisk/0.1"
COMPATIBILITY_DATE = "2026-12-01"  # Pins the ESI version we were written for.
KEYRING_SERVICE = "dopamisk"
LOGIN_TIMEOUT = 300  # seconds
NAMES_KEPT = 7 * 24 * 3600  # seconds; ESI gives no expiry time for names.

SCOPES = """
esi-skills.read_skills.v1 esi-skills.read_skillqueue.v1
esi-clones.read_clones.v1 esi-clones.read_implants.v1
esi-industry.read_character_jobs.v1 esi-industry.read_character_mining.v1
esi-characters.read_blueprints.v1 esi-characters.read_agents_research.v1
esi-planets.manage_planets.v1
esi-markets.read_character_orders.v1 esi-wallet.read_character_wallet.v1
esi-contracts.read_character_contracts.v1 esi-markets.structure_markets.v1
esi-universe.read_structures.v1 esi-search.search_structures.v1
esi-assets.read_assets.v1 esi-characters.read_standings.v1
esi-characters.read_loyalty.v1 esi-fittings.read_fittings.v1
esi-location.read_location.v1 esi-location.read_ship_type.v1
""".split()


def xdg(variable, fallback):
    return Path(os.environ.get(variable) or Path.home() / fallback) / "dopamisk"


CONFIG = xdg("XDG_CONFIG_HOME", ".config")  # client_id, and characters.json. No tokens.
CACHE = xdg("XDG_CACHE_HOME", ".cache")  # ESI answers, kept until ESI says they expire.


# --- Small helpers ----------------------------------------------------------

def die(message):
    sys.exit(f"error: {message}")


def write_private(path, data):
    """Write JSON that only your user can read, replacing the file in one step."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        json.dump(data, file, indent=2)
    temporary.replace(path)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def client_id():
    """The ID of your own EVE app. It isn't secret, but every user needs their own."""
    path = CONFIG / "client_id"
    try:
        value = path.read_text().strip()
    except FileNotFoundError:
        value = ""
    if not value:
        die(f"no client ID in {path}. Register your own app at "
            "https://developers.eveonline.com/applications and save its client ID there")
    return value


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: that could send a token to another host."""

    def redirect_request(self, *args):
        return None


http = urllib.request.build_opener(NoRedirects)


# --- Keyring: the only place refresh tokens are stored ----------------------

def keyring_save(character_id, name, token):
    # The token goes in through stdin, so it never shows up in `ps`.
    subprocess.run(
        ["secret-tool", "store", "--label", f"EVE skill: {name}",
         "service", KEYRING_SERVICE, "character", str(character_id)],
        input=token, text=True, check=True)


def keyring_load(character_id):
    result = subprocess.run(
        ["secret-tool", "lookup", "service", KEYRING_SERVICE, "character", str(character_id)],
        capture_output=True, text=True)
    return result.stdout.strip()


def keyring_delete(character_id):
    subprocess.run(
        ["secret-tool", "clear", "service", KEYRING_SERVICE, "character", str(character_id)],
        check=True)


# --- EVE login (OAuth with PKCE, so there is no client secret) --------------

def sso_post(endpoint, **form):
    request = urllib.request.Request(
        f"{SSO}/v2/oauth/{endpoint}",
        data=urllib.parse.urlencode({**form, "client_id": client_id()}).encode(),
        headers={"User-Agent": USER_AGENT})
    try:
        with http.open(request, timeout=30) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        # Show only EVE's short error code, never the whole reply.
        try:
            reason = json.loads(error.read()).get("error", "unknown")
        except (ValueError, AttributeError):
            reason = "unknown"
        die(f"EVE login server refused the request: HTTP {error.code}, {reason}")
    except urllib.error.URLError as error:
        die(f"cannot reach the EVE login server: {error.reason}")
    return json.loads(body) if body else {}


def read_claims(access_token):
    """Read who the token is for.

    The signature is not checked. The token came straight from EVE over HTTPS,
    and we only use this to learn the character's name and ID.
    """
    payload = access_token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    issuer = claims["iss"].removeprefix("https://").rstrip("/")
    if issuer != "login.eveonline.com" or client_id() not in claims["aud"]:
        die("the token was not issued by EVE for this app")
    scopes = claims.get("scp", [])
    return {
        "id": int(claims["sub"].removeprefix("CHARACTER:EVE:")),
        "name": claims["name"],
        "scopes": [scopes] if isinstance(scopes, str) else scopes,
    }


def wait_for_code(state, open_browser):
    """Listen on localhost until EVE sends the browser back with a code."""
    result = {}

    class Callback(BaseHTTPRequestHandler):
        timeout = 10  # Drop connections that send nothing.

        def do_GET(self):
            url = urllib.parse.urlparse(self.path)
            query = dict(urllib.parse.parse_qsl(url.query))
            # `state` proves this answer belongs to the login we started.
            genuine = url.path == "/callback" and secrets.compare_digest(
                query.get("state", "").encode(), state.encode())
            if genuine:
                result.update(query)
            self.send_response(200 if genuine else 404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab." if genuine else b"Not found.")

        def log_message(self, *args):
            pass  # The default log would print the code.

    try:
        server = HTTPServer(("127.0.0.1", PORT), Callback)  # This computer only.
    except OSError as error:
        die(f"cannot listen on port {PORT}: {error.strerror}")
    with server:
        open_browser()
        server.timeout = 1
        deadline = time.monotonic() + LOGIN_TIMEOUT
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if "code" not in result:
        die(f"login failed: {result.get('error', 'timed out')}")
    return result["code"]


def login(_args):
    if not shutil.which("secret-tool"):
        die("secret-tool is missing; install libsecret")
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    state = secrets.token_urlsafe(24)
    url = f"{SSO}/v2/oauth/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id(), "redirect_uri": CALLBACK,
        "scope": " ".join(SCOPES), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})

    def open_browser():
        print(f"Opening EVE login. If no browser appears, open:\n\n{url}\n")
        webbrowser.open(url)

    code = wait_for_code(state, open_browser)
    tokens = sso_post("token", grant_type="authorization_code", code=code, code_verifier=verifier)
    character = read_claims(tokens["access_token"])
    with characters_locked() as characters:
        keyring_save(character["id"], character["name"], tokens["refresh_token"])
        characters[str(character["id"])] = character
    print(f"Added {character['name']}.")
    missing = sorted(set(SCOPES) - set(character["scopes"]))
    if missing:
        print("EVE did not grant: " + ", ".join(missing))


# --- Characters -------------------------------------------------------------

class characters_locked:
    """Open the character list so two runs can't update it, or a token, at once."""

    def __enter__(self):
        CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = open(CONFIG / "lock", "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.before = read_json(CONFIG / "characters.json", {})
        self.characters = json.loads(json.dumps(self.before))
        return self.characters

    def __exit__(self, error_type, *_):
        if error_type is None and self.characters != self.before:
            write_private(CONFIG / "characters.json", self.characters)
        self.lock.close()


def find(characters, name):
    matches = [c for c in characters.values() if c["name"].lower().startswith(name.lower())]
    # A full name wins, so "Ann" can be chosen even if "Anna" exists.
    matches = [c for c in matches if c["name"].lower() == name.lower()] or matches
    if len(matches) != 1:
        known = ", ".join(c["name"] for c in characters.values()) or "none"
        die(f"{len(matches)} characters match {name!r}. Known: {known}")
    return matches[0]


def chars(_args):
    for character in read_json(CONFIG / "characters.json", {}).values():
        print(f"{character['id']}\t{character['name']}\t{len(character['scopes'])} scopes")


def logout(args):
    with characters_locked() as characters:
        character = find(characters, args.name)
        token = keyring_load(character["id"])
        if token:
            sso_post("revoke", token=token, token_type_hint="refresh_token")
            keyring_delete(character["id"])
        del characters[str(character["id"])]
    print(f"Removed {character['name']}.")


def access_token(character):
    """Trade the refresh token for a short-lived access token."""
    with characters_locked():
        refresh_token = keyring_load(character["id"])
        if not refresh_token:
            die(f"no token in the keyring for {character['name']}; run login again")
        tokens = sso_post("token", grant_type="refresh_token", refresh_token=refresh_token)
        # EVE may replace the refresh token at any time, so keep the newest.
        if tokens.get("refresh_token", refresh_token) != refresh_token:
            keyring_save(character["id"], character["name"], tokens["refresh_token"])
    if read_claims(tokens["access_token"])["id"] != character["id"]:
        die("EVE returned a token for a different character")
    return tokens["access_token"]


# --- Reading data -----------------------------------------------------------

def get(args):
    character = None
    if args.char:
        character = find(read_json(CONFIG / "characters.json", {}), args.char)
    token = None
    answers = {}
    for path in args.paths:
        if "{id}" in path and not character:
            die("{id} needs --char NAME")
        if not path.startswith("/"):
            die(f"a path must start with '/': {path}")
        if character:
            path = path.replace("{id}", str(character["id"]))

        owner = character["id"] if character else "public"
        key = hashlib.sha256(f"{owner} {COMPATIBILITY_DATE} {path}".encode()).hexdigest()
        cached = read_json(CACHE / f"{key}.json", {})
        if cached.get("expires", 0) < time.time():
            if character and not token:
                token = access_token(character)
            cached = fetch(path, token)
            write_private(CACHE / f"{key}.json", cached)
        if cached["pages"] > 1:
            print(f"note: {path} has {cached['pages']} pages; add ?page=N", file=sys.stderr)
        answers[path] = cached["data"]
    print(json.dumps(answers, indent=2, ensure_ascii=False))


def fetch(path, token):
    headers = {"User-Agent": USER_AGENT, "X-Compatibility-Date": COMPATIBILITY_DATE}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    answer, data = send(urllib.request.Request(ESI + path, headers=headers, method="GET"))
    expires = answer.get("Expires")
    return {
        "expires": parsedate_to_datetime(expires).timestamp() if expires else 0,
        "pages": int(answer.get("X-Pages", 1)),
        "data": data,
    }


def send(request):
    """Send one ESI request and return the answer's headers and JSON."""
    path = request.full_url.removeprefix(ESI)
    try:
        with http.open(request, timeout=30) as response:
            return response.headers, json.load(response)
    except urllib.error.HTTPError as error:
        wait = error.headers.get("Retry-After")
        detail = error.read(300).decode(errors="replace")
        die(f"ESI said HTTP {error.code} for {path}: {detail}"
            + (f" (retry in {wait}s)" if wait else ""))
    except urllib.error.URLError as error:
        die(f"cannot reach ESI: {error.reason}")


# --- Names: the only ESI call that isn't a GET ------------------------------

def names(args):
    known = read_json(CACHE / "names.json", {})
    # ESI refuses the whole list if one ID is too big. Those are structures and items.
    wanted = [i for i in dict.fromkeys(args.ids) if i < 2**31]
    skipped = sorted(set(args.ids) - set(wanted))
    if skipped:
        print("note: not looked up (structure or item IDs): " + ", ".join(map(str, skipped)),
              file=sys.stderr)
    stale = [i for i in wanted if known.get(str(i), {}).get("expires", 0) < time.time()]
    for start in range(0, len(stale), 1000):  # ESI takes at most 1000 at a time.
        for entry in fetch_names(stale[start:start + 1000]):
            known[str(entry["id"])] = {"name": entry["name"], "category": entry["category"],
                                       "expires": time.time() + NAMES_KEPT}
    if stale:
        write_private(CACHE / "names.json", known)
    print(json.dumps({i: {key: known[str(i)][key] for key in ("name", "category")}
                      for i in wanted if str(i) in known}, indent=2, ensure_ascii=False))


def fetch_names(ids):
    """The address is fixed, only IDs are sent, and never a token."""
    return send(urllib.request.Request(
        f"{ESI}/universe/names", data=json.dumps(ids).encode(), method="POST",
        headers={"User-Agent": USER_AGENT, "X-Compatibility-Date": COMPATIBILITY_DATE,
                 "Content-Type": "application/json"}))[1]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login").set_defaults(run=login)
    commands.add_parser("chars").set_defaults(run=chars)
    command = commands.add_parser("get")
    command.add_argument("paths", nargs="+", metavar="PATH")
    command.add_argument("--char", metavar="NAME")
    command.set_defaults(run=get)
    command = commands.add_parser("names")
    command.add_argument("ids", nargs="+", type=int, metavar="ID")
    command.set_defaults(run=names)
    command = commands.add_parser("logout")
    command.add_argument("name", metavar="NAME")
    command.set_defaults(run=logout)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
