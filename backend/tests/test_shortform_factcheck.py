"""숏폼 사실 확인 코드(이슈 #74, 설계 6-1·6-2): 한국어 숫자 표기 정규화, 대본 ↔ 사실 목록 대조, 색 계산, 출처 열어 보기 보안.

바깥 주소는 열지 않는다. 출처 열기는 이 PC 안의 시험 서버(127.0.0.1)를 '가짜 이름 → 127.0.0.1'로 풀어서 연다.
"""

import http.server
import threading
import time
import zlib
from datetime import datetime, timezone

import pytest

from app.shortform import factcheck, sources
from app.shortform.factcheck import GREEN, RED, YELLOW, extract, same


def _q(text: str):
    found = extract(text)
    assert len(found) == 1, (text, found)
    return found[0]


def _facts(text: str):
    return extract(text)


# ---------- 정규화 ----------

@pytest.mark.parametrize("text, value, unit", [
    ("높이는 약 120m예요", 120, "m"),
    ("길이 1.2km", 1200, "m"),
    ("1,200m", 1200, "m"),
    ("천 명이 넘는", 1000, "n:명"),
    ("1만 2천 명", 12000, "n:명"),
    ("3억 5천만 원", 350_000_000, "won"),
    ("만 원짜리", 10000, "won"),
    ("절반이", 0.5, "ratio"),
    ("약 50%", 0.5, "ratio"),
    ("3분의 1", 1 / 3, "ratio"),
    ("두 배로", 2, "times"),
    ("1973년에 준공", 1973, "year"),
    ("70년대에", 1970, "decade"),
    ("1970년대", 1970, "decade"),
    ("19세기", 19, "century"),
    ("시속 300km", 300, "kmh"),
    ("2.5kg", 2500, "g"),
    ("백 년 된 나무", 100, "years"),
])
def test_extract_normalizes_korean_numbers(text, value, unit):
    q = _q(text)
    assert q.value == pytest.approx(value) and q.unit == unit


@pytest.mark.parametrize("text", ["수십 년 동안", "몇 명", "천천히 걸어요", "이것만 있으면", "5G와 GPT-4o", "수천만 원"])
def test_vague_or_name_numbers_are_not_values(text):
    assert extract(text) == []


def test_approx_markers():
    assert _q("약 120m").approx == "about"
    assert _q("50여 년 동안").approx == "over"
    assert _q("천여 명").approx == "over"
    assert _q("120명 이상").approx == "over"
    assert _q("100명 가까이").approx == "under"
    assert _q("120m").approx == ""


@pytest.mark.parametrize("script, fact, ok", [
    ("약 120m", "118m", True),  # 어림은 반올림 범위 안
    ("120m", "118m", False),  # 어림 없이 다른 값
    ("1.2km", "1,200m", True),  # 단위 바꾸기
    ("1,200m", "1.2km", True),
    ("1.3km", "1,200m", False),
    ("천 명", "1000명", True),
    ("천 명", "1000원", False),  # 단위 갈래가 다르다
    ("50여 년 동안", "53년", True),
    ("50여 년 동안", "61년", False),
    ("70년대", "1973년", True),
    ("70년대", "1981년", False),
    ("1973년", "1970년대", False),  # 사실보다 자세한 값은 지어낸 것
    ("절반", "50%", True),
    ("절반", "40%", False),
    ("3분의 1", "33.3%", True),  # 분수는 그 자체로 어림말(3분의 1 ≈ 33%)
    ("3분의 1", "40%", False),
    ("약 3분의 1", "33%", True),
    ("두 배", "2배", True),
    ("19세기", "1876년", True),
    ("3억 5천만 원", "350,000,000원", True),
    ("100명 가까이", "96명", True),
    ("100명 가까이", "104명", False),
])
def test_same_value(script, fact, ok):
    q = _q(script)
    assert any(same(q, f) for f in _facts(fact)) is ok


def test_years_ago_uses_this_year(monkeypatch):
    monkeypatch.setattr(factcheck, "_now", lambda: datetime(2026, 12, 21, tzinfo=timezone.utc))
    q = _q("50여 년 전에 생겼어요")
    assert q.unit == "year"
    assert same(q, _q("1973년"))
    assert not same(q, _q("1980년"))


# ---------- 대본 대조 ----------

