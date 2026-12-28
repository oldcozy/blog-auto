"""숏폼 출처 주소 열어 보기(설계 6-1의 3번): 조사가 적은 주소를 서버가 직접 열고, 근거 구절이 그 쪽에 정말 있는지 글자로 대조한다.
AI가 주소나 인용을 지어내는 것을 잡는다.

보안(이슈 #74 배정서):
- http·https만, 사용자 이름·비밀번호가 든 주소와 80·443 밖 포트는 열지 않는다.
- 이름을 IP로 바꾼 뒤 **모든** IP가 바깥 주소인지 본다(사설·루프백·링크로컬·멀티캐스트·예약, 100.64.0.0/10 Tailscale·CGNAT,
  클라우드 메타데이터 169.254.169.254·fd00:ec2::254 차단). 그리고 확인한 그 IP로 바로 연결한다(이름을 다시 풀지 않아 DNS
  바꿔치기로 내부로 새지 않는다). 환경의 프록시는 쓰지 않는다.
- redirect마다 같은 확인을 다시 하고 최대 5번까지. 한 쪽은 2MB까지만 읽고, 시간은 redirect 포함 10초.
- 압축은 요청하지 않는다(Accept-Encoding: identity). 그래도 압축해 보내면 2MB까지만 푼다.
- 쪽 글은 저장하지 않고(구절 대조에만 쓴다) 대본 모델에도 주지 않는다(웹 글 속 지시문 차단).
"""

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import zlib
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import quote, urljoin, urlsplit

from app.config import get_settings
from app.shortform.factcheck import norm
from app.timeutil import now as _now

MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 5
MAX_SOURCES = 12  # 한 편에서 열어 보는 출처 수(넘는 것은 열지 않고 '확인 안 함')
PORTS = {"http": 80, "https": 443}
USER_AGENT = "Mozilla/5.0 (compatible; sseobom-factcheck/1.0)"
TEXT_TYPES = ("text/html", "text/plain", "application/xhtml+xml", "application/xml", "text/xml")
_BLOCKED_NETS = (
    ipaddress.ip_network("100.64.0.0/10"),  # Tailscale·CGNAT
    ipaddress.ip_network("169.254.0.0/16"),  # 링크로컬·메타데이터
    ipaddress.ip_network("fd00:ec2::/32"),  # AWS 메타데이터(IPv6)
    ipaddress.ip_network("0.0.0.0/8"),
)

# 실패 종류: 빨강(주소가 없음·열 수 없는 주소) / 노랑(막힘·시간 초과 등, 주소는 있을 수 있음)
FAIL_MISSING = "missing"  # 404·410·이름 없음 → 지어낸 주소일 수 있다
FAIL_REFUSED = "refused"  # 내부 주소·허용하지 않는 주소
FAIL_ERROR = "error"  # 403·429·5xx·시간 초과·연결 끊김
FAIL_NOT_TEXT = "not_text"  # 열렸지만 글이 아님(PDF 등) → 구절 대조 못 함


class UnsafeURL(ValueError):
    """열지 않는 주소(사람이 읽는 말)."""


class _Missing(OSError):
    pass


@dataclass
class Page:
    url: str
    final_url: str = ""
    status: int = 0
    text: str = ""
    error: str = ""
    fail: str = ""
    truncated: bool = False
    published: str = ""  # 쪽에 적힌 기사 날짜 "YYYY-MM-DD"(없으면 "")

    @property
    def opened(self) -> bool:
        return self.fail in ("", FAIL_NOT_TEXT)


# ---------- 주소 확인 ----------

def is_public_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if any(addr in net for net in _BLOCKED_NETS if net.version == addr.version):
        return False
    return addr.is_global and not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
                                   or addr.is_reserved or addr.is_unspecified)


Resolver = Callable[[str, int], list[str]]


def resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if exc.errno == socket.EAI_NONAME:  # 없는 이름 → 지어낸 주소일 수 있다(빨강)
            raise _Missing(f"주소 이름을 찾을 수 없어요({host})") from exc
        # 일시 실패(EAI_AGAIN 등)는 주소가 있을 수 있다(노랑)
        raise OSError(f"주소 이름을 지금 확인하지 못했어요({host}, {exc.strerror or exc})") from exc
    return list(dict.fromkeys(info[4][0] for info in infos))


