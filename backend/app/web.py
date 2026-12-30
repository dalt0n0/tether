"""The agent's way onto the web: reading pages and searching.

Pages: every address, every redirect and the address actually connected to must be public, unless the engineer
approved that one internal URL. Searches go to the engine an admin set up (SearXNG or Brave), so they work the same
with every model provider.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urldefrag

import httpx

from . import attachments, db
from .security import decrypt
from .settings import settings

MAX_PAGE = 3_000_000  # bytes read of a web page
MAX_PDF = 15_000_000
KEEP = 900  # seconds a page is kept, so that reading its next part doesn't fetch it again
AGENT = "Mozilla/5.0 (compatible; Tether/1.0)"
# Vendor documentation: nobody but Microsoft sees what is asked for there, so the agent may open it unprompted.
DOCS = {"learn.microsoft.com", "support.microsoft.com", "msrc.microsoft.com"}
ENGINES = {"model": "The model provider's own search", "searxng": "SearXNG", "brave": "Brave Search"}

_pages: dict[str, tuple[float, int, str]] = {}


class WebError(RuntimeError):
    """Something the model (and the engineer) should read as it is."""


# ------------------------------------------------------------------- addresses ----
def ip_internal(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global  # private, loopback, link-local (cloud metadata), CGNAT, reserved...


def where(url: str) -> str:
    """"public" if the URL is http(s) and every address its host resolves to is public, "unknown" if there is no such
    host, else "internal". Looks the name up, so call it in a thread from async code."""
    try:
        u = httpx.URL(url)  # read as the client that will open it reads it
        if u.scheme not in ("http", "https") or not u.host:
            return "unknown"
        if "." not in u.host and ":" not in u.host:
            return "internal"
        found = socket.getaddrinfo(u.host, None)
        return "internal" if not found or any(ip_internal(info[4][0]) for info in found) else "public"
    except (httpx.InvalidURL, socket.gaierror, UnicodeError):
        return "unknown"
    except Exception:
        return "internal"


def is_private(url: str) -> bool:
    return where(url) != "public"


def needs_lookup(url: str) -> bool:
    """False for an IP address or a bare name: nobody outside learns anything from those."""
    host = host_of(url)
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        return "." in host


def host_of(url: str) -> str:
    try:
        return httpx.URL(url).host.lower()
    except Exception:
        return ""


def urls_in(text: str) -> set[str]:
    """The web addresses written in a text, as same_url() compares them."""
    return {same_url(u.rstrip(".,;:!?*_")) for u in re.findall(r"https?://[^\s<>\"'`|\\^{}\[\]()]+(?:\([^\s<>()]*\)[^\s<>\"'()]*)*", text or "")}


def same_url(url: str) -> str:
    return urldefrag(str(url).strip())[0].rstrip("/")


# ----------------------------------------------------------------------- pages ----
class _Text(HTMLParser):
    """The readable text of a page. Menus, scripts and footers are left out, and if the page marks its main part, only
    that is kept."""
    SKIP = {"script", "style", "noscript", "svg", "template", "nav", "footer", "iframe", "button", "select"}
    LINE = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "main", "table", "ul",
            "ol", "dl", "dt", "dd", "blockquote", "pre", "header", "aside", "figure", "hr"}
    VOID = {"br", "hr", "img", "input", "meta", "link", "source", "wbr", "area", "base", "col", "embed", "track"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.body, self.main, self.all = "", [], [], []
        self.skip = self.in_main = self.pre = 0
        self.head = False

    def _put(self, s: str) -> None:
        self.all.append(s)
        if not self.skip:
            self.body.append(s)
            if self.in_main:
                self.main.append(s)

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.title:
            self.head = True
        elif tag in self.SKIP:
            self.skip += 1
        elif tag == "main":
            self.in_main += 1
        elif tag == "pre":
            self.pre += 1
        if tag in self.LINE:
            self._put("\n- " if tag == "li" else "\n")
        elif tag in ("td", "th"):
            self._put(" | ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.head = False
        elif tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "main":
            self.in_main = max(0, self.in_main - 1)
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
        if tag in self.LINE and tag not in self.VOID and tag != "li":
            self._put("\n")

    def handle_data(self, data):
        if self.head:
            self.title += data
        elif self.lasttag not in ("script", "style") or not self.skip:
            self._put(data if self.pre else re.sub(r"\s+", " ", data))


def html_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    p.close()

    def tidy(parts: list[str]) -> str:
        lines = [ln.rstrip() if ln.startswith("    ") else re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in "".join(parts).split("\n")]
        return re.sub(r"\n{3,}", "\n\n", "\n".join("" if ln in ("-", "|") else ln for ln in lines)).strip()
    main, body = tidy(p.main), tidy(p.body)
    text = main if len(main) > 200 else body
    if len(text) < 200:  # a menu tag that never closed can swallow the page
        whole = tidy(p.all)
        text = whole if len(whole) > 5 * max(len(text), 1) else text
    title = " ".join(p.title.split())
    return f"{title}\n\n{text}".strip() if title and not text.startswith(title) else text


def _readable(ctype: str, body: bytes, encoding: str, cut: bool) -> str:
    if "pdf" in ctype or body[:5] == b"%PDF-":
        if cut:
            raise WebError(f"This PDF is larger than {MAX_PDF // 1_000_000} MB, so it wasn't read.")
        try:
            return attachments.pdf_text(body)
        except attachments.AttachmentError as e:
            raise WebError(str(e))
    if b"\0" in body[:2000] and "utf-16" not in encoding.lower():
        raise WebError(f"This address is a file ({ctype.split(';')[0] or 'unknown type'}), not a page that can be read as text.")
    text = body.decode(encoding, "replace")
    if "html" in ctype or (not ctype and text.lstrip()[:9].lower().startswith(("<!doctype", "<html"))):
        return html_text(text)
    return text


async def fetch(url: str, allow_internal: bool = False) -> tuple[int, str]:
    """GET a page and return its status and readable text. Redirects are followed by hand: every hop, and the address
    actually connected to, must be public unless the engineer approved an internal URL (so a public page can't bounce
    the agent into the LAN, and DNS rebinding can't either)."""
    first = url
    if not allow_internal and (kept := _pages.get(first)) and kept[0] > time.time() - KEEP:
        return kept[1], kept[2]
    approved = allow_internal
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers={"User-Agent": AGENT}) as c:
        for _ in range(6):
            if not allow_internal and await asyncio.to_thread(is_private, url):
                raise PermissionError(f"Blocked: {url} is inside your network or can't be found. If it is an internal "
                                      "address, call fetch_url with it directly so the engineer can approve it.")
            async with c.stream("GET", url) as r:
                peer = r.extensions.get("network_stream")
                addr = peer.get_extra_info("server_addr") if peer else None
                if not allow_internal and addr and ip_internal(addr[0]):
                    raise PermissionError(f"Blocked: {url} resolved to an internal address.")
                if r.is_redirect and "location" in r.headers:
                    url = str(r.url.join(r.headers["location"]))
                    allow_internal = False  # approval covered the original URL only
                    continue
                ctype = r.headers.get("content-type", "").lower()
                limit = MAX_PDF if "pdf" in ctype else MAX_PAGE
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > limit:
                        break
                try:
                    "".encode(r.encoding or "utf-8")
                    encoding = r.encoding or "utf-8"
                except LookupError:
                    encoding = "utf-8"
                text = await asyncio.to_thread(_readable, ctype, bytes(body), encoding, len(body) > limit)
                if url != first:
                    text = f"[Redirected to {url}]\n{text}"
                if not approved and r.status_code < 400:
                    for old in sorted(_pages, key=lambda k: _pages[k][0])[:max(0, len(_pages) - 15)]:
                        _pages.pop(old, None)
                    _pages[first] = (time.time(), r.status_code, text)
                return r.status_code, text
        raise PermissionError("Too many redirects.")


