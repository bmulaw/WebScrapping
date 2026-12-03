"""LOCAL proxies, for lesson 3. You do not need to change (or even read) this file.

A proxy is a server that makes the request FOR you: the website sees the proxy's IP address, not yours.
Here every proxy runs on your laptop, but each one leaves from a DIFFERENT local address (127.0.0.11, 127.0.0.12 ...),
so the local defended shop really sees different IPs. The two ways proxy vendors sell IPs are both here:

1. A LIST of proxies (one IP each), like "datacenter" or "static ISP" proxies:

       pool = ProxyPool(5)
       pool.urls          ->  ["http://127.0.0.1:51001", "http://127.0.0.1:51002", ...]   (exit IPs 127.0.0.11 ... 15)
       requests.get(url, proxies={"http": pool.urls[0], "https": pool.urls[0]})

2. ONE "gateway" address that ROTATES for you, with a login, like residential proxy vendors:

       gateway = pool.gateway(user="student", password="secret")
       gateway  ->  "http://student:secret@127.0.0.1:51010"           a new exit IP for every connection
       sticky   ->  "http://student-session-abc123:secret@127.0.0.1:51010"   the SAME exit IP for session "abc123"

   (Real vendors use the same trick: the session id is written in the user name.)

ProxyPool(5, real_looking=True) (lesson 3): the same proxies, shown like proxies you BUY ("http://203.0.113.24:41207",
France): example IPs reserved for teaching, see SELLER_LIST below. pool.countries, pool.chrome_flags.

pool.kill(2) makes proxy n°2 dead (the connection is refused), to practise removing bad proxies. pool.close() at the end.

Chrome: webdriver.ChromeOptions().add_argument(f"--proxy-server={pool.urls[0]}") ... and, for 127.0.0.1 only,
also add_argument("--proxy-bypass-list=<-loopback>"): Chrome never uses a proxy for localhost unless told to.
"""
import base64
import random
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit


class _ProxyServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


class _Proxy:
    """One forward proxy: listens on 127.0.0.1:<port>, connects to websites FROM `exit_ips` (one picked per connection)."""

    def __init__(self, exit_ips, credentials=None):
        self.exit_ips, self.credentials, self.alive, self.connections = list(exit_ips), credentials, True, 0
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                proxy._serve(self.request)

        self.server = _ProxyServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ----- one client connection -----
    def _serve(self, client):
        client.settimeout(30)
        if not self.alive:
            client.close()                                   # a dead proxy: the connection just closes
            return
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = client.recv(65536)
            if not chunk:
                return
            head += chunk
        header_block, _, rest = head.partition(b"\r\n\r\n")
        lines = header_block.decode("latin-1").split("\r\n")
        method, target, version = lines[0].split(" ", 2)
        headers = [line for line in lines[1:] if line]
        exit_ip = self._pick_exit(headers)
        if exit_ip is None:
            client.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm=\"proxy\"\r\n"
                           b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            client.close()
            return
        self.connections += 1
        try:
            if method == "CONNECT":                          # HTTPS: a tunnel, the proxy cannot read the traffic
                host, port = target.rsplit(":", 1)
                upstream = self._connect(exit_ip, host, int(port))
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
            else:                                            # HTTP: the proxy forwards the request
                url = urlsplit(target)
                upstream = self._connect(exit_ip, url.hostname, url.port or 80)
                path = (url.path or "/") + (f"?{url.query}" if url.query else "")
                kept = [h for h in headers if h.split(":", 1)[0].strip().lower()
                        not in ("proxy-authorization", "proxy-connection", "connection", "keep-alive")]
                request = f"{method} {path} {version}\r\n" + "\r\n".join(kept + ["Connection: close"]) + "\r\n\r\n"
                upstream.sendall(request.encode("latin-1") + rest)
            self._pipe(client, upstream)
        except OSError:
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
        finally:
            client.close()

    def _pick_exit(self, headers):
        if not self.credentials:
            return random.choice(self.exit_ips)
        auth = next((h.split(":", 1)[1].strip() for h in headers if h.lower().startswith("proxy-authorization:")), "")
        try:
            user, password = base64.b64decode(auth.split(" ", 1)[1]).decode().split(":", 1)
        except (IndexError, ValueError):
            return None
        base_user, _, session = user.partition("-session-")
        if (base_user, password) != self.credentials:
            return None
        if session:                                          # sticky: the same session -> the same exit IP
            return self.exit_ips[sum(session.encode()) % len(self.exit_ips)]
        return random.choice(self.exit_ips)                  # rotating: a new exit IP each connection

    @staticmethod
    def _connect(exit_ip, host, port):
        upstream = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        upstream.settimeout(30)
        upstream.bind((exit_ip, 0))                          # <- leave from this IP address
        upstream.connect((socket.gethostbyname(host), port))
        return upstream

    @staticmethod
    def _pipe(a, b):
        sockets = [a, b]
        try:
            while True:
                readable, _, broken = select.select(sockets, [], sockets, 30)
                if broken or not readable:
                    return
                for sock in readable:
                    data = sock.recv(65536)
                    if not data:
                        return
                    (b if sock is a else a).sendall(data)
        finally:
            b.close()


