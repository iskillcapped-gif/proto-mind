"""Bounded, read-only inputs for a single approved automation. No browser profile or cookies."""
from __future__ import annotations

from dataclasses import dataclass, replace
from email import policy
from email.parser import BytesHeaderParser
import hashlib
from html.parser import HTMLParser
import http.client
import imaplib
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import quote, urlsplit, urljoin, unquote_plus
from xml.etree import ElementTree

from proto_mind.automation_schedule import Invalid

MAX_RESPONSE = 2_000_000
MAX_SAMPLE = 24_000
MAX_ITEMS = 300
MAX_SEEN = 1500
PRIVATE_QUERY = re.compile(r"(?i)(?:^|[&;])(?:key|auth|signature|token|access_token|api[_-]?key|password|secret|sig|x-amz-\w+)=")


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clip(text, maximum=MAX_SAMPLE):
    return text if len(text) <= maximum else text[:maximum-3] + "…"


def _host(value):
    if (not isinstance(value, str) or len(value) > 253 or "." not in value
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", value)
            or any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
                   for label in value.split("."))
            or value.lower().endswith((".local", ".localhost", ".internal", ".home", ".arpa"))):
        raise Invalid("host")
    return value.lower()


def web_url(value):
    try:
        url = urlsplit(value)
        if (not value.startswith("https://") or not url.hostname or url.port not in (None, 443)
                or "@" in url.netloc or "\\" in value or url.fragment or len(value) > 2048
                or PRIVATE_QUERY.search(unquote_plus(url.query)) or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
            raise Invalid("url")
        _host(url.hostname)
        return url
    except (ValueError, UnicodeError):
        raise Invalid("url") from None


def validate_source(spec, reader):
    kind, target = spec["source"], spec["target"]
    if kind == "web":
        web_url(target)
    elif kind == "github":
        if not re.fullmatch(r"[a-zA-Z0-9][\w-]{0,38}/[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,99}", target, re.ASCII):
            raise Invalid("repo")
    elif kind == "file":
        if not reader:
            raise Invalid("project")
        try:
            reader._relative(target)
        except ValueError:
            raise Invalid("file") from None
    elif kind == "mail":
        if not re.fullmatch(r"[^@\s\x00-\x1f]{1,128}@[a-zA-Z0-9.-]{1,253}", target):
            raise Invalid("mail")
        _host(spec["host"])
    elif kind not in {"none", "freelancehunt"}:
        raise Invalid("source")


def _public_socket(host, port, timeout):
    # Resolve exactly once. The socket connects to the checked numeric address,
    # while TLS still verifies the original hostname. No environment proxy.
    addresses = socket.getaddrinfo(_host(host), port, type=socket.SOCK_STREAM)
    for family, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if (family not in (socket.AF_INET, socket.AF_INET6) or not ip.is_global or ip.is_multicast
                or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified
                or getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)):
            raise Invalid("host")
    until = time.monotonic() + timeout
    for family, socktype, protocol, _, addr in addresses[:4]:
        remaining = until - time.monotonic()
        if remaining <= 0:
            break
        sock = socket.socket(family, socktype, protocol)
        try:
            sock.settimeout(min(remaining, 6))
            sock.connect(addr)
            sock.settimeout(timeout)
            return sock
        except OSError:
            sock.close()
    raise Invalid("network")