def part(text: str, start: int, size: int) -> str:
    """One part of a long page, cut at a line, and where the next one begins."""
    start = min(max(0, start), len(text))
    end = min(len(text), start + size)
    if end < len(text) and (nl := text.rfind("\n", start + size // 2, end)) > 0:
        end = nl
    more = f"\n[Characters {start:,} to {end:,} of {len(text):,}. For more, call fetch_url again with start={end}.]" if end < len(text) else ""
    return text[start:end] + more


# ---------------------------------------------------------------------- search ----
def config() -> dict:
    """The search engine as an admin sees it. The key itself is never sent out."""
    s = db.get_setting("search") or {}
    engine = s.get("engine") or ("searxng" if settings.searxng_url else "model")
    return {"engine": engine, "searxng_url": s.get("searxng_url") or settings.searxng_url, "has_key": bool(s.get("brave_key_enc"))}


def engine() -> str | None:
    """Tether's own search engine, or None when searching is left to the model provider."""
    c = config()
    if (c["engine"] == "searxng" and c["searxng_url"]) or (c["engine"] == "brave" and c["has_key"]):
        return c["engine"]
    return None


async def search(query: str, n: int = 8) -> list[dict]:
    """Title, address and extract of the best matches."""
    which = engine()
    if not which:
        raise WebError("No search engine is set up.")
    name = ENGINES[which]
    try:
        async with httpx.AsyncClient(timeout=25) as c:
            if which == "searxng":
                r = await c.get(config()["searxng_url"].rstrip("/") + "/search", params={"q": query, "format": "json"})
                rows, text = "results", "content"
            else:
                r = await c.get("https://api.search.brave.com/res/v1/web/search", params={"q": query[:400], "count": n},
                                headers={"X-Subscription-Token": decrypt((db.get_setting("search") or {}).get("brave_key_enc")) or "",
                                         "Accept": "application/json"})
                rows, text = "web", "description"
    except httpx.HTTPError as e:
        raise WebError(f"{name} didn't answer ({type(e).__name__}).")
    if r.status_code != 200:
        why = {401: "it refused the key", 403: "it doesn't allow JSON results (add json to search.formats in its settings.yml)"
               if which == "searxng" else "it refused the key", 422: "it refused the key or the query", 429: "too many searches for now"}
        raise WebError(f"{name} couldn't search: {why.get(r.status_code, f'it answered {r.status_code}')}.")
    try:
        found = r.json().get(rows) or []
        found = found.get("results") or [] if isinstance(found, dict) else found
    except (ValueError, AttributeError):
        raise WebError(f"{name} didn't answer with search results. Check its address.")
    return [{"title": " ".join(html_text(str(x.get("title") or x["url"])).split())[:200], "url": str(x["url"]),
             "text": " ".join(html_text(str(x.get(text) or "")).split())[:600]}
            for x in found if isinstance(x, dict) and str(x.get("url", "")).startswith(("http://", "https://"))][:n]