CLAIMS = [
    {"id": "c1", "text": "○○교는 1973년에 준공됐다", "kind": "year", "value": "1973", "unit": "년"},
    {"id": "c2", "text": "다리 길이는 1,200m다", "kind": "number", "value": "1200", "unit": "m"},
    {"id": "c3", "text": "설계는 한국도로공사가 맡았다", "kind": "name", "value": "한국도로공사", "unit": ""},
    {"id": "c4", "text": "착공은 1970년이다", "kind": "year", "value": "1970", "unit": "년"},
]


def _scene(n, text, ids=(), names=()):
    return {"n": n, "text": text, "claim_ids": list(ids), "names": list(names)}


def test_compare_flags_numbers_not_in_facts():
    result = factcheck.compare([
        _scene(1, "1.2km짜리 다리예요", ["c2"]),
        _scene(2, "1973년에 완성됐죠", ["c1"]),
        _scene(3, "높이는 30m입니다", ["c2"]),  # 사실 목록에 없는 숫자
        _scene(4, "무려 2천 명이 일했어요"),  # 사실 번호 없는 숫자
    ], CLAIMS)
    reds = [(i.scene, i.text) for i in result.issues if i.color == RED]
    assert reds == [(3, "30m"), (4, "2천 명")]


def test_compare_links_other_claim_and_derived_span():
    result = factcheck.compare([
        _scene(1, "1973년에 문을 열었어요"),  # 번호를 안 달았지만 사실 c1의 값
        _scene(2, "공사에 3년이 걸렸죠", ["c1", "c4"]),  # 1973 - 1970
    ], CLAIMS)
    assert result.issues == [] and result.links == {1: ["c1"]}


def test_compare_names_and_strong_words():
    result = factcheck.compare([
        _scene(1, "한국도로공사가 설계했어요", ["c3"], ["한국도로공사"]),
        _scene(2, "삼성물산이 지었다고요?", [], ["삼성물산"]),
        _scene(3, "OpenAI도 써요"),
        _scene(4, "국내 최초의 다리예요", ["c1"]),
        _scene(5, "세계에서 가장 긴 다리죠"),
    ], CLAIMS, topic="○○교")
    reds = {(i.scene, i.text) for i in result.issues if i.color == RED}
    assert reds == {(2, "삼성물산"), (3, "OpenAI")}
    assert any("최초" in r for r in result.claim_yellow["c1"])
    assert [(i.scene, i.color) for i in result.issues if i.kind == "strong"] == [(5, YELLOW)]


# ---------- 색 ----------

SOURCES = {
    "s1": {"id": "s1", "url": "https://www.example.go.kr/a", "kind": "public", "opened": True, "fail": ""},
    "s2": {"id": "s2", "url": "https://news.example.com/b", "kind": "news", "opened": True, "fail": ""},
    "s3": {"id": "s3", "url": "https://namu.wiki/w/x", "kind": "encyclopedia", "opened": True, "fail": ""},
    "s4": {"id": "s4", "url": "https://gone.example.org/c", "kind": "public", "opened": False, "fail": "missing",
           "error": "쪽이 없어요(HTTP 404)"},
    "s5": {"id": "s5", "url": "https://slow.example.net/d", "kind": "public", "opened": False, "fail": "error",
           "error": "10초 안에 열리지 않았어요"},
    "s6": {"id": "s6", "url": "https://other.example.net/e", "kind": "encyclopedia", "opened": True, "fail": ""},
}
MATCH = {"verdict": "match"}


def _claim(*evidence, kind="year"):
    return {"id": "c1", "text": "1973년에 준공", "kind": kind, "value": "1973", "unit": "년",
            "evidence": [{"source_id": s, "quote": q, "value": v, "found": f} for s, q, v, f in evidence]}


def _color(claim, verdict=MATCH, extra=()):
    return factcheck.color_claim(claim, SOURCES, verdict, list(extra))


def test_green_needs_two_domains_found_quotes_and_model_match():
    claim = _claim(("s1", "1973년 준공", "1973", True), ("s2", "73년에 준공된", "1973년", True))
    assert _color(claim) == (GREEN, [])
    color, reasons = _color(claim, {"verdict": "unknown", "note": "모름"})
    assert color == YELLOW and "다른 모델" in reasons[0]
    assert _color(claim, {"verdict": "mismatch"})[0] == RED
    assert _color(claim, extra=["센 표현"])[0] == YELLOW