class _PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        with _public_socket(self.host, 443, self.timeout) as sock:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def download(url):
    until = time.monotonic() + 28
    for _ in range(4):
        parsed = web_url(url)
        client = _PublicHTTPS(parsed.hostname, timeout=10, context=ssl.create_default_context())
        try:
            path = quote(parsed.path or "/", safe="/:@%~+,=-_.!$&'()*;")
            if parsed.query:
                path += "?" + quote(parsed.query, safe="/?:@%~+,=-_.!$&'()*;")
            client.request("GET", path, headers={"User-Agent": "Proto-Mind-Automations/1.0",
                                                 "Accept": "text/html, application/json, application/xml, text/plain, */*;q=0.5",
                                                 "Accept-Encoding": "identity"})
            with client.getresponse() as reply:
                if reply.status in {301, 302, 303, 307, 308} and reply.getheader("Location"):
                    url = urljoin(url, reply.getheader("Location"))
                    continue
                if reply.status != 200 or reply.getheader("Content-Encoding", "identity") != "identity":
                    raise Invalid("http")
                data = bytearray()
                while chunk := reply.read1(64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_RESPONSE or time.monotonic() > until:
                        raise Invalid("size")
                kind = reply.headers.get_content_type()
                if not (kind.startswith("text/") or kind.endswith(("xml", "json"))):
                    raise Invalid("content")
                return data.decode(reply.headers.get_content_charset() or "utf-8", errors="replace"), kind, url
        finally:
            client.close()
    raise Invalid("http")


class VisibleText(HTMLParser):
    """Extract inert, comparable text and public links. Never loads subresources."""
    hidden = {"script", "style", "template", "svg", "noscript", "iframe", "head"}
    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.parts = []
        self.skip = []
        self.href = ""
        self.links = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.skip.append(tag)
        if not self.skip and tag == "a" and self.links < 140:
            link = dict(attrs).get("href")
            if link and not link.startswith("#"):
                try:
                    target = urljoin(self.url, link).split("#", 1)[0]
                    web_url(target)
                    self.href = target[:320]
                except ValueError:
                    pass

    def handle_endtag(self, tag):
        if self.skip and tag == self.skip[-1]:
            self.skip.pop()
        if tag == "a" and self.href:
            self.parts.append(self.href)
            self.links += 1
            self.href = ""

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)

    def plain(self, data):
        self.feed(data)
        self.close()
        return " ".join(" ".join(self.parts).split())


@dataclass(frozen=True)
class Sample:
    text: str
    fingerprint: str = ""
    seen: tuple[str, ...] = ()
    empty: bool = False
    more: bool = False
    # End offsets are transient. The first len(ends) IDs in seen correspond
    # one-for-one to these complete entries; older IDs follow them.
    ends: tuple[int, ...] = ()
    deferred: tuple[str, ...] = ()

    def fit_history(self, maximum, old):
        if not self.ends or self.ends[-1] <= maximum:
            return self
        count = sum(end <= maximum for end in self.ends)
        if not count:
            raise Invalid("size")
        return replace(self, text=self.text[:self.ends[count - 1]], ends=self.ends[:count],
                       seen=(self.seen[:count] + tuple(old))[:MAX_SEEN],
                       deferred=self.seen[count:len(self.ends)] + self.deferred, more=True)


def entries(rows, old, *, deferred=()):
    known = set(old)
    fresh = []
    ids = []
    for key, text in rows:
        ref = digest(key)
        if ref in ids:
            continue
        ids.append(ref)
        if ref not in known:
            fresh.append((ref, clip(text, 2500)))
    # Serve a previously started page before newly arrived rows can crowd it out.
    if deferred:
        order = {ref: index for index, ref in enumerate(deferred)}
        fresh.sort(key=lambda item: order.get(item[0], len(order)))
    sent, lines, ends, size = [], [], [], 0
    for ref, line in fresh:
        size += len(line) + (2 if lines else 0)
        if size > MAX_SAMPLE:
            break
        lines.append(line)
        sent.append(ref)
        ends.append(size)
    return Sample("\n\n".join(lines), digest("\n".join(ids)), tuple((sent + list(old))[:MAX_SEEN]),
                  empty=not lines, more=len(sent) < len(fresh), ends=tuple(ends),
                  deferred=tuple(ref for ref, _ in fresh[len(sent):]))


def _feed(data, url, old):
    if re.search(r"<!\s*(?:ENTITY|DOCTYPE)\b", data, re.I):
        raise Invalid("content")
    tree = ElementTree.fromstring(data)
    rows = []
    for node in tree.iter():
        if node.tag.split("}")[-1] not in {"item", "entry"}:
            continue
        parts = {child.tag.split("}")[-1]: child for child in node}
        def field(name):
            return ("".join(parts[name].itertext()) if name in parts else "").strip()
        link = field("link") or (parts["link"].get("href", "") if "link" in parts else "")
        if link:
            try:
                link = urljoin(url, link.split("#")[0])
                web_url(link)
            except ValueError:
                link = ""
        title = field("title")
        summary = VisibleText(url).plain((field("description") or field("summary") or field("content"))[:10_000])
        date = field("pubDate") or field("published") or field("updated")
        if title or summary:
            rows.append((field("id") or field("guid") or link or title + date,
                         "\n".join(filter(None, [title[:350], date[:100], link[:500], summary[:1500]]))))
        if len(rows) >= MAX_ITEMS:
            break
    return entries(rows, old)


