"""TabShift 웹 서버 (FastAPI). 화면(static/)과 API를 한 서버에서 제공한다.

API
  POST /api/analyze                   PDF 업로드 → 악보 종류별 지원 여부·페이지·보표 수·원키 추정
  POST /api/transpose                 {upload_id, semitones, kind(tab|bass|keys), max_fret, capo} → 변환 결과·리포트
  GET  /api/jobs/{job_id}/download    결과 PDF 다운로드 (?marked=1 이면 변경 표시본)
  GET  /api/preview/{id}/{which}/{n}  페이지 미리보기 PNG (which: original | result | marked)

업로드·결과 파일은 STORAGE_DIR에 저장하고 FILE_TTL_SECONDS(기본 1시간)가 지나면
요청이 없어도 1분마다 도는 정리 작업이 삭제한다. 서버를 켤 때도 밀린 것을 바로 지운다.
"""
import bisect
import itertools
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Literal, Optional

import fitz
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .engine import Unsupported, analyze, process, transpose_notation

BASE = Path(__file__).resolve().parent
STORAGE = Path(os.environ.get("STORAGE_DIR", BASE.parent / "data"))
MAX_MB = int(os.environ.get("MAX_FILE_MB", "20"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "30"))
TTL = int(os.environ.get("FILE_TTL_SECONDS", "3600"))
RATE_PER_MIN = int(os.environ.get("RATE_PER_MIN", "20"))
MAX_WAITING = int(os.environ.get("MAX_WAITING", "15"))
CLEANUP_EVERY = min(60, max(1, TTL))  # 초
KIND_NAMES = dict(tab="기타 타브", bass="베이스 타브", keys="건반 오선지")
FRETS = dict(tab=(22, 21, 24), bass=(20, 21, 22, 24))  # 맨 앞이 기본값
NOT_FINALE = "이 악보의 음표는 아직 읽을 수 없습니다. 건반 악보는 Finale로 만든 PDF의 높은음·낮은음자리표만 지원합니다."
ID_RE = re.compile(r"^[0-9a-f]{32}$")
log = logging.getLogger("uvicorn.error")

STORAGE.mkdir(parents=True, exist_ok=True)
# ---------------------------------------------------------------- 공통


def expired(d: Path) -> bool:
    """폴더 안에서 가장 오래된 파일 기준. 폴더 수정 시각은 미리보기 그림이 생길 때마다 갱신돼서 쓰지 않는다."""
    born = min((f.stat().st_mtime for f in d.iterdir()), default=d.stat().st_mtime)
    return time.time() - born > TTL


def cleanup():
    """TTL이 지난 업로드·결과 폴더 삭제. 이 서버가 만든 폴더(32자리 ID)만 건드린다."""
    for d in STORAGE.iterdir():
        try:
            if ID_RE.match(d.name) and d.is_dir() and expired(d):
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def cleanup_loop(stop: threading.Event):
    while True:
        try:
            cleanup()
        except Exception:
            log.exception("임시 파일 정리 실패 (다음 차례에 다시 시도)")
        if stop.wait(CLEANUP_EVERY):
            return


@asynccontextmanager
async def lifespan(_app):
    stop = threading.Event()
    threading.Thread(target=cleanup_loop, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="TabShift", docs_url=None, redoc_url=None, lifespan=lifespan)

_hits = defaultdict(deque)
_hits_lock = threading.Lock()


def rate_limit(request: Request):
    """IP당 분당 요청 수 제한 (단일 서버용 간단 구현)."""
    ip = request.client.host if request.client else "?"
    now = time.time()
    with _hits_lock:
        q = _hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= RATE_PER_MIN:
            raise HTTPException(429, "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.")
        q.append(now)


_turn = threading.Condition()
_queue = []  # 기다리는 차례표 (급한 정도, 번호). 맨 앞이 다음 차례
_tickets = itertools.count()
_working = False