@pytest.mark.parametrize("evidence, color, word", [
    ([("s1", "1973년 준공", "1973", True)], YELLOW, "2개가 안 돼요"),  # 출처 하나
    ([("s2", "a", "1973", True), ("s6", "b", "1973", True)], YELLOW, "2차 자료"),
    ([("s1", "a", "1973", True), ("s2", "b", "1973", False)], YELLOW, "구절"),  # 구절을 못 찾음
    ([("s1", "a", "1973", True), ("s5", "b", "1973", None)], YELLOW, "열어 보지 못했어요"),  # 막힘·시간 초과
    ([("s4", "b", "1973", None)], RED, "열리지 않아요"),  # 근거가 전부 404: 지어낸 주소일 수 있다
    ([("s1", "a", "1973", True), ("s4", "b", "1973", None)], YELLOW, "2개가 안 돼요"),  # 404 하나는 빼고 나머지로
    ([("s2", "a", "1973", True), ("s4", "b", "1973", None)], YELLOW, "열리지 않아요"),  # 남은 게 2차 자료뿐이면 노랑
    ([("s1", "a", "1973", True), ("s2", "b", "1975년", True)], RED, "값이 달라요"),
    ([("s3", "a", "1973", True)], RED, "인정하는 출처"),  # 나무위키만(종류를 백과로 적어도 도메인으로 내린다)
    ([], RED, "출처가 없어요"),
    ([("s1", "같은 구절이다", "1973", True), ("s2", "같은 구절이다", "1973", True)], YELLOW, "2개가 안 돼요"),  # 베낀 글
])
def test_claim_colors(evidence, color, word):
    got, reasons = _color(_claim(*evidence))
    assert got == color and any(word in r for r in reasons), reasons


def test_principle_is_always_yellow_at_least():
    claim = _claim(("s1", "a", "", True), ("s2", "b", "", True), kind="principle")
    assert _color(claim)[0] == YELLOW


def test_apply_keeps_confirmed_only_when_unchanged():
    research = {"sources": list(SOURCES.values()),
                "claims": [_claim(("s1", "1973년 준공", "1973", True))]}
    scenes = [_scene(1, "1973년에 준공됐어요", ["c1"]), _scene(2, "높이는 30m예요")]
    research, scenes = factcheck.apply(research, scenes, {"claims": [{"id": "c1", "verdict": "match"}], "scenes": []})
    claim = research["claims"][0]
    assert claim["color"] == YELLOW and claim["used"] and claim["model"]["verdict"] == "match"
    assert [i["color"] for i in research["script_issues"]] == [RED]
    claim["confirmed"] = True
    research2, _ = factcheck.apply(research, scenes, None)  # 판정은 지난 것 그대로
    assert research2["claims"][0]["confirmed"] and research2["claims"][0]["model"]["verdict"] == "match"
    assert factcheck.summary(research2) == {GREEN: 0, YELLOW: 1, RED: 1}


# ---------- 출처 열기: 주소 확인 ----------