def freelancehunt(old, *, deferred=()):
    """Public project summaries only. No account cookies, bids or client profiles."""
    known, rows = set(old), []
    outstanding = set(deferred)
    overlap = False
    root = "https://api.freelancehunt.com/v2/projects"
    for page in range(1, 6 if known else 2):
        url = root if page == 1 else f"{root}?page[number]={page}"
        payload = json.loads(download(url)[0])
        if not isinstance(payload.get("data"), list):
            raise Invalid("content")
        for row in payload["data"][:50]:
            if row.get("type") != "project" or not str(row.get("id", "")).isdigit():
                raise Invalid("content")
            key = str(row["id"])
            ref = digest(key)
            overlap |= ref in known
            outstanding.discard(ref)
            info = row["attributes"]
            link = row["links"]["self"]["web"]
            if web_url(link).hostname != "freelancehunt.com":
                raise Invalid("content")
            budget = info.get("budget") or {}
            skills = ", ".join(str(s["name"]) for s in info.get("skills") or [])
            rows.append((key, f"{info['name'][:220]} · {info.get('published_at', '')}\n{link[:380]}\n"
                         f"{skills[:200]} · {budget.get('amount', '')} {budget.get('currency', '')}\n"
                         f"{str(info.get('description') or '')[:1200]}"))
        if (overlap and not outstanding) or not payload.get("links", {}).get("next"):
            break
    return entries(rows, old, deferred=deferred)


def web_sample(spec, old, *, deferred=()):
    if spec["source"] == "freelancehunt":
        return freelancehunt(old, deferred=deferred)
    if spec["source"] == "github":
        repo = spec["target"]
        data, _, _ = download(f"https://api.github.com/repos/{repo}/commits?per_page=50")
        rows = []
        for commit in json.loads(data)[:50]:
            sha = commit["sha"]
            meta = commit["commit"]
            rows.append((sha, f"{meta['author']['date']} · {meta['author']['name']}\n"
                          f"https://github.com/{repo}/commit/{sha}\n{meta['message'][:1400]}"))
        return entries(rows, old)
    data, kind, url = download(spec["target"])
    if ("xml" in kind and "html" not in kind) or re.search(r"<(?:feed|rss|rdf:RDF)\b", data[:1000], re.I):
        return _feed(data, url, old)
    if "html" in kind:
        data = VisibleText(url).plain(data)
    if kind.endswith("json"):
        data = json.dumps(json.loads(data), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if not data.strip() or "\0" in data:
        raise Invalid("content")
    return Sample(clip(data), digest(data))


class _Inbox(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        with _public_socket(self.host, 993, timeout) as sock:
            return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


def mail_sample(spec, old, password):
    """Read only unread envelope fields. EXAMINE + BODY.PEEK never set the Seen flag."""
    if not password or any(c in password for c in "\n\r\0"):
        raise Invalid("password")
    rows = []
    with _Inbox(spec["host"], 993, ssl_context=ssl.create_default_context(), timeout=12) as box:
        if box.login(spec["target"], password)[0] != "OK" or box.select("INBOX", readonly=True)[0] != "OK":
            raise Invalid("mail_access")
        validity = box.response("UIDVALIDITY")[1][0]
        if not validity or not validity.isdigit():
            raise Invalid("mail_access")
        status, data = box.uid("search", None, "UNSEEN")
        if status != "OK" or not data or not isinstance(data[0], bytes):
            raise Invalid("mail_access")
        known = set(old)
        for uid in reversed(data[0].split()[-MAX_ITEMS:]):
            if not uid.isdigit():
                raise Invalid("mail_access")
            key = (validity + b":" + uid).decode("ascii")
            if digest(key) in known:
                continue
            status, fields = box.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])")
            headers = next((row[1] for row in fields if isinstance(row, tuple)), None)
            if status != "OK" or not headers:
                raise Invalid("mail_access")
            item = BytesHeaderParser(policy=policy.default).parsebytes(headers[:16384])
            rows.append((key, "\n".join(f"{k}: {item.get(k, '')}" for k in ("Date", "From", "Subject"))))
            if len(rows) == 20:
                break
    return entries(rows, old)


def read_source(spec, reader, old, password="", *, deferred=()):
    kind = spec["source"]
    if kind == "none":
        return Sample("")
    if kind == "file":
        item = reader.read_file(spec["target"])
        if item["truncated"]:
            raise Invalid("size")
        return Sample(item["preview"], item["sha256"])
    if kind == "mail":
        return mail_sample(spec, old, password)
    return web_sample(spec, old, deferred=deferred)