@contextmanager
def pdf_turn(quick=False):
    """PDF 작업은 한 번에 하나씩, 온 순서대로. PyMuPDF는 여러 스레드에서 동시에 쓰는 것을 지원하지 않는다.

    quick: 금방 끝나는 일(분석·미리보기)은 긴 변환보다 먼저 처리한다. 먼저 끝난 사람이 남의 변환을 기다리지 않게.
    차례를 기다리는 요청이 MAX_WAITING을 넘으면 서버 전체가 멈추지 않게 바로 돌려보낸다.
    """
    global _working
    with _turn:
        if len(_queue) >= MAX_WAITING:
            raise HTTPException(503, "지금 사용하는 사람이 많습니다. 잠시 후 다시 시도해 주세요.")
        me = (0 if quick else 1, next(_tickets))
        bisect.insort(_queue, me)
        _turn.wait_for(lambda: not _working and _queue[0] == me)
        _queue.pop(0)
        _working = True
    try:
        yield
    finally:
        with _turn:
            _working = False
            _turn.notify_all()


def folder(item_id: str) -> Path:
    if not ID_RE.match(item_id):
        raise HTTPException(404, "찾을 수 없습니다.")
    d = STORAGE / item_id
    if not d.is_dir() or expired(d):
        raise HTTPException(404, "파일이 만료되었거나 없습니다. 다시 업로드해 주세요.")
    return d


def read_meta(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def write_meta(d: Path, meta: dict):
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- API


@app.post("/api/analyze")
def api_analyze(request: Request, file: UploadFile = File(...)):
    rate_limit(request)
    data = file.file.read(MAX_MB * 1024 * 1024 + 1)
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"파일이 너무 큽니다. 최대 {MAX_MB}MB까지 올릴 수 있습니다.")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "PDF 파일만 올릴 수 있습니다.")
    with pdf_turn(quick=True):
        return analyze_upload(data, file.filename)


def analyze_upload(data: bytes, filename):
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise HTTPException(422, "PDF를 열 수 없습니다. 파일이 손상되었을 수 있습니다.")
    if doc.needs_pass:
        raise HTTPException(422, "암호가 걸린 PDF는 변환할 수 없습니다.")
    if doc.page_count > MAX_PAGES:
        raise HTTPException(413, f"페이지가 너무 많습니다. 최대 {MAX_PAGES}페이지까지 변환할 수 있습니다.")
    doc.close()

    upload_id = uuid.uuid4().hex
    d = STORAGE / upload_id
    d.mkdir()
    (d / "original.pdf").write_bytes(data)
    try:
        info = analyze(str(d / "original.pdf"))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(422, "악보를 분석하지 못했습니다.")
    name = Path(filename or "악보.pdf").stem[:80]
    write_meta(d, dict(filename=name, analysis=info))

    return dict(upload_id=upload_id, filename=name, reasons={k: refuse(info, k) for k in KIND_NAMES}, **info)


def refuse(info: dict, kind: str):
    """이 악보를 그 종류로 변환할 수 없는 이유. 변환할 수 있으면 None."""
    if info["supported"][kind]:
        return None
    if not info["has_text"]:
        return "글자 정보가 없는 PDF입니다(스캔·사진 악보). 지금은 악보 프로그램에서 내보낸 PDF만 지원합니다."
    other = next((k for k in KIND_NAMES if info["supported"][k]), None)
    if other:
        what = dict(tab="6줄 기타 타브 악보", bass="4줄 베이스 타브 악보", keys="타브가 없는 오선지 악보")[other]
        return f"{what}입니다. 악보 종류를 ‘{KIND_NAMES[other]}’로 바꿔 주세요."
    if kind != "keys":
        return f"타브 악보를 찾지 못했습니다. {6 if kind == 'tab' else 4}줄 타브가 있는 악보인지 확인해 주세요."
    if info["note_staves"]:
        return NOT_FINALE
    return "오선지 악보를 찾지 못했습니다. 다섯 줄 오선이 있는 악보인지 확인해 주세요."