def _within(resolver: Resolver, deadline: float) -> Resolver:
    """이름 풀기도 전체 마감 안에서만 기다린다(getaddrinfo는 시간 제한이 없어 따로 돌린다)."""

    def bounded(host: str, port: int) -> list[str]:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("시간 초과")
        box: dict = {}

        def work():
            try:
                box["ips"] = resolver(host, port)
            except BaseException as exc:  # noqa: BLE001 — 부른 쪽 스레드에서 다시 던진다
                box["error"] = exc

        thread = threading.Thread(target=work, daemon=True, name="shortform-dns")
        thread.start()
        thread.join(left)
        if thread.is_alive():
            raise TimeoutError("주소 이름 확인 시간 초과")  # 남은 스레드는 데몬이라 결과를 버리고 끝난다
        if "error" in box:
            raise box["error"]
        return box["ips"]

    return bounded


def check_url(url: str, resolver: Resolver = resolve, allow_ip: Callable[[str], bool] = is_public_ip):
    """열어도 되는 주소인지 보고 (scheme, host, port, 요청 대상, 연결할 IP)를 돌려준다. 아니면 UnsafeURL."""
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        raise UnsafeURL("주소 꼴이 잘못됐어요")
    scheme = (parts.scheme or "").lower()
    if scheme not in PORTS:
        raise UnsafeURL("http·https 주소만 열어요")
    if parts.username or parts.password:
        raise UnsafeURL("아이디·비밀번호가 든 주소는 열지 않아요")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UnsafeURL("주소에 이름이 없어요")
    if port not in (None, PORTS[scheme]):
        raise UnsafeURL("기본 포트(80·443)가 아닌 주소는 열지 않아요")
    port = PORTS[scheme]
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise UnsafeURL("주소 이름을 읽을 수 없어요")
    try:
        literal = ipaddress.ip_address(host)
        ips = [str(literal)]
    except ValueError:
        if host.lower() in ("localhost",) or host.lower().endswith((".localhost", ".local", ".internal", ".lan")):
            raise UnsafeURL("내부 주소는 열지 않아요")
        ips = resolver(host, port)
    if not ips:
        raise _Missing(f"주소 이름을 찾을 수 없어요({host})")
    if not all(allow_ip(ip) for ip in ips):
        raise UnsafeURL("내부·사설 주소는 열지 않아요")
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    target = quote(target, safe="/?&=%:@!$'()*+,;~-._")  # 한글 경로·검색어는 퍼센트 꼴로(이미 바꾼 %xx는 그대로)
    return scheme, host, port, target, ips[0]


# ---------- 연결(확인한 IP로 바로) ----------

class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _connection(scheme: str, host: str, port: int, ip: str, timeout: float) -> http.client.HTTPConnection:
    return (_PinnedHTTPS if scheme == "https" else _PinnedHTTP)(host, port, ip, timeout)


