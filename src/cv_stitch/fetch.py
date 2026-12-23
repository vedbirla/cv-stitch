"""Job-posting ingestion.

* Known applicant-tracking systems are detected from the URL and read through their public
  JSON APIs (Greenhouse, Lever, Ashby, SmartRecruiters).
* Any other URL: fetch HTML; use schema.org JobPosting JSON-LD if present, otherwise a
  readability-style main-text extraction (pure heuristics, no AI).
* Local files: plain text / markdown / saved HTML.

Fetched postings are cached on disk (keyed by URL).  Posting text is treated strictly as
data: it is never executed, never interpreted as instructions, and only ever escaped into
reports (never into the LaTeX resume).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import html as _html
import json
import re
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Optional

USER_AGENT = "cv-stitch/0.1 (+https://example.invalid/cv-stitch)"
TIMEOUT = 20


@dataclass
class Posting:
    source: str                     # url or file path
    kind: str                       # greenhouse|lever|ashby|smartrecruiters|html|jsonld|file
    title: str = ""
    company: str = ""
    location: str = ""
    text: str = ""
    api_url: str = ""
    fetched_at: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AtsRef:
    kind: str
    api_url: str
    company: str
    job_id: str


# --------------------------------------------------------------------------- URL detection

_UUID = r"[0-9a-fA-F-]{36}"


def detect_ats(url: str) -> Optional[AtsRef]:
    """Recognise a job URL from a known ATS and return its public-API URL (no network)."""
    p = urllib.parse.urlparse(url.strip())
    host = (p.hostname or "").lower()
    path = p.path.rstrip("/")
    qs = urllib.parse.parse_qs(p.query)

    # Greenhouse: boards.greenhouse.io/<board>/jobs/<id>, job-boards.greenhouse.io/<board>/jobs/<id>,
    # boards.greenhouse.io/embed/job_app?for=<board>&token=<id>, boards-api URLs themselves.
    if host.endswith("greenhouse.io"):
        m = re.match(r"^/v1/boards/([^/]+)/jobs/(\d+)$", path)
        if host.startswith("boards-api") and m:
            board, jid = m.groups()
        elif (m := re.match(r"^/([^/]+)/jobs/(\d+)$", path)):
            board, jid = m.groups()
        elif path.endswith("/embed/job_app") and "for" in qs and "token" in qs:
            board, jid = qs["for"][0], qs["token"][0]
        else:
            return None
        return AtsRef("greenhouse",
                      f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}", board, jid)

    # Lever: jobs.lever.co/<company>/<uuid>[/apply]  (also jobs.eu.lever.co)
    if host.endswith("lever.co"):
        m = re.match(rf"^/(?:v0/postings/)?([^/]+)/({_UUID})(?:/apply)?$", path)
        if not m:
            return None
        company, jid = m.groups()
        api_host = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
        return AtsRef("lever", f"https://{api_host}/v0/postings/{company}/{jid}", company, jid)

    # Ashby: jobs.ashbyhq.com/<org>/<uuid>[/application]
    if host.endswith("ashbyhq.com"):
        m = re.match(rf"^/([^/]+)/({_UUID})(?:/application)?$", path)
        if not m:
            return None
        org, jid = m.groups()
        return AtsRef("ashby",
                      f"https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true",
                      org, jid)

    # SmartRecruiters: jobs.smartrecruiters.com/<Company>/<id>-<slug>, careers.smartrecruiters.com/...
    if host.endswith("smartrecruiters.com"):
        m = re.match(r"^/(?:v1/companies/)?([^/]+)/(?:postings/)?(\d{6,})(?:-[^/]*)?$", path)
        if not m:
            return None
        company, jid = m.groups()
        return AtsRef("smartrecruiters",
                      f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{jid}",
                      company, jid)
    return None


# --------------------------------------------------------------------------- HTML -> text

_BLOCK = {"p", "div", "section", "article", "main", "li", "ul", "ol", "br", "h1", "h2", "h3",
          "h4", "h5", "h6", "tr", "table", "header", "footer", "dd", "dt", "blockquote", "pre"}
_SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "head", "form", "button",
         "select", "option"}
_BOILER = {"nav", "footer", "aside", "header"}
_BOILER_ATTR = re.compile(r"(cookie|consent|nav|menu|footer|sidebar|banner|share|social|breadcrumb|"
                          r"related|subscribe|newsletter|modal|popup)", re.I)
_MAIN_ATTR = re.compile(r"(job|posting|description|content|main|article|details)", re.I)


class _Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children: list = []
        self.text = ""


class _TreeBuilder(HTMLParser):
    VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "col", "embed"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {}, None)
        self.cur = self.root
        self.jsonld: list[str] = []
        self._in_jsonld = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "script" and "ld+json" in a.get("type", ""):
            self._in_jsonld = True
            self.jsonld.append("")
        node = _Node(tag, a, self.cur)
        self.cur.children.append(node)
        if tag in self.VOID:
            if tag == "br":
                node.text = "\n"
            return
        self.cur = node

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_jsonld = False
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        if self._in_jsonld:
            self.jsonld[-1] += data
            return
        self.cur.children.append(data)


def _skipped(node: _Node) -> bool:
    while node is not None:
        if _is_boiler(node):
            return True
        node = node.parent
    return False


def _is_boiler(node: _Node) -> bool:
    if node.tag in _SKIP or node.tag in _BOILER:
        return True
    if node.attrs.get("role") in ("navigation", "banner", "contentinfo", "dialog"):
        return True
    if node.attrs.get("aria-hidden") == "true" or "hidden" in node.attrs:
        return True
    ident = node.attrs.get("id", "") + " " + node.attrs.get("class", "")
    return bool(_BOILER_ATTR.search(ident)) and not _MAIN_ATTR.search(ident)


def _render(node: _Node, out: list[str]) -> None:
    for ch in node.children:
        if isinstance(ch, str):
            out.append(ch)
            continue
        if _is_boiler(ch):
            continue
        if ch.tag == "br":
            out.append("\n")
            continue
        block = ch.tag in _BLOCK
        if block:
            out.append("\n")
        if ch.tag == "li":
            out.append("- ")
        _render(ch, out)
        if block:
            out.append("\n")


def _node_text(node: _Node) -> str:
    out: list[str] = []
    _render(node, out)
    text = "".join(out)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n")]
    cleaned, blank = [], False
    for ln in lines:
        if not ln or ln == "-":
            if not blank and cleaned:
                cleaned.append("")
            blank = True
            continue
        cleaned.append(ln)
        blank = False
    return "\n".join(cleaned).strip()


def _iter_nodes(node: _Node):
    for ch in node.children:
        if isinstance(ch, _Node):
            yield ch
            yield from _iter_nodes(ch)


def _link_chars(node: _Node) -> int:
    n = 0
    for d in _iter_nodes(node):
        if d.tag == "a":
            n += len(_node_text(d))
    return n


def html_to_text(html: str) -> str:
    """Readability-style main-content extraction (heuristic, deterministic)."""
    tb = _TreeBuilder()
    tb.feed(html)
    root = tb.root
    # 1. explicit main containers
    for n in _iter_nodes(root):
        if n.tag in ("main", "article") or n.attrs.get("role") == "main":
            txt = _node_text(n)
            if len(txt) > 400:
                return txt
    # 2. readability-style: paragraphs vote for their parent (full) and grandparent (half)
    scores: dict[int, float] = {}
    nodes: dict[int, _Node] = {}
    for n in _iter_nodes(root):
        if n.tag not in ("p", "li", "h2", "h3", "h4", "pre", "td") or _skipped(n):
            continue
        txt = _node_text(n)
        if len(txt) < 25:
            continue
        s = 1 + txt.count(",") + min(len(txt) // 100, 3)
        parent = n.parent
        for weight in (1.0, 0.5):
            if parent is None or parent.tag == "root":
                break
            if n.tag == "li" and parent.tag in ("ul", "ol"):
                parent = parent.parent or parent   # a list votes for its container
                if parent.tag == "root":
                    break
            nodes[id(parent)] = parent
            scores[id(parent)] = scores.get(id(parent), 0.0) + s * weight
            parent = parent.parent
    best = root
    if scores:
        def final(k):
            n = nodes[k]
            txt = _node_text(n)
            ident = n.attrs.get("id", "") + " " + n.attrs.get("class", "")
            bonus = 1.25 if _MAIN_ATTR.search(ident) else 1.0
            return scores[k] * (1 - _link_chars(n) / max(1, len(txt))) * bonus
        top = max(sorted(scores), key=final)
        best = nodes[top]
        # include siblings that also scored well (posting split across several divs)
        parent = best.parent
        if parent is not None:
            sib_good = [c for c in parent.children if isinstance(c, _Node) and id(c) in scores
                        and final(id(c)) >= 0.2 * final(top)]
            if len(sib_good) > 1:
                best = parent
    return _node_text(best)


def jsonld_posting(html: str) -> Optional[dict]:
    tb = _TreeBuilder()
    tb.feed(html)
    for blob in tb.jsonld:
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                if d.get("@type") == "JobPosting" or (isinstance(d.get("@type"), list) and "JobPosting" in d["@type"]):
                    return d
                stack.extend(d.get("@graph", []) if isinstance(d.get("@graph"), list) else [])
            elif isinstance(d, list):
                stack.extend(d)
    return None


def html_fragment_to_text(fragment: str) -> str:
    return _node_text(_tree(fragment))


def _tree(fragment: str) -> _Node:
    tb = _TreeBuilder()
    tb.feed(fragment)
    return tb.root


# --------------------------------------------------------------------------- ATS parsers

def _parse_greenhouse(data: dict) -> Posting:
    content = _html.unescape(data.get("content", ""))   # Greenhouse double-escapes HTML
    return Posting(source="", kind="greenhouse", title=data.get("title", ""),
                   company=data.get("company_name", "") or "",
                   location=(data.get("location") or {}).get("name", ""),
                   text=html_fragment_to_text(content))


def _parse_lever(data: dict) -> Posting:
    parts = [data.get("descriptionPlain") or html_fragment_to_text(data.get("description", ""))]
    for lst in data.get("lists", []) or []:
        parts.append(lst.get("text", ""))
        parts.append(html_fragment_to_text("<ul>" + lst.get("content", "") + "</ul>"))
    parts.append(data.get("additionalPlain") or html_fragment_to_text(data.get("additional", "")))
    cats = data.get("categories") or {}
    return Posting(source="", kind="lever", title=data.get("text", ""),
                   location=cats.get("location", ""), text="\n\n".join(p for p in parts if p),
                   extra={"commitment": cats.get("commitment", ""), "team": cats.get("team", "")})


def _parse_ashby(data: dict, job_id: str) -> Posting:
    for job in data.get("jobs", []):
        if job.get("id") == job_id or job.get("jobUrl", "").rstrip("/").endswith(job_id):
            text = job.get("descriptionPlain") or html_fragment_to_text(job.get("descriptionHtml", ""))
            return Posting(source="", kind="ashby", title=job.get("title", ""),
                           location=job.get("location", ""), text=text,
                           extra={"employmentType": job.get("employmentType", ""),
                                  "isRemote": job.get("isRemote")})
    raise LookupError(f"Ashby job {job_id} not found on the job board (closed or unlisted?)")


def _parse_smartrecruiters(data: dict) -> Posting:
    secs = ((data.get("jobAd") or {}).get("sections") or {})
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        s = secs.get(key) or {}
        if s.get("text"):
            parts.append((s.get("title") or "") + "\n" + html_fragment_to_text(s["text"]))
    loc = data.get("location") or {}
    return Posting(source="", kind="smartrecruiters", title=data.get("name", ""),
                   company=(data.get("company") or {}).get("name", ""),
                   location=", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x),
                   text="\n\n".join(parts))


def _parse_html(html: str) -> Posting:
    jl = jsonld_posting(html)
    if jl and jl.get("description"):
        org = jl.get("hiringOrganization") or {}
        loc = jl.get("jobLocation") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
        return Posting(source="", kind="jsonld", title=jl.get("title", ""),
                       company=org.get("name", "") if isinstance(org, dict) else "",
                       location=", ".join(x for x in (addr.get("addressLocality"), addr.get("addressRegion")) if x),
                       text=html_fragment_to_text(_html.unescape(jl["description"])))
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return Posting(source="", kind="html", title=_html.unescape(m.group(1)).strip() if m else "",
                   text=html_to_text(html))


# --------------------------------------------------------------------------- fetching + cache

Getter = Callable[[str], bytes]


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:   # noqa: S310 (http/https only)
        return resp.read()


def _cache_path(cache_dir: Path, url: str) -> Path:
    return cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:20] + ".json")


def fetch_url(url: str, cache_dir: Optional[Path] = None, refresh: bool = False,
              getter: Getter = http_get) -> Posting:
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("only http(s) URLs are supported")
    if cache_dir:
        cp = _cache_path(cache_dir, url)
        if cp.exists() and not refresh:
            return Posting(**json.loads(cp.read_text("utf-8")))
    ref = detect_ats(url)
    if ref:
        data = json.loads(getter(ref.api_url).decode("utf-8"))
        if ref.kind == "greenhouse":
            post = _parse_greenhouse(data)
        elif ref.kind == "lever":
            post = _parse_lever(data)
        elif ref.kind == "ashby":
            post = _parse_ashby(data, ref.job_id)
        else:
            post = _parse_smartrecruiters(data)
        post.company = post.company or ref.company
        post.api_url = ref.api_url
    else:
        raw = getter(url)
        post = _parse_html(raw.decode("utf-8", errors="replace"))
    post.source = url
    post.fetched_at = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)
        _cache_path(cache_dir, url).write_text(json.dumps(post.to_dict(), indent=2), "utf-8")
    return post


def load_file(path: str | Path) -> Posting:
    p = Path(path)
    raw = p.read_text("utf-8", errors="replace")
    if p.suffix.lower() in (".html", ".htm") or raw.lstrip().lower().startswith(("<!doctype", "<html")):
        post = _parse_html(raw)
        post.kind = "file-html"
    else:
        post = Posting(source=str(p), kind="file", text=raw)
        # first non-empty line is usually the title
        first = next((ln.strip("# ").strip() for ln in raw.splitlines() if ln.strip()), "")
        post.title = first[:120]
    post.source = str(p)
    post.fetched_at = _dt.datetime.fromtimestamp(p.stat().st_mtime, _dt.timezone.utc).isoformat(timespec="seconds")
    return post


def get_posting(job: str, cache_dir: Optional[Path] = None, refresh: bool = False) -> Posting:
    if re.match(r"^https?://", job, re.I):
        return fetch_url(job, cache_dir=cache_dir, refresh=refresh)
    return load_file(job)
