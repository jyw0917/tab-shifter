"""API 통합 테스트. 저작권 있는 샘플 없이, 테스트 안에서 작은 타브 PDF를 직접 만들어 검증한다.
실행: cd backend && python -m pytest -q
"""
import os
import tempfile
import threading
import time

import fitz
import pytest

os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="tabshift-test-")
os.environ["RATE_PER_MIN"] = "1000"

from fastapi.testclient import TestClient  # noqa: E402

from app import main, service  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def make_tab_pdf(notes, chord="E"):
    """6줄 타브 한 줄짜리 PDF. notes: [(x, 줄, 프렛), ...], 보표 위에 코드 이름 두 개."""
    doc = fitz.open()
    page = doc.new_page(width=400, height=200)
    ys = [100 + 5 * i for i in range(6)]
    for y in ys:
        page.draw_line((40, y), (380, y), width=0.5)
    page.draw_line((40, ys[0]), (40, ys[-1]), width=0.8)
    for x, string, fret in notes:
        y = ys[string - 1]
        page.draw_rect(fitz.Rect(x - 1, y - 2.5, x + 6, y + 2.5), color=None, fill=(1, 1, 1))
        page.insert_text((x, y + 1.8), str(fret), fontname="hebo", fontsize=5.4)
    page.insert_text((60, 80), chord, fontname="helv", fontsize=8.3)
    page.insert_text((200, 80), "A", fontname="helv", fontsize=8.3)
    return doc.tobytes()


E5 = [(60, 6, 0), (60, 5, 2), (60, 4, 2)]          # 개방 E5 파워코드
RIFF = [(120, 3, 2), (140, 4, 0), (160, 2, 3)]     # 4번줄 개방현이 들어간 리프


def upload(data, name="test.pdf"):
    return client.post("/api/analyze", files={"file": (name, data, "application/pdf")})


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200 and "TabShift" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_analyze_detects_tab_and_key():
    r = upload(make_tab_pdf(E5 + RIFF))
    assert r.status_code == 200
    j = r.json()
    assert j["supported"] == dict(tab=True, bass=False, keys=False) and j["reasons"]["tab"] is None and "기타 타브" in j["reasons"]["keys"]
    assert j["tab_staves"] == 1 and j["frets"] == 6 and j["chords"] == 2 and j["key"] == "E"


def test_pdf_work_runs_one_at_a_time(monkeypatch):
    up = upload(make_tab_pdf(E5 + RIFF)).json()
    busy, most, real = [], [], service.process

    def slow(*a, **k):
        busy.append(1)
        most.append(len(busy))
        time.sleep(0.05)
        try:
            return real(*a, **k)
        finally:
            busy.pop()

    monkeypatch.setattr(service, "process", slow)
    codes = []
    go = lambda n: codes.append(client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=n)).status_code)
    ts = [threading.Thread(target=go, args=(n,)) for n in (-3, -2, -1, 1, 2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes == [200] * 5 and len(most) == 5 and max(most) == 1


def test_too_many_waiting_is_refused_then_recovers(monkeypatch):
    data = make_tab_pdf(E5 + RIFF)
    monkeypatch.setattr(main, "MAX_WAITING", 0)
    r = upload(data)
    assert r.status_code == 503 and "잠시 후" in r.json()["detail"]
    monkeypatch.setattr(main, "MAX_WAITING", 15)
    assert upload(data).status_code == 200  # 차례표가 새지 않는다


def test_capo_keeps_score_and_adds_label():
    up = upload(make_tab_pdf(E5 + RIFF)).json()
    req = dict(upload_id=up["upload_id"], semitones=3, capo=True)
    j = client.post("/api/transpose", json=req).json()
    assert j["capo"] == 3 and j["key"] == {"original": "E", "target": "G"} and j["notation"]["status"] == "capo"
    assert not j["chords"] and not j["counts"].get("frets") and j["filename"] == "test_+3_카포3.pdf"
    doc = fitz.open("pdf", client.get(f"/api/jobs/{j['job_id']}/download").content)
    assert "Capo 3" in doc[0].get_text()
    assert client.post("/api/transpose", json=dict(req, semitones=-1)).status_code == 422


def test_capo_moves_notes_past_last_fret():
    up = upload(make_tab_pdf(E5 + [(120, 2, 20), (140, 1, 17)])).json()  # 카포 3 + 20 = 23프렛
    req = dict(upload_id=up["upload_id"], semitones=3, capo=True)
    j = client.post("/api/transpose", json=req).json()
    assert j["counts"]["frets"] == 1 and "2번줄 20 → 1번줄 15" in j["issues"][0]["text"]
    assert not client.post("/api/transpose", json=dict(req, max_fret=24)).json()["counts"].get("frets")


def test_capo_adds_to_capo_already_on_score():
    doc = fitz.open("pdf", make_tab_pdf(E5 + RIFF))
    doc[0].insert_text((40, 20), "Capo: 2", fontname="tiro", fontsize=9)
    up = upload(doc.tobytes()).json()
    assert up["capo"] == 2
    assert client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=3, capo=True)).json()["capo"] == 5