def _read(response, deadline: float, limit: int) -> tuple[bytes, bool]:
    chunks, size = [], 0
    while size <= limit:
        if time.monotonic() > deadline:
            raise TimeoutError("시간 초과")
        chunk = response.read1(min(65536, limit + 1 - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    data = b"".join(chunks)
    return data[:limit], len(data) > limit


def _decompress(data: bytes, encoding: str, limit: int) -> tuple[bytes, bool]:
    encoding = encoding.lower().strip()
    if encoding in ("", "identity"):
        return data, False
    wbits = {"gzip": 16 + zlib.MAX_WBITS, "x-gzip": 16 + zlib.MAX_WBITS, "deflate": zlib.MAX_WBITS}.get(encoding)
    if wbits is None:
        raise ValueError(f"풀 수 없는 압축({encoding})")
    inflater = zlib.decompressobj(wbits)
    out = inflater.decompress(data, limit + 1)
    return out[:limit], len(out) > limit or bool(inflater.unconsumed_tail)


_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_\-]+)""", re.IGNORECASE)


def _decode(data: bytes, content_type: str) -> str:
    match = re.search(r"charset\s*=\s*\"?([A-Za-z0-9_\-]+)", content_type or "", re.IGNORECASE)
    names = [match.group(1)] if match else []
    meta = _CHARSET.search(data[:4096])
    if meta:
        names.append(meta.group(1).decode("ascii", "ignore"))
    for name in [*names, "utf-8", "cp949"]:
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.head: list[str] = []  # 제목·설명(정규식 대신 여기서 모은다: 큰 쪽에서 정규식이 오래 걸리지 않게)
        self.skip = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag == "meta":
            values = {k.lower(): (v or "") for k, v in attrs if k}
            if values.get("name", values.get("property", "")).lower() in ("description", "og:description"):
                self.head.append(values.get("content", ""))
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("br", "p", "div", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self.in_title:
            self.head.append(data)
        elif not self.skip:
            self.parts.append(data)


def page_text(html: str) -> str:
    """HTML → 보이는 글(스크립트·스타일 빼고, 띄어쓰기 모음). 제목(title)과 설명(meta description)도 넣는다."""
    parser = _TextParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # 깨진 HTML: 읽은 데까지
        pass
    return " ".join(unescape(" ".join([*parser.head, *parser.parts])).split())


_DATE = r"((?:19|20)\d\d)[-./](\d{1,2})[-./](\d{1,2})"
_PUBLISHED = (
    re.compile(r'''<meta[^>]{0,200}?(?:article:published_time|datePublished|pubdate|publish[-_]?date)["'][^>]{0,200}?content\s*=\s*["']''' + _DATE, re.IGNORECASE),
    re.compile(r'''<meta[^>]{0,200}?content\s*=\s*["']''' + _DATE + r'''[^>]{0,200}?(?:article:published_time|datePublished|pubdate)''', re.IGNORECASE),
    re.compile(r'''"datePublished"\s{0,5}:\s{0,5}"''' + _DATE),
)


def published_date(html: str) -> str:
    """쪽이 스스로 적은 기사 날짜(meta·JSON-LD). 못 찾으면 ""."""
    for pattern in _PUBLISHED:
        match = pattern.search(html)
        if match:
            year, month, day = (int(x) for x in match.groups())
            if 1 <= month <= 12 and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d}"
    return ""


def fetch(url: str, *, resolver: Resolver = resolve, allow_ip: Callable[[str], bool] = is_public_ip,
          timeout: float = TIMEOUT_SECONDS, max_bytes: int = MAX_BYTES, max_redirects: int = MAX_REDIRECTS) -> Page:
    """주소 하나를 안전하게 열어 글을 돌려준다. 실패해도 예외 없이 Page.fail에 종류를 적는다."""
    page = Page(url=url)
    deadline = time.monotonic() + timeout
    current = url
    expired = threading.Event()
    try:
        for hop in range(max_redirects + 1):
            scheme, host, port, target, ip = check_url(current, _within(resolver, deadline), allow_ip)
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("시간 초과")
            conn = _connection(scheme, host, port, ip, left)
            # 소켓 시간 제한은 받을 때마다 다시 시작해서, 1바이트씩 천천히 보내는 쪽은 그것만으로 못 막는다.
            # 마감 시각에 연결을 끊는 감시를 둔다(헤더 읽기·본문 읽기 모두)
            watchdog = threading.Timer(left, _cut, args=(conn, expired))
            watchdog.daemon = True
            watchdog.start()
            try:
                conn.request("GET", target, headers={
                    "Host": host if port == PORTS[scheme] else f"{host}:{port}",
                    "User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1",
                    "Accept-Encoding": "identity", "Accept-Language": "ko,en;q=0.8", "Connection": "close",
                })
                response = conn.getresponse()
                page.status = response.status
                if response.status in (301, 302, 303, 307, 308):
                    location = _header_text(response.getheader("Location") or "")
                    if not location:
                        raise ValueError("이동할 주소가 없는 redirect")
                    if hop >= max_redirects:
                        raise ValueError(f"redirect가 {max_redirects}번을 넘어요")
                    current = urljoin(current, location)
                    continue
                if response.status in (404, 410):
                    page.fail, page.error = FAIL_MISSING, f"쪽이 없어요(HTTP {response.status})"
                    return page
                if response.status >= 400:
                    page.fail, page.error = FAIL_ERROR, f"열리지 않아요(HTTP {response.status})"
                    return page
                content_type = (response.getheader("Content-Type") or "").lower()
                page.final_url = current
                if content_type and not content_type.split(";")[0].strip() in TEXT_TYPES:
                    page.fail, page.error = FAIL_NOT_TEXT, f"글이 아닌 쪽이에요({content_type.split(';')[0]})"
                    return page
                data, cut = _read(response, deadline, max_bytes)
                data, cut2 = _decompress(data, response.getheader("Content-Encoding") or "", max_bytes)
                page.truncated = cut or cut2
                text = _decode(data, content_type)
                page.text = text if "text/plain" in content_type else page_text(text)
                page.published = published_date(text)
                return page
            finally:
                watchdog.cancel()
                conn.close()
        raise ValueError("redirect가 너무 많아요")
    except UnsafeURL as exc:
        page.fail, page.error = FAIL_REFUSED, str(exc)
    except _Missing as exc:
        page.fail, page.error = FAIL_MISSING, str(exc)
    except (TimeoutError, socket.timeout):
        page.fail, page.error = FAIL_ERROR, f"{int(timeout)}초 안에 열리지 않았어요"
    except (OSError, ssl.SSLError, http.client.HTTPException, ValueError, zlib.error, UnicodeError) as exc:
        page.fail, page.error = FAIL_ERROR, f"열지 못했어요({type(exc).__name__}: {str(exc)[:120]})"
    if expired.is_set() and page.fail in ("", FAIL_ERROR):
        page.fail, page.error, page.text = FAIL_ERROR, f"{int(timeout)}초 안에 다 읽지 못했어요", ""
    return page


def _cut(conn: http.client.HTTPConnection, expired: threading.Event) -> None:
    expired.set()
    sock = conn.sock
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def _header_text(value: str) -> str:
    """http.client는 헤더를 latin-1로 읽는다. UTF-8로 보낸 한글 주소를 되살린다."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


