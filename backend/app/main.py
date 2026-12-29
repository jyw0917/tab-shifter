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

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .service import MAX_MB, ScoreError, analyze_upload, check_request, check_score, convert, page_png, read_meta, result_name

BASE = Path(__file__).resolve().parent
STORAGE = Path(os.environ.get("STORAGE_DIR", BASE.parent / "data"))
TTL = int(os.environ.get("FILE_TTL_SECONDS", "3600"))
RATE_PER_MIN = int(os.environ.get("RATE_PER_MIN", "20"))
MAX_WAITING = int(os.environ.get("MAX_WAITING", "15"))
CLEANUP_EVERY = min(60, max(1, TTL))  # 초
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

@app.exception_handler(ScoreError)
async def score_error(_request, e: ScoreError):
    return JSONResponse(dict(detail=e.detail), status_code=e.status)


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
        return analyze_upload(data, file.filename, STORAGE)


class TransposeReq(BaseModel):
    upload_id: str
    semitones: int
    kind: Literal["tab", "bass", "keys"] = "tab"
    max_fret: Optional[int] = None
    capo: bool = False


@app.post("/api/transpose")
def api_transpose(req: TransposeReq, request: Request):
    rate_limit(request)
    check_request(req)
    src = folder(req.upload_id)
    check_score(req, read_meta(src)["analysis"])
    with pdf_turn():
        return convert(req, src, STORAGE)


@app.get("/api/jobs/{job_id}/download")
def api_download(job_id: str, marked: int = 0):
    d = folder(job_id)
    path = d / ("marked.pdf" if marked else "result.pdf")
    return FileResponse(path, media_type="application/pdf", filename=result_name(d, bool(marked)))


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
                png = page_png(pdf, page)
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