# ---------------------------------------------------------------------------------------------- real_looking=True
# Lesson 3 shows proxies as you BUY them: "http://203.0.113.24:41207", France. These IPs are EXAMPLE addresses,
# reserved for documentation and teaching (RFC 5737: 192.0.2.x, 198.51.100.x, 203.0.113.x), like 555 phone numbers
# in films: they belong to nobody. Behind the scenes:
#   - Python (requests): a connection to one of these IPs goes to 127.0.0.1 instead (same port) -> our local proxy;
#   - Chrome: the flags in pool.chrome_flags do the same;
#   - the defended shop shows and counts the example IP instead of 127.0.0.x (defended_shop.SHOWN_AS).
SELLER_LIST = [("203.0.113.24", "France"), ("198.51.100.61", "Germany"), ("192.0.2.137", "Netherlands"),
               ("203.0.113.88", "United Kingdom"), ("198.51.100.142", "United States"), ("192.0.2.59", "Spain"),
               ("203.0.113.163", "Italy"), ("198.51.100.203", "Belgium")]
GATEWAY_HOST = "gate.proxy-vendor.example"    # a rotating gateway, like residential vendors give
_REDIRECT = {}                                # example IP or host -> 127.0.0.1


def _install_redirect():
    """requests -> urllib3 -> util.connection.create_connection: send the example addresses to 127.0.0.1."""
    import urllib3.util.connection as connection
    if getattr(connection.create_connection, "_lab_redirect", False):
        return
    original = connection.create_connection

    def create_connection(address, *args, **kwargs):
        host, port = address
        return original((_REDIRECT.get(host, host), port), *args, **kwargs)

    create_connection._lab_redirect = True
    connection.create_connection = create_connection


class ProxyPool:
    """`size` local proxies, each with its own exit IP (127.0.0.11, 127.0.0.12 ...). See the top of this file.
    real_looking=True: the proxies look like proxies you buy (example IPs + countries), see SELLER_LIST above."""

    def __init__(self, size=5, first=11, real_looking=False):
        self.exit_ips = [f"127.0.0.{first + i}" for i in range(size)]
        self._proxies = [_Proxy([ip]) for ip in self.exit_ips]
        self._gateways = []
        self.real_looking = real_looking
        if real_looking:
            if size > len(SELLER_LIST):
                raise ValueError(f"real_looking: at most {len(SELLER_LIST)} proxies")
            from .defended_shop import SHOWN_AS, YOUR_IP
            self.public_ips = [ip for ip, _ in SELLER_LIST[:size]]
            self.countries = [country for _, country in SELLER_LIST[:size]]
            SHOWN_AS.update(zip(self.exit_ips, self.public_ips))
            SHOWN_AS["127.0.0.1"] = YOUR_IP
            _REDIRECT.update({ip: "127.0.0.1" for ip in self.public_ips})
            _REDIRECT[GATEWAY_HOST] = "127.0.0.1"
            _install_redirect()
            self.exit_ips = list(self.public_ips)            # what the shop sees
        else:
            self.countries = [""] * size

    @property
    def urls(self):
        if self.real_looking:
            return [f"http://{ip}:{proxy.port}" for ip, proxy in zip(self.public_ips, self._proxies)]
        return [f"http://127.0.0.1:{proxy.port}" for proxy in self._proxies]

    @property
    def chrome_flags(self):
        """Chrome options our LOCAL tests need (not needed with real proxies)."""
        flags = ["--proxy-bypass-list=<-loopback>"]           # Chrome skips proxies for 127.0.0.1 unless told
        if self.real_looking:
            flags.append("--host-resolver-rules=" + ", ".join(f"MAP {ip} 127.0.0.1" for ip in self.public_ips))
        return flags

    def exit_ip(self, index):
        return self.exit_ips[index]

    def gateway(self, user="student", password="secret"):
        """A rotating gateway over the same exit IPs, with a login. Returns its URL (with the login inside)."""
        gateway = _Proxy([p.exit_ips[0] for p in self._proxies], credentials=(user, password))
        self._gateways.append(gateway)
        host = GATEWAY_HOST if self.real_looking else "127.0.0.1"
        return f"http://{user}:{password}@{host}:{gateway.port}"

    def kill(self, index):
        """Proxy n°index stops working (connections are closed at once), like a dead proxy from a cheap list."""
        self._proxies[index].alive = False

    def revive(self, index):
        self._proxies[index].alive = True

    def close(self):
        for proxy in self._proxies + self._gateways:
            proxy.close()
        if self.real_looking:                                # the shop sees 127.0.0.x again
            from .defended_shop import SHOWN_AS
            for local_ip in [p.exit_ips[0] for p in self._proxies] + ["127.0.0.1"]:
                SHOWN_AS.pop(local_ip, None)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
