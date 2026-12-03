"""A LOCAL shop that DEFENDS itself against bots, for lessons 2, 3 and 4. You do not need to read it.

We run it ourselves, on http://127.0.0.1:<port>: you can try every technique against it, as hard as you want, and
nobody is harmed. Every defence can be switched on or off, so you meet them one at a time:

    from _tools.defended_shop import DefendedShop
    shop = DefendedShop(rate_limit=(10, 10))        # at most 10 requests per 10 seconds per IP address
    requests.get(shop.url("/products?page=1"), headers=...)
    shop.stats()                                     # what the shop saw: requests, 429, bans, captchas, per IP
    shop.close()

THE DEFENCES (keyword arguments, all optional):

    block_tools=True        403 when the User-Agent is a library default (python-requests, curl, HeadlessChrome ...)
                            or is missing. A DECLARED bot ("compatible; ...bot...") is welcome (and rate limited).
    check_headers=True      403 when the User-Agent claims to be Chrome/Firefox/Safari but the request lacks the
                            headers that browser always sends (Accept with text/html, Accept-Language).
    rate_limit=(10, 10)     at most 10 requests per 10 seconds per IP. Above: 429 + a Retry-After header.
    ban_after=3             after 3 answers 429, the IP is banned for ban_seconds: 403 to everything.
    js_challenge=False      HTML pages need a "clearance" cookie. Without it, the page is a small JavaScript challenge
                            that computes an answer, then reloads. The cookie is tied to the User-Agent.
    detect_automation=False the JavaScript challenge also reports navigator.webdriver: true -> 403.
    captcha_after=None      after N page views from one IP, the next page redirects to /captcha (an image to read).
                            Solved: a "human" cookie valid for human_pages more page views.
    honeypot=True           every listing page has a HIDDEN link (display: none). A human never clicks it; a bot that
                            follows every <a href> does -> its IP is banned. (robots.txt also disallows it.)

PAGES:  /  ·  /products?page=N (20 products per page, 6 pages)  ·  /product/<id>  ·  /robots.txt
        /captcha (an image CAPTCHA)  ·  /newsletter (a form protected by a TOKEN captcha, like reCAPTCHA)
        /api/ip  (which IP address do I come from?)  ·  /api/headers (which headers did I send?)
        /solver/createTask + /solver/getTaskResult: a FAKE 2Captcha (same requests and answers as its API v2)
"""
import base64
import hashlib
import hmac
import json
import math
import random
import secrets
import threading
import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

try:
    from _tools.captcha_image import make_captcha
except ModuleNotFoundError:                      # run directly: python _tools/defended_shop.py
    from captcha_image import make_captcha

TOOL_AGENTS = ("python-requests", "python-urllib", "curl/", "wget", "httpx", "aiohttp", "scrapy", "go-http-client",
               "java/", "okhttp", "libwww-perl", "headlesschrome", "phantomjs")
BROWSER_MARKERS = ("chrome/", "firefox/", "safari/", "edg/")
SITEKEY = "esilv-demo-sitekey"
SOLVER_KEY = "demo-solver-key"
ROBOTS = "User-agent: *\nDisallow: /products/all-prices\nCrawl-delay: 1\n"
# Local address -> the IP the shop shows and counts. Empty by default (the shop sees 127.0.0.x).
# ProxyPool(..., real_looking=True) fills it, so the pretend proxies look like proxies you buy (lesson 3).
SHOWN_AS = {}
ADJECTIVES = ["Retro", "Neon", "Pixel", "Cosmic", "Vintage", "Minimal", "Electric", "Lunar", "Solar", "Urban",
              "Wild", "Arctic"]
NOUNS = ["Mug", "Poster", "Hoodie", "Cap", "Notebook", "Sticker Pack", "Tote Bag", "Keychain", "Lamp", "Socks"]

STYLE = """body{font-family:Arial,sans-serif;max-width:900px;margin:20px auto;padding:0 16px;color:#222}
.product{border:1px solid #ddd;border-radius:6px;padding:10px;margin:8px 0}.price{font-weight:bold;color:#0a6}
.banner{background:#eef;padding:6px 10px;border-radius:4px;font-size:13px}.hp{display:none}
.esilv-captcha{border:1px solid #ccc;border-radius:4px;padding:12px;width:300px;background:#f9f9f9}"""