# ---------- 구절 대조 ----------

_ELLIPSIS = re.compile(r"…|\.{3,}|⋯")
QUOTE_MIN = 8  # 이보다 짧은 구절("1973년")은 어느 쪽에나 있을 수 있어 확인으로 치지 않는다(띄어쓰기·부호 빼고)


def quote_found(quote: str, text: str) -> bool:
    """근거 구절이 쪽 글에 있는지(띄어쓰기·문장 부호·대소문자 무시, '…'로 줄인 구절은 조각이 차례대로 있으면)."""
    page = norm(text)
    parts = [norm(p) for p in _ELLIPSIS.split(str(quote or ""))]
    parts = [p for p in parts if p]
    if not parts or not page or sum(len(p) for p in parts) < QUOTE_MIN:
        return False
    at = 0
    for part in parts:
        found = page.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


Fetcher = Callable[[str], Page]


def open_sources(research: dict, fetcher: Fetcher | None = None) -> dict:
    """출처를 열어 보고(주소마다 한 번) 사실마다 근거 구절이 그 쪽에 있는지 적은 research를 새로 돌려준다.

    sources[]: opened·fail·error·status·read_at, claims[].evidence[]: found(True·False, 글을 못 읽었으면 None)."""
    fetcher = fetcher or fetch
    research = dict(research or {})
    sources = [dict(s) for s in (research.get("sources") or []) if isinstance(s, dict)]
    texts: dict[str, str | None] = {}
    for index, source in enumerate(sources):
        sid = str(source.get("id"))
        if index >= MAX_SOURCES:
            source.update(opened=False, fail=FAIL_ERROR, error=f"출처가 많아 {MAX_SOURCES}개까지만 열어 봤어요", status=0)
            texts[sid] = None
            continue
        try:
            page = fetcher(str(source.get("url") or ""))
        except Exception as exc:  # 출처 하나 때문에 검증 전체를 버리지 않는다
            page = Page(str(source.get("url") or ""), fail=FAIL_ERROR, error=f"열지 못했어요({type(exc).__name__})")
        source.update(opened=page.opened, fail=page.fail, error=page.error, status=page.status,
                      read_at=_now().isoformat(), truncated=page.truncated,
                      final_url=page.final_url,  # redirect 뒤 실제로 읽은 주소(도메인·약한 출처 판단은 이것으로)
                      published=page.published or source.get("published") or "")  # 쪽에 없으면 조사가 적은 날짜
        texts[sid] = page.text if page.opened and page.fail != FAIL_NOT_TEXT else None
    claims = []
    for claim in research.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        claim = dict(claim)
        evidence = []
        for item in claim.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            text = texts.get(str(item.get("source_id")))
            evidence.append({**item, "found": None if not text else quote_found(item.get("quote") or "", text)})
        claim["evidence"] = evidence
        claims.append(claim)
    research["sources"] = sources
    research["claims"] = claims
    return research


def fake_fetcher(research: dict) -> Fetcher:
    """AI_PROVIDER=fake: 바깥에 나가지 않고, 조사가 적은 구절이 모두 들어 있는 쪽을 돌려준다."""
    quotes: dict[str, list[str]] = {}
    ids = {str(s.get("url")): str(s.get("id")) for s in (research.get("sources") or []) if isinstance(s, dict)}
    for claim in research.get("claims") or []:
        for item in (claim or {}).get("evidence") or []:
            quotes.setdefault(str(item.get("source_id")), []).append(str(item.get("quote") or ""))

    def fetcher(url: str) -> Page:
        return Page(url=url, final_url=url, status=200, text=" ".join(quotes.get(ids.get(url, ""), [])))

    return fetcher


def fetcher_for(research: dict) -> Fetcher:
    """제공자에 맞는 출처 열기(fake면 바깥에 나가지 않는다)."""
    if get_settings().ai_provider == "fake":
        return fake_fetcher(research)
    return fetch