class TransposeReq(BaseModel):
    upload_id: str
    semitones: int
    kind: Literal["tab", "bass", "keys"] = "tab"
    max_fret: Optional[int] = None
    capo: bool = False


def convert_notation(d: Path, semitones: int, analysis: dict):
    """타브 악보의 오선보 변환을 시도한다. → (타브 변환에 쓸 PDF, 상태, 코드 표기 설정 plan·plans)

    실패하거나, 옮긴 뒤 타브 숫자·코드 수가 달라지면 원본 오선보를 그대로 둔다.
    """
    src, mid = d / "original.pdf", d / "notation.pdf"
    try:
        r = transpose_notation(str(src), str(mid), semitones)
        if r is None:
            return src, dict(status="none"), {}
        after = analyze(str(mid))
        if any(after[k] != analysis[k] for k in ("frets", "chords", "tab_staves")):
            raise Unsupported("타브·코드 수가 달라짐")
        return mid, dict(status="done", notes=r["notes"], warnings=r["warnings"]), dict(plan=r["plan"], plans=r["plans"])
    except Unsupported as e:
        log.info("오선보 변환 안 함: %s", e)
    except Exception:
        log.exception("오선보 변환 실패")
    return src, dict(status="unsupported"), {}


def convert_keys(d: Path, semitones: int, analysis: dict):
    """건반 악보의 오선보를 옮긴다. 오선보가 전부라서 못 옮기면 결과를 내지 않고 이유를 알린다."""
    src, mid = d / "original.pdf", d / "notation.pdf"
    try:
        r = transpose_notation(str(src), str(mid), semitones, strict=True)
    except Unsupported as e:
        log.info("건반 악보 변환 안 함: %s", e)
        raise HTTPException(422, NOT_FINALE)
    after = analyze(str(mid))
    if any(after[k] != analysis[k] for k in ("notes", "note_staves")):
        log.info("건반 악보 변환 안 함: 음표 수가 달라짐")
        raise HTTPException(422, "이 악보는 안전하게 옮길 수 없습니다. 다른 악보로 시도해 주세요.")
    note = dict(status="done", notes=r["notes"], warnings=r["warnings"], missed=r["missed"], sig=r["sig"],
                chords_lost=max(0, analysis["chords"] - after["chords"]))
    return mid, note, dict(plan=r["plan"], plans=r["plans"])


@app.post("/api/transpose")
def api_transpose(req: TransposeReq, request: Request):
    rate_limit(request)
    if req.semitones == 0 or not -6 <= req.semitones <= 6:
        raise HTTPException(422, "키 변경은 -6 ~ +6 사이에서 0이 아닌 값으로 골라 주세요.")
    allowed = FRETS.get(req.kind, FRETS["tab"])
    if req.max_fret is not None and req.max_fret not in allowed:
        raise HTTPException(422, f"최대 프렛은 {', '.join(map(str, sorted(allowed)))} 중에서 골라 주세요.")
    if req.capo and req.kind != "tab":
        raise HTTPException(422, "카포는 기타 타브 악보에서만 쓸 수 있습니다.")
    if req.capo and req.semitones < 0:
        raise HTTPException(422, "카포는 키를 올릴 때만 쓸 수 있습니다.")
    src = folder(req.upload_id)
    meta = read_meta(src)
    reason = refuse(meta["analysis"], req.kind)
    if reason:
        raise HTTPException(422, reason)
    if req.capo and meta["analysis"]["bass_frets"]:
        raise HTTPException(422, "베이스 타브가 함께 있는 악보에는 카포를 쓸 수 없습니다. 카포를 끄고 변환해 주세요.")
    with pdf_turn():
        return convert(req, src, meta)


