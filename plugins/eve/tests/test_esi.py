"""Test esi.py with fake EVE logins and a fake keyring, but a real localhost callback.

  python3 test_esi.py [/path/to/esi.py]

Makes one real, public ESI call (/status). Never touches your own config, cache or keyring.
"""
import base64, contextlib, hashlib, importlib.util, io, json, os, stat, sys, tempfile, threading
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

folder = tempfile.TemporaryDirectory()
tmp = folder.name
os.environ["XDG_CONFIG_HOME"] = tmp + "/config"
os.environ["XDG_CACHE_HOME"] = tmp + "/cache"
sys.dont_write_bytecode = True
script = sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent.parent / "skills/eve/scripts/esi.py"
spec = importlib.util.spec_from_file_location("esi", script)
esi = importlib.util.module_from_spec(spec); spec.loader.exec_module(esi)

ring, calls, rotation = {}, [], [0]
esi.keyring_save = lambda i, n, t: ring.__setitem__(str(i), t)
esi.keyring_load = lambda i: ring.get(str(i), "")
esi.keyring_delete = lambda i: ring.pop(str(i))
esi.shutil.which = lambda program: "/usr/bin/" + program

def jwt(iss="https://login.eveonline.com", aud="test-client"):
    c = {"iss": iss, "aud": [aud, "EVE Online"], "sub": "CHARACTER:EVE:42", "name": "Test Pilot", "scp": esi.SCOPES[:-1]}
    return "h." + base64.urlsafe_b64encode(json.dumps(c).encode()).decode().rstrip("=") + ".s"

def fake_post(endpoint, **form):
    calls.append((endpoint, form)); rotation[0] += 1
    return {"access_token": jwt(), "refresh_token": f"SECRET-{rotation[0]}"} if endpoint == "token" else {}
real_post, esi.sso_post = esi.sso_post, fake_post

statuses, browsers = [], []
def fake_browser(url):
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))
    calls.append(("authorize", q))
    def hit(path):
        try: statuses.append(urllib.request.urlopen(f"http://localhost:{esi.PORT}{path}").status)
        except urllib.error.HTTPError as e: statuses.append(e.code)
    def go():
        hit("/favicon.ico"); hit("/callback?code=evil&state=wrong"); hit(f"/callback?code=good&state={q['state']}")
    browsers.append(threading.Thread(target=go)); browsers[-1].start()
esi.webbrowser.open = fake_browser

class FakeHttp:
    """Records each request and answers with `body`."""
    def __init__(self, body): self.body, self.sent = body, []
    def open(self, request, timeout):
        self.sent.append(request)
        answer = io.BytesIO(json.dumps(self.body).encode()); answer.headers = {}
        return answer

@contextlib.contextmanager
def fake_http(body):
    real, esi.http = esi.http, FakeHttp(body)
    try: yield esi.http.sent
    finally: esi.http = real

def run(*argv):
    out, err = io.StringIO(), io.StringIO(); sys.argv = ["esi.py", *argv]; code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try: esi.main()
        except SystemExit as e: code = e.code
    output = out.getvalue() + err.getvalue() + str(code)
    assert "SECRET" not in output and jwt() not in output, "token leaked!"
    return output

def check(label, ok): print(("PASS " if ok else "FAIL ") + label); assert ok

# The client ID
out = run("login")
check("login without a client ID explains what to do", "no client ID in" in out and "developers.eveonline.com" in out)
check("nothing was sent without a client ID", not calls)
esi.CONFIG.mkdir(parents=True, exist_ok=True)
(esi.CONFIG / "client_id").write_text("\n")
check("an empty client ID file is refused", "no client ID in" in run("login") and not calls)
(esi.CONFIG / "client_id").write_text("test-client\n")

# Login
out = run("login")
browsers[0].join()
check("login adds the character", "Added Test Pilot" in out)
check("the client ID comes from the file", calls[0][1]["client_id"] == "test-client")
check("wrong state and stray paths rejected", statuses == [404, 404, 200])
check("only the genuine code is used", calls[1][1]["code"] == "good")
ch = base64.urlsafe_b64encode(hashlib.sha256(calls[1][1]["code_verifier"].encode()).digest()).decode().rstrip("=")
check("PKCE challenge matches verifier", ch == calls[0][1]["code_challenge"])
check("missing scope reported", "did not grant: esi-location.read_ship_type.v1" in out)
f = esi.CONFIG / "characters.json"
check("character file is 0600 and has no token", stat.S_IMODE(f.stat().st_mode) == 0o600 and "SECRET" not in f.read_text())
check("chars lists it", "Test Pilot" in run("chars"))
with fake_http({}) as sent:
    real_post("token", grant_type="refresh_token")
form = dict(urllib.parse.parse_qsl(sent[0].data.decode()))
check("the login server gets the client ID and no secret", form == {"grant_type": "refresh_token", "client_id": "test-client"})
for label, token in (("issuer", jwt(iss="https://evil.example")), ("app", jwt(aud="other-client"))):
    try: esi.read_claims(token); refused = False
    except SystemExit: refused = True
    check(f"a token from another {label} is refused", refused)

# Reading data
fetched = []
def fake_fetch(path, token): fetched.append((path, token)); return {"expires": 9e12, "pages": 3, "data": {"sp": 1}}
real_fetch, esi.fetch = esi.fetch, fake_fetch
out = run("get", "/characters/{id}/skills", "--char", "test")
check("{id} is filled in, pages noted", fetched[0][0] == "/characters/42/skills" and "3 pages" in out)
check("rotated refresh token is saved", ring["42"] == "SECRET-2")
run("get", "/characters/{id}/skills", "--char", "test")
check("second read comes from the cache", len(fetched) == 1)
check("bad host trick refused", "must start with" in run("get", "https://evil.example/x"))
check("unknown character refused", "0 characters match" in run("get", "/x", "--char", "nobody"))
esi.fetch = real_fetch
check("path can't change the host", urllib.parse.urlparse(esi.ESI + "/@evil.example/x").hostname == "esi.evetech.net")
with fake_http({}) as sent:
    esi.fetch("/x", "token")
check("reading uses GET", sent[0].method == "GET" and sent[0].data is None)
crew = {str(i): {"id": i, "name": n} for i, n in enumerate(("Ann", "Anna", "Bo", "Cy"))}
check("four characters: a full name beats a prefix", esi.find(crew, "ann")["name"] == "Ann" and esi.find(crew, "b")["name"] == "Bo")

# Names
with fake_http([{"id": 34, "name": "Tritanium", "category": "inventory_type"}]) as sent:
    out = run("names", "34", "34", "1000000000001")
    check("names are looked up", "Tritanium" in out)
    check("IDs that ESI refuses are left out", "not looked up" in out and json.loads(sent[0].data) == [34])
    check("names go to one fixed address", (sent[0].method, sent[0].full_url) == ("POST", "https://esi.evetech.net/universe/names"))
    check("names are sent without a token", not sent[0].has_header("Authorization"))
    run("names", "34")
    check("names come from the cache next time", len(sent) == 1)

# Logout
check("logout revokes and forgets", "Removed" in run("logout", "Test") and calls[-1][0] == "revoke" and not ring)
check("real public ESI call works", "players" in run("get", "/status"))
check("no file holds a token", not any("SECRET" in p.read_text() for p in Path(tmp).rglob("*") if p.is_file()))
folder.cleanup()
