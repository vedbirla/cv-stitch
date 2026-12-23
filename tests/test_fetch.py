"""URL detection and parsing - no network: a fake getter returns canned JSON/HTML."""
import json

import pytest

from cv_stitch import fetch
from cv_stitch.fetch import detect_ats, fetch_url, html_to_text, load_file

UUID = "0b6f3c3e-1a2b-4c5d-8e9f-0123456789ab"


@pytest.mark.parametrize("url,kind,api", [
    ("https://boards.greenhouse.io/acme/jobs/4012345", "greenhouse",
     "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345"),
    ("https://job-boards.greenhouse.io/acme/jobs/4012345?gh_src=x", "greenhouse",
     "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345"),
    ("https://boards.greenhouse.io/embed/job_app?for=acme&token=4012345", "greenhouse",
     "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345"),
    (f"https://jobs.lever.co/acme/{UUID}", "lever", f"https://api.lever.co/v0/postings/acme/{UUID}"),
    (f"https://jobs.lever.co/acme/{UUID}/apply", "lever", f"https://api.lever.co/v0/postings/acme/{UUID}"),
    (f"https://jobs.eu.lever.co/acme/{UUID}", "lever", f"https://api.eu.lever.co/v0/postings/acme/{UUID}"),
    (f"https://jobs.ashbyhq.com/acme/{UUID}", "ashby",
     "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"),
    (f"https://jobs.ashbyhq.com/acme/{UUID}/application", "ashby",
     "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"),
    ("https://jobs.smartrecruiters.com/AcmeCorp/743999912345678-test-engineer", "smartrecruiters",
     "https://api.smartrecruiters.com/v1/companies/AcmeCorp/postings/743999912345678"),
])
def test_detect_ats(url, kind, api):
    ref = detect_ats(url)
    assert ref is not None and ref.kind == kind and ref.api_url == api


@pytest.mark.parametrize("url", [
    "https://example.com/careers/engineer",
    "https://boards.greenhouse.io/acme",           # board page, not a job
    "https://jobs.lever.co/acme",
    "https://www.linkedin.com/jobs/view/123",
])
def test_detect_ats_none(url):
    assert detect_ats(url) is None


def _getter(mapping):
    def get(url):
        assert url in mapping, f"unexpected network call {url}"
        return mapping[url]
    return get


def test_fetch_greenhouse_parses_and_caches(tmp_path):
    api = "https://boards-api.greenhouse.io/v1/boards/acme/jobs/1"
    payload = {"title": "Physicist", "location": {"name": "Remote"},
               "content": "&lt;h3&gt;Requirements&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"}
    p = fetch_url("https://boards.greenhouse.io/acme/jobs/1", cache_dir=tmp_path,
                  getter=_getter({api: json.dumps(payload).encode()}))
    assert p.kind == "greenhouse" and p.title == "Physicist" and "Requirements" in p.text and "Python" in p.text
    # second call must come from the cache (getter would fail)
    p2 = fetch_url("https://boards.greenhouse.io/acme/jobs/1", cache_dir=tmp_path, getter=_getter({}))
    assert p2.text == p.text


def test_fetch_lever_and_ashby():
    lever_api = f"https://api.lever.co/v0/postings/acme/{UUID}"
    lever = {"text": "Engineer", "descriptionPlain": "Intro.", "categories": {"location": "NYC"},
             "lists": [{"text": "Requirements", "content": "<li>C++</li><li>Linux</li>"}],
             "additionalPlain": "Benefits"}
    p = fetch_url(f"https://jobs.lever.co/acme/{UUID}", getter=_getter({lever_api: json.dumps(lever).encode()}))
    assert "C++" in p.text and "Requirements" in p.text and p.location == "NYC"
    ashby_api = "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"
    ashby = {"jobs": [{"id": "other", "title": "x"},
                      {"id": UUID, "title": "Scientist", "descriptionPlain": "Need MATLAB", "location": "SF"}]}
    p = fetch_url(f"https://jobs.ashbyhq.com/acme/{UUID}", getter=_getter({ashby_api: json.dumps(ashby).encode()}))
    assert p.title == "Scientist" and "MATLAB" in p.text


def test_fetch_smartrecruiters():
    api = "https://api.smartrecruiters.com/v1/companies/Acme/postings/7439999"
    data = {"name": "Tech", "jobAd": {"sections": {"jobDescription": {"title": "Job", "text": "<p>Solder boards</p>"},
                                                   "qualifications": {"title": "Qualifications", "text": "<ul><li>Python</li></ul>"}}}}
    p = fetch_url("https://jobs.smartrecruiters.com/Acme/7439999-tech", getter=_getter({api: json.dumps(data).encode()}))
    assert "Solder boards" in p.text and "Python" in p.text


def test_html_main_text_and_jsonld():
    html = """<html><head><title>Job</title><script>var x='ignore me';</script></head><body>
    <nav><a href=/>Home</a><a href=/jobs>Jobs</a><a href=/about>About</a></nav>
    <div class="cookie-banner">We use cookies to make things nice, please accept them all.</div>
    <div id="job-description"><h2>Requirements</h2>
      <p>You have experience with Python, NumPy, and lab instrumentation, plus good habits.</p>
      <ul><li>Experience with oscilloscopes, soldering, and test equipment in a lab.</li>
      <li>Comfort with Linux, Git, and writing clear, careful reports.</li></ul></div>
    <footer>Copyright, all rights reserved, privacy, terms, and more links here.</footer></body></html>"""
    text = html_to_text(html)
    assert "oscilloscopes" in text and "cookies" not in text and "ignore me" not in text and "Copyright" not in text
    jl = ('<html><script type="application/ld+json">{"@type":"JobPosting","title":"T",'
          '"hiringOrganization":{"name":"Org"},"description":"&lt;p&gt;Use MATLAB&lt;/p&gt;"}</script></html>')
    p = fetch._parse_html(jl)
    assert p.kind == "jsonld" and p.company == "Org" and "MATLAB" in p.text


def test_non_http_rejected():
    with pytest.raises(ValueError):
        fetch_url("file:///etc/passwd", getter=_getter({}))


def test_load_text_file(tmp_path):
    f = tmp_path / "p.txt"
    f.write_text("Senior Widget Engineer\n\nRequirements:\n- Python\n")
    p = load_file(f)
    assert p.kind == "file" and p.title == "Senior Widget Engineer"