def convert(req: TransposeReq, src: Path, meta: dict):
    job_id = uuid.uuid4().hex
    d = STORAGE / job_id
    d.mkdir()
    shutil.copy(src / "original.pdf", d / "original.pdf")
    try:
        t0 = time.time()
        src_pdf = d / "original.pdf"
        if req.kind == "keys":
            src_pdf, notation, spelling = convert_keys(d, req.semitones, meta["analysis"])
        elif req.capo:  # 악보는 그대로, 카포만 끼운다
            notation, spelling = dict(status="capo"), dict(capo=req.semitones)
        else:
            src_pdf, notation, spelling = convert_notation(d, req.semitones, meta["analysis"])
        frets = {k: v[0] for k, v in FRETS.items()}
        if req.max_fret and req.kind in frets:
            frets[req.kind] = req.max_fret
        opts = dict(max_fret=frets["tab"], bass_fret=frets["bass"], **spelling)
        result = process(str(src_pdf), req.semitones, str(d / "result.pdf"), marked=str(d / "marked.pdf"), **opts)
        if meta["analysis"].get("targets"):
            result["key"] = dict(original=meta["analysis"]["key"], target=meta["analysis"]["targets"][str(req.semitones)])
        elapsed = round(time.time() - t0, 2)
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    except Exception:
        log.exception("변환 실패")
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(500, "변환 중 오류가 났습니다. 다른 악보로 시도해 주세요.")

    sign = f"{req.semitones:+d}" + (f"_카포{result['capo']}" if req.capo else "")
    write_meta(d, dict(filename=meta["filename"], sign=sign, semitones=req.semitones, result=result))
    return dict(
        job_id=job_id,
        kind=req.kind,
        semitones=req.semitones,
        pages=meta["analysis"]["pages"],
        elapsed=elapsed,
        filename=f"{meta['filename']}_{sign}.pdf",
        counts=result["counts"],
        key=result["key"],
        notation=notation,
        capo=result["capo"],
        chords=result["chords"],
        issues=result["issues"][:500],
        issues_total=len(result["issues"]),
    )


@app.get("/api/jobs/{job_id}/download")
def api_download(job_id: str, marked: int = 0):
    d = folder(job_id)
    meta = read_meta(d)
    name = f"{meta['filename']}_{meta['sign']}{'_변경표시' if marked else ''}.pdf"
    path = d / ("marked.pdf" if marked else "result.pdf")
    return FileResponse(path, media_type="application/pdf", filename=name)


@app.get("/api/preview/{item_id}/{which}/{page}")
def api_preview(item_id: str, which: str, page: int):
    if which not in ("original", "result", "marked"):
        raise HTTPException(404, "찾을 수 없습니다.")
    d = folder(item_id)
    pdf = d / f"{which}.pdf"
    if not pdf.exists():
        raise HTTPException(404, "찾을 수 없습니다.")
    cache = d / f"prev_{which}_{page}.png"
    if not cache.exists():
        with pdf_turn(quick=True):
            if not cache.exists():  # 기다리는 동안 다른 요청이 만들었을 수 있다
                doc = fitz.open(str(pdf))
                if not 1 <= page <= doc.page_count:
                    raise HTTPException(404, "페이지가 없습니다.")
                png = doc[page - 1].get_pixmap(matrix=fitz.Matrix(1.6, 1.6)).tobytes("png")
                part = d / f"{uuid.uuid4().hex}.part"  # 다 쓴 뒤 이름을 바꿔 반쪽짜리 그림이 나가지 않게
                part.write_bytes(png)
                part.replace(cache)
    return Response(cache.read_bytes(), media_type="image/png", headers={"Cache-Control": "private, max-age=600"})


@app.get("/api/health")
def health():
    return {"ok": True}


class FreshStatic(StaticFiles):
    """업데이트한 화면이 바로 보이게, 브라우저가 매번 바뀌었는지 확인하도록 한다."""

    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


app.mount("/", FreshStatic(directory=str(BASE / "static"), html=True), name="static")