def _products(count):
    rng = random.Random(42)
    return [{"id": 1000 + i, "name": f"{ADJECTIVES[i % len(ADJECTIVES)]} {NOUNS[(i * 7) % len(NOUNS)]} #{i + 1}",
             "price": round(rng.uniform(4, 60), 2), "stock": rng.choice([0, 1, 3, 8, 15, 40]),
             "rating": round(rng.uniform(2.5, 5), 1)} for i in range(count)]


def _html(title, body):
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{title}</title>"
            f"<style>{STYLE}</style></head><body><p class='banner'>ESILV defended shop (local, for the lab)</p>"
            f"{body}</body></html>")


class _Visitor:
    """What the shop remembers about one IP address."""

    def __init__(self):
        self.times, self.counts = deque(), defaultdict(int)
        self.strikes, self.banned_until, self.pages_seen = 0, 0.0, 0


class DefendedShop:
    def __init__(self, *, block_tools=True, check_headers=True, rate_limit=None, ban_after=None, ban_seconds=60,
                 js_challenge=False, detect_automation=False, captcha_after=None, human_pages=30, honeypot=True,
                 products=120, page_size=20, latency=0.0):
        self.block_tools, self.check_headers = block_tools, check_headers
        self.rate_limit, self.ban_after, self.ban_seconds = rate_limit, ban_after, ban_seconds
        self.js_challenge, self.detect_automation = js_challenge, detect_automation
        self.captcha_after, self.human_pages, self.honeypot = captcha_after, human_pages, honeypot
        self.catalog, self.page_size, self.latency = _products(products), page_size, latency
        self.secret = secrets.token_bytes(16)
        self.visitors = defaultdict(_Visitor)
        self.challenges = {}            # captcha id -> answer
        self.humans = {}                # human cookie -> page views left
        self.tokens = set()             # valid tokens of the token captcha (from the widget or the solver)
        self.tasks = {}                 # solver task id -> (ready_at, token)
        self.nonces = set()             # JavaScript challenges sent and not used yet (each one works ONCE)
        self.log = []                   # (time, ip, method, path, status)
        self.lock = threading.Lock()
        shop = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                shop._handle(self, "GET")

            def do_POST(self):
                shop._handle(self, "POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *args: None
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    # ------------------------------------------------------------------ for the lessons and checks
    def url(self, path="/"):
        return f"http://127.0.0.1:{self.port}{path}"

    def stats(self):
        """Per IP: requests, statuses, banned or not, captchas. Plus the totals."""
        with self.lock:
            now = time.time()
            ips = {ip: {"requests": sum(v.counts.values()), **{str(k): n for k, n in sorted(v.counts.items())},
                        "banned": v.banned_until > now, "pages_seen": v.pages_seen}
                   for ip, v in self.visitors.items()}
        return {"ips": ips, "total": sum(ip["requests"] for ip in ips.values())}

    def reset(self):
        """Forget every visitor (bans, counters, cookies stay valid)."""
        with self.lock:
            self.visitors.clear()
            self.log.clear()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ the request handler
    def _handle(self, handler, method):
        if self.latency:
            time.sleep(self.latency)
        parts = urlsplit(handler.path)
        path, query = parts.path, parse_qs(parts.query)
        ip = SHOWN_AS.get(handler.client_address[0], handler.client_address[0])    # see SHOWN_AS
        headers = {k.lower(): v for k, v in handler.headers.items()}
        cookies = {k: m.value for k, m in SimpleCookie(headers.get("cookie", "")).items()}
        body = handler.rfile.read(int(headers.get("content-length") or 0)) if method == "POST" else b""
        answer = self._decide(method, path, query, ip, headers, cookies, body)
        status, content_type, payload, extra = answer
        with self.lock:
            self.visitors[ip].counts[status] += 1
            self.log.append((time.time(), ip, method, path, status))
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(payload)))
        handler.send_header("Cache-Control", "no-store")
        for name, value in extra:
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(payload)

    def _decide(self, method, path, query, ip, headers, cookies, body):
        now = time.time()
        visitor = self.visitors[ip]
        ua = headers.get("user-agent", "")
        is_html = not path.startswith(("/api/", "/solver/", "/captcha.png", "/robots.txt", "/widget/"))

        if path == "/robots.txt":
            return self._text(ROBOTS)
        if path == "/favicon.ico":                            # Chrome asks for it by itself: not a visit
            return 204, "image/x-icon", b"", []
        if path.startswith("/solver/"):                       # the fake solving service is another "company"
            return self._solver(path, body)

        # 1. banned IP
        if visitor.banned_until > now:
            return self._page(403, "Banned", f"<h1>403 · Your IP {ip} is banned</h1>"
                              f"<p>Too many requests. Try again in {math.ceil(visitor.banned_until - now)} s.</p>")
        # 2. User-Agent of a tool, or no User-Agent
        if self.block_tools and (not ua or any(tool in ua.lower() for tool in TOOL_AGENTS)):
            return self._page(403, "Blocked", f"<h1>403 · Automated tool detected</h1><p>User-Agent: {ua or '(none)'}</p>")
        # 3. a "browser" without the headers every browser sends
        if (self.check_headers and is_html and any(m in ua.lower() for m in BROWSER_MARKERS)
                and "compatible;" not in ua and ("accept-language" not in headers
                                                 or "text/html" not in headers.get("accept", ""))):
            return self._page(403, "Blocked", "<h1>403 · Suspicious request</h1>"
                              "<p>Your User-Agent says you are a browser, but your headers say you are not.</p>")
        # 4. rate limit, then ban
        if self.rate_limit:
            limit, window = self.rate_limit
            with self.lock:
                while visitor.times and visitor.times[0] <= now - window:
                    visitor.times.popleft()
                if len(visitor.times) >= limit:
                    visitor.strikes += 1
                    if self.ban_after and visitor.strikes >= self.ban_after:
                        visitor.banned_until, visitor.strikes = now + self.ban_seconds, 0
                    retry = max(1, math.ceil(visitor.times[0] + window - now))
                    return self._page(429, "Too many requests", f"<h1>429 · Too many requests</h1>"
                                      f"<p>Slow down: {limit} requests per {window} s.</p>",
                                      [("Retry-After", str(retry))])
                visitor.times.append(now)
        # 5. honeypot: only a bot follows a hidden link
        if self.honeypot and path == "/products/all-prices":
            visitor.banned_until = now + self.ban_seconds
            return self._page(403, "Banned", "<h1>403 · Bot trap</h1><p>You followed a link no human can see.</p>")

        if path == "/api/ip":
            return self._json({"ip": ip})
        if path == "/api/headers":
            return self._json({"headers": dict(headers)})
        if path == "/captcha.png":
            return self._captcha_png(query)
        if path == "/widget/check" and method == "POST":
            return self._widget_check(body)
        if path == "/captcha":
            return self._captcha_page(method, query, body)

        # 6. JavaScript challenge (+ automation detection)
        extra = []
        if self.js_challenge and is_html:
            expected = self._clearance(ua)
            if cookies.get("clearance") != expected:
                proof = cookies.get("js_proof", "")
                nonce = cookies.get("js_nonce", "")
                with self.lock:
                    fresh = nonce in self.nonces
                    self.nonces.discard(nonce)
                if fresh and proof.split(":")[0] == str(int(nonce) * 7 + 13):
                    if self.detect_automation and proof.split(":")[1:] != ["0"]:
                        return self._page(403, "Blocked", "<h1>403 · Automated browser detected</h1>"
                                          "<p>navigator.webdriver is true.</p>")
                    extra.append(("Set-Cookie", f"clearance={expected}; Path=/; HttpOnly"))
                else:
                    return self._challenge_page()
        # 7. CAPTCHA after too many pages
        if is_html and self.captcha_after is not None and path.startswith("/product"):
            human = cookies.get("human")
            with self.lock:
                left = self.humans.get(human, 0)
                if left > 0:
                    self.humans[human] = left - 1
                else:
                    visitor.pages_seen += 1
                    if visitor.pages_seen > self.captcha_after:
                        target = path + ("?" + "&".join(f"{k}={v[0]}" for k, v in query.items()) if query else "")
                        return 302, "text/html", b"", [("Location", "/captcha?next=" + quote(target, safe=""))] + extra
        elif is_html:
            visitor.pages_seen += 1

        status, content_type, payload, more = self._content(method, path, query, body)
        return status, content_type, payload, more + extra

    # ------------------------------------------------------------------ the shop itself
    def _content(self, method, path, query, body):
        if path == "/":
            return self._page(200, "ESILV defended shop", "<h1>ESILV defended shop</h1>"
                              "<p><a href='/products?page=1'>All products</a> · <a href='/newsletter'>Newsletter</a></p>")
        if path == "/products":
            return self._listing(query)
        if path.startswith("/product/"):
            product = next((p for p in self.catalog if str(p["id"]) == path.rsplit("/", 1)[-1]), None)
            if not product:
                return self._page(404, "Not found", "<h1>404 · No such product</h1>")
            return self._page(200, product["name"], f"<h1 class='name'>{product['name']}</h1>"
                              f"<p class='price' data-price='{product['price']}'>€ {product['price']:.2f}</p>"
                              f"<p class='stock' data-stock='{product['stock']}'>{product['stock']} in stock</p>"
                              f"<p class='rating'>{product['rating']} / 5</p>")
        if path == "/newsletter":
            return self._newsletter(method, body)
        return self._page(404, "Not found", "<h1>404 · Not found</h1>")

    def _listing(self, query):
        try:
            page = max(1, int((query.get("page") or ["1"])[0]))
        except ValueError:
            page = 1
        pages = math.ceil(len(self.catalog) / self.page_size)
        items = self.catalog[(page - 1) * self.page_size: page * self.page_size]
        cards = "".join(f"<div class='product' data-id='{p['id']}'><h3 class='name'>{p['name']}</h3>"
                        f"<span class='price' data-price='{p['price']}'>€ {p['price']:.2f}</span> · "
                        f"<a class='details' href='/product/{p['id']}'>details</a></div>" for p in items)
        trap = "<a class='hp' href='/products/all-prices'>all prices</a>" if self.honeypot else ""
        nav = f"<a class='next' href='/products?page={page + 1}'>Next page</a>" if page < pages else ""
        return self._page(200, f"Products · page {page}", f"<h1>Products · page {page} / {pages}</h1>{trap}"
                          f"<div id='list'>{cards}</div><p>{nav}</p>")

    def _challenge_page(self):
        nonce = str(random.randint(10 ** 8, 10 ** 9))
        with self.lock:
            self.nonces.add(nonce)
        script = (f"document.cookie='js_nonce={nonce}; path=/';"
                  f"document.cookie='js_proof='+({nonce}*7+13)+':'+(navigator.webdriver?1:0)+'; path=/';"
                  "setTimeout(function(){location.reload()},300);")
        return self._page(503, "Just a moment...", "<h1>Checking your browser ...</h1>"
                          f"<p class='challenge'>This page needs JavaScript.</p><script>{script}</script>")

    def _clearance(self, ua):
        return hmac.new(self.secret, ua.encode(), hashlib.sha256).hexdigest()[:24]

    # ------------------------------------------------------------------ image CAPTCHA
    def _new_challenge(self):
        challenge_id = secrets.token_hex(6)
        text, png = make_captcha()
        with self.lock:
            self.challenges[challenge_id] = (text, png)
        return challenge_id

    def _captcha_png(self, query):
        found = self.challenges.get((query.get("id") or [""])[0])
        if not found:
            return 404, "text/plain", b"no such captcha", []
        return 200, "image/png", found[1], []

    def _captcha_page(self, method, query, body, error=""):
        if method == "POST":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            with self.lock:
                expected = self.challenges.pop(form.get("id", ""), (None,))[0]
            if expected and form.get("answer", "").strip().upper() == expected:
                token = secrets.token_hex(12)
                with self.lock:
                    self.humans[token] = self.human_pages
                return 303, "text/html", b"", [("Location", form.get("next") or "/"),
                                               ("Set-Cookie", f"human={token}; Path=/")]
            error = "<p class='error'>Wrong answer, try again.</p>"
            query = {"next": [form.get("next", "/")]}
        challenge_id = self._new_challenge()
        target = (query.get("next") or ["/"])[0]
        return self._page(200, "Are you a human?", f"<h1>Are you a human?</h1>{error}"
                          f"<form method='post' action='/captcha'><img id='captcha-image' src='/captcha.png?id={challenge_id}'"
                          f" width='260' height='80' alt='captcha'><br><input type='hidden' name='id' value='{challenge_id}'>"
                          f"<input type='hidden' name='next' value='{target}'>"
                          f"<input id='captcha-answer' name='answer' autocomplete='off' placeholder='Type the characters'>"
                          f" <button id='captcha-submit' type='submit'>Verify</button></form>")

    # ------------------------------------------------------------------ TOKEN captcha (like reCAPTCHA) + solver
    def _newsletter(self, method, body):
        if method == "POST":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            token = form.get("captcha-response", "")
            with self.lock:
                good = token in self.tokens
                self.tokens.discard(token)
            if good:
                return self._page(200, "Subscribed", f"<h1 class='ok'>Subscribed: {form.get('email', '')}</h1>")
            return self._page(403, "Captcha failed", "<h1 class='fail'>Captcha failed: no valid token</h1>")
        widget = ("<div class='esilv-captcha' data-sitekey='" + SITEKEY + "'><label><input type='checkbox' id='robot-check'>"
                  " I'm not a robot</label><p class='widget-status'></p></div>"
                  "<textarea id='captcha-response' name='captcha-response' style='display:none'></textarea>")
        script = """
let moves = 0; const start = Date.now();
document.addEventListener('mousemove', () => moves++);
document.getElementById('robot-check').addEventListener('change', async () => {
  const answer = await fetch('/widget/check', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({moves, ms: Date.now() - start, webdriver: !!navigator.webdriver})}).then(r => r.json());
  document.querySelector('.widget-status').textContent = answer.token ? 'Verified' : 'Suspicious: ' + answer.reason;
  if (answer.token) document.getElementById('captcha-response').value = answer.token;
});"""
        return self._page(200, "Newsletter", "<h1>Newsletter</h1><form method='post' action='/newsletter'>"
                          "<input name='email' id='email' placeholder='you@example.com'> " + widget +
                          "<br><button id='subscribe' type='submit'>Subscribe</button></form><script>" + script + "</script>")

    def _widget_check(self, body):
        data = json.loads(body or b"{}")
        reasons = []
        if data.get("webdriver"):
            reasons.append("automated browser")
        if data.get("moves", 0) < 5:
            reasons.append("no mouse movement")
        if data.get("ms", 0) < 2000:
            reasons.append("too fast")
        if reasons:
            return self._json({"token": None, "reason": ", ".join(reasons)})
        return self._json({"token": self._new_token()})

    def _new_token(self):
        token = "03A" + base64.urlsafe_b64encode(secrets.token_bytes(30)).decode()
        with self.lock:
            self.tokens.add(token)
        return token

    def _solver(self, path, body):
        """A FAKE 2Captcha: same requests and answers as https://api.2captcha.com (API v2), ready after 2.5 s."""
        data = json.loads(body or b"{}")
        if data.get("clientKey") != SOLVER_KEY:
            return self._json({"errorId": 1, "errorCode": "ERROR_KEY_DOES_NOT_EXIST"})
        if path == "/solver/createTask":
            task = data.get("task", {})
            if task.get("websiteKey") != SITEKEY:
                return self._json({"errorId": 1, "errorCode": "ERROR_RECAPTCHA_INVALID_SITEKEY"})
            task_id = random.randint(10 ** 9, 10 ** 10)
            self.tasks[task_id] = (time.time() + 2.5, None)          # a real service needs ~10-40 s
            return self._json({"errorId": 0, "taskId": task_id})
        if path == "/solver/getTaskResult":
            ready_at, token = self.tasks.get(data.get("taskId"), (None, None))
            if ready_at is None:
                return self._json({"errorId": 1, "errorCode": "ERROR_NO_SUCH_CAPCHA_ID"})
            if time.time() < ready_at:
                return self._json({"errorId": 0, "status": "processing"})
            if token is None:
                token = self._new_token()
                self.tasks[data["taskId"]] = (ready_at, token)
            return self._json({"errorId": 0, "status": "ready", "solution": {"gRecaptchaResponse": token, "token": token},
                               "cost": "0.00299"})
        return self._json({"errorId": 1, "errorCode": "ERROR_UNKNOWN_METHOD"})

    # ------------------------------------------------------------------ answers
    @staticmethod
    def _page(status, title, body, extra=None):
        return status, "text/html; charset=utf-8", _html(title, body).encode("utf-8"), list(extra or [])

    @staticmethod
    def _json(data, status=200):
        return status, "application/json", json.dumps(data).encode("utf-8"), []

    @staticmethod
    def _text(text):
        return 200, "text/plain; charset=utf-8", text.encode("utf-8"), []


# ---------------------------------------------------------------------------------------------- FakeWebsite
YOUR_IP = "192.0.2.10"     # an EXAMPLE IP (RFC 5737, reserved for teaching): how a FakeWebsite shows YOUR laptop


class FakeWebsite(DefendedShop):
    """The same shop, with a name that says what it is (lessons 2 and 3):

        website = FakeWebsite(rate_limit=(5, 5))

    It shows your laptop as YOUR_IP (192.0.2.10), a normal-looking IP, instead of 127.0.0.1."""

    def __init__(self, **defences):
        super().__init__(**defences)
        SHOWN_AS.setdefault("127.0.0.1", YOUR_IP)


if __name__ == "__main__":
    import webbrowser
    with DefendedShop(rate_limit=(20, 10), ban_after=3, captcha_after=5) as shop:
        print("Defended shop running at", shop.url("/"), "(Ctrl+C to stop)")
        webbrowser.open(shop.url("/"))
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