def test_transpose_down_two_end_to_end():
    up = upload(make_tab_pdf(E5 + RIFF)).json()
    r = client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=-2))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["key"] == {"original": "E", "target": "D"}
    assert j["chords"] == {"E": "D", "A": "G"}
    c = j["counts"]
    assert c["frets"] == 6
    assert c["octave"] == 3          # E5 → 옥타브 위 D5
    assert c["relocated"] >= 1       # 4번줄 0 → 다른 줄
    assert not c.get("failed")

    pdf = client.get(f"/api/jobs/{j['job_id']}/download")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "attachment" in pdf.headers["content-disposition"]
    marked = client.get(f"/api/jobs/{j['job_id']}/download?marked=1")
    assert marked.status_code == 200
    png = client.get(f"/api/preview/{j['job_id']}/result/1")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")


def test_transpose_up_keeps_strings():
    up = upload(make_tab_pdf(RIFF)).json()
    j = client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=2)).json()
    assert j["counts"]["frets"] == 3 and not j["counts"].get("relocated")


def test_rejects_non_pdf():
    r = client.post("/api/analyze", files={"file": ("a.pdf", b"hello", "application/pdf")})
    assert r.status_code == 415


def test_scanned_like_pdf_reports_reason():
    doc = fitz.open()
    doc.new_page()
    j = upload(doc.tobytes()).json()
    assert not any(j["supported"].values()) and all("스캔" in r for r in j["reasons"].values())


def test_pdf_without_tab_reports_reason():
    doc = fitz.open()
    doc.new_page().insert_text((50, 50), "Hello world", fontname="helv")
    j = upload(doc.tobytes()).json()
    assert not any(j["supported"].values()) and "타브" in j["reasons"]["tab"] and "오선" in j["reasons"]["keys"]


@pytest.mark.parametrize("semi", [0, 7, -7])
def test_invalid_semitones(semi):
    up = upload(make_tab_pdf(RIFF)).json()
    r = client.post("/api/transpose", json=dict(upload_id=up["upload_id"], semitones=semi))
    assert r.status_code == 422


def test_bad_ids_are_404():
    assert client.get("/api/jobs/../../etc/download").status_code == 404
    assert client.get("/api/jobs/" + "0" * 32 + "/download").status_code == 404
    assert client.get("/api/preview/" + "0" * 32 + "/result/1").status_code == 404
    r = client.post("/api/transpose", json=dict(upload_id="nope", semitones=1))
    assert r.status_code == 404


def age(d, seconds):
    for f in d.iterdir():
        os.utime(str(f), (time.time() - seconds,) * 2)


def test_expired_files_deleted_without_any_request():
    old = main.STORAGE / upload(make_tab_pdf(E5)).json()["upload_id"]
    new = main.STORAGE / upload(make_tab_pdf(E5)).json()["upload_id"]
    other = main.STORAGE / "not-ours"
    other.mkdir()
    (other / "keep.txt").write_text("x")
    age(old, main.TTL + 10)
    age(other, main.TTL + 10)
    with TestClient(app):  # 서버 시작만 하고 요청은 보내지 않는다
        end = time.time() + 5
        while old.exists() and time.time() < end:
            time.sleep(0.05)
    assert not old.exists()
    assert new.exists() and other.exists()


def test_preview_does_not_extend_lifetime():
    uid = upload(make_tab_pdf(E5)).json()["upload_id"]
    d = main.STORAGE / uid
    age(d, main.TTL - 60)
    assert client.get(f"/api/preview/{uid}/original/1").status_code == 200  # 새 그림 파일이 생긴다
    age_left = main.TTL + 10
    os.utime(str(d / "original.pdf"), (time.time() - age_left,) * 2)
    assert client.get(f"/api/preview/{uid}/original/1").status_code == 404  # 지우기 전이라도 만료면 막는다
    main.cleanup()
    assert not d.exists()
