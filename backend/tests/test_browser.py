"""GitHub Pages 배포판: 브라우저 창구(browser.py)와 정적 사이트 묶음(build_pages.py)."""
import json
import subprocess
import sys
from pathlib import Path

import fitz
import pytest

from app import browser
from test_api import E5, make_tab_pdf

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(browser, "STORAGE", tmp_path / "scores")


def call(op, data=None, **args):
    ok, r = browser.call(op, json.dumps(args), data)
    return ok, json.loads(r) if ok and isinstance(r, str) else r


def test_whole_flow_and_only_latest_files_kept():
    pdf = make_tab_pdf(E5)
    assert call("analyze", pdf, filename="옛 악보.pdf")[0]
    ok, up = call("analyze", pdf, filename="내 악보.pdf")
    assert ok and up["reasons"]["tab"] is None
    for n in (1, 2):
        ok, job = call("transpose", upload_id=up["upload_id"], kind="tab", semitones=n, max_fret=22, capo=False)
        assert ok and job["counts"]["frets"] > 0
    assert {d.name for d in browser.STORAGE.iterdir()} == {up["upload_id"], job["job_id"]}
    assert call("name", job_id=job["job_id"], marked=True) == (True, "내 악보_+2_변경표시.pdf")
    ok, out = call("file", job_id=job["job_id"], marked=False)
    assert ok and fitz.open("pdf", out).page_count == job["pages"]
    ok, png = call("preview", job_id=job["job_id"], which="result", page=1)
    assert ok and png.startswith(b"\x89PNG")


def test_problems_come_back_as_messages():
    assert call("analyze", b"hello", filename="a.pdf") == (False, "PDF나 사진(JPG, PNG) 파일만 올릴 수 있습니다.")
    _, up = call("analyze", make_tab_pdf(E5), filename="a.pdf")
    ok, msg = call("transpose", upload_id=up["upload_id"], kind="keys", semitones=1, max_fret=None, capo=False)
    assert not ok and "기타 타브" in msg
    ok, msg = call("transpose", upload_id="없는것", kind="tab", semitones=1, max_fret=None, capo=False)
    assert not ok and "새로고침" in msg


def test_browser_modules_do_not_need_the_server():
    code = "import sys; sys.modules['fastapi'] = sys.modules['pydantic'] = None; import app.browser"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT / "backend")


def test_build_has_everything_the_page_asks_for(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT))
    import build_pages
    monkeypatch.setattr(build_pages, "DIST", tmp_path / "dist")
    build_pages.build("abc")
    dist = tmp_path / "dist"
    page = (dist / "index.html").read_text(encoding="utf-8")
    assert 'data-engine="browser"' in page and page.count("?v=abc") == 3 and '="/' not in page
    listed = (dist / "worker.js").read_text(encoding="utf-8").split("FILES = [")[1].split("]")[0]
    assert json.loads(f"[{listed}]") == build_pages.PY
    assert all((dist / "py" / f).exists() for f in build_pages.PY)