@pytest.mark.parametrize("ip, ok", [
    ("8.8.8.8", True), ("2606:4700:4700::1111", True),
    ("127.0.0.1", False), ("10.1.2.3", False), ("172.16.0.1", False), ("192.168.0.10", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("100.100.100.100", False), ("::1", False),
    ("fe80::1", False), ("fd00:ec2::254", False), ("::ffff:127.0.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False),
])
def test_public_ip(ip, ok):
    assert sources.is_public_ip(ip) is ok


@pytest.mark.parametrize("url, word", [
    ("ftp://example.com/a", "http"),
    ("file:///etc/passwd", "http"),
    ("http://user:pw@example.com/", "아이디"),
    ("http://example.com:8080/", "포트"),
    ("http://localhost/", "내부"),
    ("http://127.0.0.1/", "내부"),
    ("http://[::1]/", "내부"),
    ("http://169.254.169.254/latest/meta-data/", "내부"),
    ("http://metadata.google.internal/", "내부"),
])
def test_check_url_refuses(url, word):
    with pytest.raises(sources.UnsafeURL, match=word):
        sources.check_url(url, resolver=lambda host, port: ["93.184.216.34"])


def test_check_url_refuses_if_any_ip_is_private():
    with pytest.raises(sources.UnsafeURL):
        sources.check_url("https://mixed.example/", resolver=lambda host, port: ["93.184.216.34", "10.0.0.1"])
    assert sources.check_url("https://ok.example/a?b=1", resolver=lambda h, p: ["93.184.216.34"]) == (
        "https", "ok.example", 443, "/a?b=1", "93.184.216.34")


def test_fetch_refused_and_missing_are_reported():
    page = sources.fetch("http://evil.example/", resolver=lambda h, p: ["10.0.0.5"])
    assert page.fail == sources.FAIL_REFUSED and not page.opened

    def nxdomain(host, port):
        raise sources._Missing("주소 이름을 찾을 수 없어요")

    assert sources.fetch("http://nowhere.example/", resolver=nxdomain).fail == sources.FAIL_MISSING


# ---------- 출처 열기: 시험 서버 ----------

class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict = {}

    def do_GET(self):  # noqa: N802
        self.server.hits.append((self.headers.get("Host"), self.path))  # 답하기 전에 적는다(시험이 먼저 세지 않게)
        route = self.routes.get(self.path, (404, {}, b"no"))
        if callable(route):
            return route(self)
        status, headers, body = route
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    httpd.hits = []
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _local(server, monkeypatch):
    """이름 good.test·hop.test는 시험 서버(127.0.0.1)로, evil.test는 사설 주소로 푼다. 시험 서버 포트를 80으로 본다."""
    port = server.server_address[1]
    monkeypatch.setitem(sources.PORTS, "http", port)
    names = {"good.test": "127.0.0.1", "hop.test": "127.0.0.1", "evil.test": "10.0.0.5"}

    def resolver(host, _port):
        return [names[host]]

    allow = lambda ip: ip == "127.0.0.1"  # noqa: E731  시험 서버만 허용, 사설 주소는 그대로 막는다
    return port, resolver, allow


HTML = "<html><head><title>소개</title><script>var x='1999년';</script></head><body><p>이 다리는 1973년 10월에" \
       " <b>준공</b>되었다.</p><p>길이 1,200m</p></body></html>"


def test_fetch_reads_text_and_finds_quotes(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    _Handler.routes = {"/a": (200, {"Content-Type": "text/html; charset=utf-8"}, HTML.encode("utf-8")),
                       "/euc": (200, {"Content-Type": "text/html; charset=euc-kr"}, "준공 연도 1973".encode("cp949"))}
    page = sources.fetch(f"http://good.test:{port}/a", resolver=resolver, allow_ip=allow)
    assert page.opened and page.status == 200 and "준공" in page.text and "1999" not in page.text
    assert sources.quote_found("이 다리는 1973년 10월에 준공되었다", page.text)
    assert sources.quote_found("이 다리는 … 준공되었다.", page.text)
    assert sources.quote_found("준공되었다. 길이 1200m", page.text)  # 쉼표·띄어쓰기 무시
    assert not sources.quote_found("길이 1200m", page.text)  # 너무 짧은 구절은 확인으로 치지 않는다
    assert not sources.quote_found("1975년 10월에 준공", page.text)
    assert server.hits[-1] == ("good.test", "/a")  # 이름으로 요청하고(기본 포트라 Host에 포트 없음), 연결은 확인한 IP로
    assert "준공 연도 1973" in sources.fetch(f"http://good.test:{port}/euc", resolver=resolver, allow_ip=allow).text


def test_fetch_redirects_rechecked_and_limited(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    _Handler.routes = {
        "/r1": (302, {"Location": f"http://hop.test:{port}/r2"}, b""),
        "/r2": (301, {"Location": "/a"}, b""),
        "/a": (200, {"Content-Type": "text/plain"}, "끝 1973".encode()),
        "/evil": (302, {"Location": f"http://evil.test:{port}/a"}, b""),
        "/meta": (302, {"Location": "http://169.254.169.254/latest/meta-data/"}, b""),
        "/loop": (302, {"Location": "/loop"}, b""),
        "/gone": (404, {}, b""),
        "/forbidden": (403, {}, b""),
        "/pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF-1.4"),
    }
    page = sources.fetch(f"http://good.test:{port}/r1", resolver=resolver, allow_ip=allow)
    assert page.opened and page.text == "끝 1973" and page.final_url.endswith("/a")
    assert sources.fetch(f"http://good.test:{port}/evil", resolver=resolver, allow_ip=allow).fail == sources.FAIL_REFUSED
    assert sources.fetch(f"http://good.test:{port}/meta", resolver=resolver, allow_ip=allow).fail == sources.FAIL_REFUSED
    loop = sources.fetch(f"http://good.test:{port}/loop", resolver=resolver, allow_ip=allow)
    assert loop.fail == sources.FAIL_ERROR and "5" in loop.error
    assert len([h for h in server.hits if h[1] == "/loop"]) == 6  # 처음 + redirect 5번
    assert sources.fetch(f"http://good.test:{port}/gone", resolver=resolver, allow_ip=allow).fail == sources.FAIL_MISSING
    assert sources.fetch(f"http://good.test:{port}/forbidden", resolver=resolver, allow_ip=allow).fail == sources.FAIL_ERROR
    pdf = sources.fetch(f"http://good.test:{port}/pdf", resolver=resolver, allow_ip=allow)
    assert pdf.opened and pdf.fail == sources.FAIL_NOT_TEXT and pdf.text == ""


def test_fetch_size_limit(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    _Handler.routes = {"/big": (200, {"Content-Type": "text/plain"}, b"a" * 5000)}
    page = sources.fetch(f"http://good.test:{port}/big", resolver=resolver, allow_ip=allow, max_bytes=1000)
    assert page.truncated and len(page.text) == 1000


def test_open_sources_marks_found_and_failures():
    research = {
        "sources": [{"id": "s1", "url": "https://a.example/1"}, {"id": "s2", "url": "https://b.example/2"},
                    {"id": "s3", "url": "https://c.example/3"}],
        "claims": [{"id": "c1", "evidence": [{"source_id": "s1", "quote": "이 다리는 1973년 준공"},
                                             {"source_id": "s2", "quote": "없는 구절"},
                                             {"source_id": "s3", "quote": "1973"}]}],
    }
    pages = {"https://a.example/1": sources.Page("a", status=200, text="…이 다리는 1973년 준공…"),
             "https://b.example/2": sources.Page("b", status=200, text="다른 이야기"),
             "https://c.example/3": sources.Page("c", fail=sources.FAIL_MISSING, error="쪽이 없어요(HTTP 404)")}
    opened = sources.open_sources(research, lambda url: pages[url])
    assert [e["found"] for e in opened["claims"][0]["evidence"]] == [True, False, None]
    assert [s["opened"] for s in opened["sources"]] == [True, True, False]
    assert opened["sources"][2]["fail"] == "missing" and opened["sources"][0]["read_at"]
    assert research["sources"][0].get("opened") is None  # 받은 것은 바꾸지 않는다


def test_upper_bound_is_not_a_superlative():
    """'최대 2%'는 허용 범위(상한)이지 '최대 규모' 같은 센 표현이 아니다."""
    assert factcheck.strong_words("손잡이는 최대 2%까지 빨라요") == []
    assert factcheck.strong_words("국내 최대 규모예요") == ["국내 최대"]
    assert _q("최대 2%").approx == "under"


# ---------- 검토에서 나온 거짓 빨강·거짓 통과 ----------

@pytest.mark.parametrize("text, value, unit", [
    ("한 잔에 4천500원", 4500, "won"),
    ("1만 2000명", 12000, "n:명"),
    ("삼분의 일이 남아요", 1 / 3, "ratio"),
])
def test_more_korean_numbers(text, value, unit):
    q = _q(text)
    assert abs(q.value - value) < 1e-6 and q.unit == unit


@pytest.mark.parametrize("text", ["이 분의 이야기예요", "여기 사람 2명이 여러 번 왔어요"])
def test_words_that_look_like_numbers(text):
    found = extract(text)
    assert all(q.approx != "over" for q in found)  # '여기·여러'는 '~여'(넘음)가 아니다
    assert all(q.unit != "ratio" for q in found)  # '이 분의'는 분수가 아니다


def test_half_over_and_rate_denominators():
    assert _q("절반 이상이에요").approx == "over"
    assert same(_q("절반 이상이에요"), _q("62%"))
    assert [q.raw for q in extract("1년에 약 2억 잔을 팔아요")] == ["2억 잔"]  # '1년에'는 비율의 분모
    assert [q.raw for q in extract("1초에 0.5m씩 움직여요")] == ["0.5m"]
    assert not same(_q("약 120m"), _q("100m"))  # '약'은 반올림 자리 안만(20%나 벗어나면 다름)


def test_basis_and_duration_numbers_are_fact_values():
    claims = [{"id": "c1", "text": "2024년 기준 하루 이용객은 3만 명이다", "kind": "number", "value": "3만", "unit": "명",
               "basis": "2024년 기준"},
              {"id": "c2", "text": "1200여 년 된 절", "kind": "number", "value": "1200", "unit": "년", "basis": ""}]
    result = factcheck.compare([_scene(1, "2024년 기준 하루 3만 명이 와요", ["c1"]),
                                _scene(2, "1200여 년 동안 이어졌죠", ["c2"])], claims)
    assert result.issues == []


def test_auto_link_needs_a_unit_and_skips_fixed_phrases_and_topic():
    claims = [{"id": "c1", "text": "계단은 3층이다", "kind": "number", "value": "3", "unit": "층"}]
    result = factcheck.compare([_scene(1, "딱 3가지만 기억하세요")], claims)
    assert [(i.text, i.color) for i in result.issues] == [("3가지", RED)]  # 단위가 다른 '3'을 c1에 잇지 않는다
    result = factcheck.compare([_scene(1, "3층까지 올라가요")], claims)
    assert result.issues == [] and result.links == {1: ["c1"]}  # 단위까지 같으면 잇는다
    fixed = ["오늘의 1분 상식!"]
    result = factcheck.compare([_scene(1, "오늘의 1분 상식! 손잡이 이야기예요")], claims, fixed=fixed)
    assert result.issues == []  # 설정에 정한 고정 첫마디 속 숫자는 대조하지 않는다
    result = factcheck.compare([_scene(1, "생활 속 비밀 2편이에요")], claims, title="생활 속 비밀 2편")
    assert result.issues == []  # 사람이 고른 제목 속 숫자


# ---------- 출처 열기: 검토에서 나온 것 ----------

def test_page_text_reads_title_and_description_without_regex():
    html = ('<html><head><title>다리 소개</title><meta name="description" content="1973년에 지은 다리">'
            '<meta property="og:description" content="길이 1,200m"></head><body>본문</body></html>')
    text = sources.page_text(html)
    assert "다리 소개" in text and "1973년에 지은 다리" in text and "길이 1,200m" in text and "본문" in text
    started = time.monotonic()
    sources.page_text("<meta name='description' " + "a=b " * 200_000)  # 닫히지 않은 큰 태그도 금방 끝난다
    assert time.monotonic() - started < 5


def test_quote_must_be_long_enough():
    assert not sources.quote_found("1973", "이 다리는 1973년에 지었다")
    assert sources.quote_found("다리는 1973년에 지었", "이 다리는 1973년에 지었다")


def _slow(handler):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.end_headers()
    try:
        for _ in range(60):  # 0.1초마다 1바이트: 받을 때마다 소켓 시간 제한이 다시 시작돼 그것만으로는 안 끊긴다
            handler.wfile.write(b"a")
            handler.wfile.flush()
            time.sleep(0.1)
    except OSError:
        pass


def test_fetch_hard_deadline_for_slow_pages(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    _Handler.routes = {"/slow": _slow}
    started = time.monotonic()
    page = sources.fetch(f"http://good.test:{port}/slow", resolver=resolver, allow_ip=allow, timeout=1)
    assert time.monotonic() - started < 3
    assert not page.opened and page.fail == sources.FAIL_ERROR and "1초" in page.error


def test_fetch_bad_gzip_is_a_plain_failure(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    _Handler.routes = {"/z": (200, {"Content-Type": "text/html", "Content-Encoding": "gzip"}, b"not gzip at all")}
    page = sources.fetch(f"http://good.test:{port}/z", resolver=resolver, allow_ip=allow)
    assert page.fail == sources.FAIL_ERROR
    good = zlib.compress("압축한 본문 1973년".encode("utf-8"))
    _Handler.routes = {"/d": (200, {"Content-Type": "text/plain; charset=utf-8", "Content-Encoding": "deflate"}, good)}
    assert "1973" in sources.fetch(f"http://good.test:{port}/d", resolver=resolver, allow_ip=allow).text


def test_fetch_korean_path_and_redirect(server, monkeypatch):
    port, resolver, allow = _local(server, monkeypatch)
    korean = "/%EB%8B%A4%EB%A6%AC"  # /다리
    _Handler.routes = {
        korean: (200, {"Content-Type": "text/plain; charset=utf-8"}, "다리 본문".encode("utf-8")),
        "/go": (302, {"Location": "/다리".encode("utf-8").decode("latin-1")}, b""),  # UTF-8 그대로 보낸 주소
    }
    page = sources.fetch(f"http://good.test:{port}/다리", resolver=resolver, allow_ip=allow)
    assert page.opened and "다리 본문" in page.text
    page = sources.fetch(f"http://good.test:{port}/go", resolver=resolver, allow_ip=allow)
    assert page.opened and server.hits[-1] == ("good.test", korean)


def test_open_sources_survives_a_broken_fetcher():
    research = {"sources": [{"id": "s1", "url": "https://a.example/1"}],
                "claims": [{"id": "c1", "evidence": [{"source_id": "s1", "quote": "아무 구절이나 길게"}]}]}

    def broken(url):
        raise RuntimeError("boom")

    opened = sources.open_sources(research, broken)
    assert opened["sources"][0]["fail"] == sources.FAIL_ERROR and opened["claims"][0]["evidence"][0]["found"] is None


# ---------- 12-21 [메인] 검토 ----------

@pytest.mark.parametrize("text", ["만년필로 썼어요", "만년설이 녹아요", "백년초 주스", "천년고도 경주", "백년가게로 뽑혔어요"])
def test_numberless_words_with_nyeon_are_not_years(text):
    assert extract(text) == []


def test_numberless_thousand_years_with_space_is_still_years():
    assert (_q("천 년 동안").value, _q("천 년 동안").unit) == (1000, "years")


@pytest.mark.parametrize("text, value, unit", [
    ("천년 동안 이어졌어요", 1000, "years"),
    ("천년의 역사가 있죠", 1000, "years"),
    ("천년간 지켜 왔어요", 1000, "years"),
])
def test_numberless_nyeon_with_duration_word_is_value(text, value, unit):
    q = _q(text)
    assert (q.value, q.unit) == (value, unit)


def test_numberless_hundred_years_ago_is_a_year(monkeypatch):
    monkeypatch.setattr(factcheck, "_now", lambda: datetime(2026, 12, 21, tzinfo=timezone.utc))
    q = _q("백년 전에 생겼어요")
    assert q.unit == "year" and same(q, _q("1926년"))


def test_one_missing_source_is_dropped_when_others_confirm():
    claim = _claim(("s1", "1973년 준공", "1973", True), ("s2", "73년에 준공된", "1973년", True), ("s4", "x", "1973", None))
    assert _color(claim) == (GREEN, [])


def test_domain_and_weak_source_use_final_url():
    sources_ = {
        "a": {"id": "a", "url": "https://short.example/1", "final_url": "https://namu.wiki/w/x", "kind": "public",
              "opened": True, "fail": ""},
        "b": {"id": "b", "url": "https://go.example/2", "final_url": "https://www.example.go.kr/a", "kind": "public",
              "opened": True, "fail": ""},
        "c": {"id": "c", "url": "https://other.example/3", "final_url": "https://www.example.go.kr/b", "kind": "public",
              "opened": True, "fail": ""},
    }
    assert factcheck.weak_source(sources_["a"]) and not factcheck.weak_source(sources_["b"])
    claim = {"id": "c1", "text": "1973년", "kind": "year", "value": "1973", "unit": "년",
             "evidence": [{"source_id": "b", "quote": "1973년 준공 기록", "value": "1973", "found": True},
                          {"source_id": "c", "quote": "73년 준공 다른 기록", "value": "1973", "found": True}]}
    color, reasons = factcheck.color_claim(claim, sources_, MATCH, [])
    assert color == YELLOW and any("2개가 안 돼요" in r for r in reasons)  # 둘 다 실제로는 같은 곳(example.go.kr)


def test_open_sources_keeps_final_url():
    research = {"sources": [{"id": "s1", "url": "https://a.example/1"}], "claims": []}
    page = sources.Page("https://a.example/1", final_url="https://b.example/2", status=200, text="글")
    assert sources.open_sources(research, lambda url: page)["sources"][0]["final_url"] == "https://b.example/2"


def _gai(errno):
    def raise_(*args, **kwargs):
        raise sources.socket.gaierror(errno, "dns")
    return raise_


def test_dns_no_name_is_missing_but_temporary_failure_is_error(monkeypatch):
    monkeypatch.setattr(sources.socket, "getaddrinfo", _gai(sources.socket.EAI_NONAME))
    page = sources.fetch("https://made-up.example/x")
    assert page.fail == sources.FAIL_MISSING
    monkeypatch.setattr(sources.socket, "getaddrinfo", _gai(sources.socket.EAI_AGAIN))
    page = sources.fetch("https://flaky.example/x")
    assert page.fail == sources.FAIL_ERROR and "지금 확인하지 못했어요" in page.error


def test_dns_lookup_counts_against_the_deadline():
    def slow(host, port):
        time.sleep(3)
        return ["93.184.216.34"]

    started = time.monotonic()
    page = sources.fetch("https://slow-dns.example/x", resolver=slow, timeout=0.5)
    assert time.monotonic() - started < 2
    assert page.fail == sources.FAIL_ERROR


def test_refused_internal_source_stays_red():
    sources_ = {
        "a": {"id": "a", "url": "https://www.example.go.kr/a", "kind": "public", "opened": True, "fail": ""},
        "b": {"id": "b", "url": "https://news.example.com/b", "kind": "news", "opened": True, "fail": ""},
        "c": {"id": "c", "url": "http://10.0.0.5/x", "kind": "public", "opened": False, "fail": "refused",
              "error": "내부·사설 주소는 열지 않아요"},
    }
    claim = {"id": "c1", "text": "1973년", "kind": "year", "value": "1973", "unit": "년",
             "evidence": [{"source_id": "a", "quote": "1973년 준공 기록", "value": "1973", "found": True},
                          {"source_id": "b", "quote": "73년 준공 다른 기록", "value": "1973", "found": True},
                          {"source_id": "c", "quote": "내부 쪽 구절", "value": "1973", "found": None}]}
    color, reasons = factcheck.color_claim(claim, sources_, MATCH, [])
    assert color == RED and any("내부 주소라 열지 않음" in r for r in reasons)  # 404와 달리 빼 주지 않는다


# ---------- 상대 날짜(이슈 #152) ----------

@pytest.mark.parametrize("text, published, expected", [
    ("지난해 9월", "2023-03-02", "2022년 9월"),
    ("작년", "2023-03", "2022년"),
    ("올해", "2024-01-05", "2024년"),
    ("지난 9월", "2023-03-02", "2022년 9월"),
    ("지난 2월", "2023-03-02", "2023년 2월"),
    ("2021년", "", "2021년"),
    ("지난해 9월", "", None),
    ("지난 9월", "2023", None),
])
def test_absolute_dates(text, published, expected):
    assert factcheck.absolute_dates(text, published) == expected


@pytest.mark.parametrize("values, published, color, word", [
    (("지난해 9월", "2022"), "2023-03-02", GREEN, ""),  # 소주병 c9: 같은 때
    (("지난해 9월", "2022"), "", YELLOW, "기사 날짜를 몰라"),
    (("지난해 9월", "2021"), "2023-03-02", RED, "값이 달라요"),
    (("2021", "2022"), "", RED, "값이 달라요"),
    (("2021년 9월", "2022년 9월"), "", RED, "값이 달라요"),  # 달이 같아도 해가 다르면 다른 값
])
def test_relative_dates_are_compared_by_article_date(values, published, color, word):
    claim = _claim(("s1", "첫 구절이다", values[0], True), ("s2", "둘째 구절이다", values[1], True))
    sources_ = {**SOURCES, "s1": {**SOURCES["s1"], "published": published}}
    got, reasons = factcheck.color_claim(claim, sources_, MATCH, [])
    assert got == color and (not word or any(word in r for r in reasons)), reasons


@pytest.mark.parametrize("html, expected", [
    ('<meta property="article:published_time" content="2023-03-02T10:00:00+09:00">', "2023-03-02"),
    ('<meta content="2023.3.2" name="pubdate">', "2023-03-02"),
    ('<script type="application/ld+json">{"datePublished": "2023-03-02"}</script>', "2023-03-02"),
    ("<p>2023-03-02</p>", ""),
])
def test_published_date(html, expected):
    assert sources.published_date(html) == expected


def test_stored_claim_with_article_date_in_basis_unblocks_on_recheck():
    """이슈 #152 소주병 편 c9 모양 그대로: 저장된 빨강이 AI 호출 없는 다시 대조(verdicts 없음)로 풀린다."""
    claim = _claim(("s1", "지난해 9월 새로를 내놨다", "지난해 9월", True), ("s2", "2022년 9월에 출시한 새로", "2022", True))
    claim.update(value="2022", basis="2023년 3월 기사에서 지난해로 표현", color=RED, model={"verdict": "match"})
    research, _ = factcheck.apply({"sources": list(SOURCES.values()), "claims": [claim]},
                                  [_scene(1, "투명한 병 새로가 나왔죠", ["c1"])], None)
    assert research["claims"][0]["color"] == GREEN, research["claims"][0]["reasons"]
