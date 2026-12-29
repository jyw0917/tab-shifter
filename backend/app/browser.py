"""브라우저 안(Pyodide)에서 도는 창구. static/worker.js가 부른다. 파일은 그 탭의 메모리에만 있다."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

from .service import (MAX_MB, ScoreError, analyze_upload, check_request, check_score, convert, log, page_png,
                      read_meta, result_name)

STORAGE = Path("/scores")
on_progress = None  # worker.js가 넣는 함수(끝난 쪽, 전체 쪽)


def keep_only(kind: str, name: str):
    """휴대폰 메모리를 아끼려고 올린 악보와 결과를 하나씩만 남긴다."""
    for d in STORAGE.iterdir():
        if d.name != name and (d / "result.pdf").exists() == (kind == "job"):
            shutil.rmtree(d, ignore_errors=True)


def do_analyze(data, filename):
    data = bytes(data)
    if len(data) > MAX_MB * 1024 * 1024:
        raise ScoreError(413, f"파일이 너무 큽니다. 최대 {MAX_MB}MB까지 올릴 수 있습니다.")
    if not data.startswith(b"%PDF"):
        raise ScoreError(415, "PDF 파일만 올릴 수 있습니다.")
    info = analyze_upload(data, filename, STORAGE)
    keep_only("upload", info["upload_id"])
    return info


def do_transpose(**req):
    req = SimpleNamespace(**req)
    src = STORAGE / req.upload_id
    check_request(req)
    check_score(req, read_meta(src)["analysis"])
    job = convert(req, src, STORAGE, on_progress)
    keep_only("job", job["job_id"])
    return job


def do_preview(job_id, which, page):
    return page_png(STORAGE / job_id / f"{which}.pdf", page)


def do_file(job_id, marked):
    d = STORAGE / job_id
    return (d / ("marked.pdf" if marked else "result.pdf")).read_bytes()


def do_name(job_id, marked):
    return result_name(STORAGE / job_id, marked)


def call(op: str, args: str, data=None):
    """→ (성공 여부, 결과). 결과는 bytes면 그대로, 아니면 JSON 글자."""
    STORAGE.mkdir(parents=True, exist_ok=True)
    try:
        kw = json.loads(args)
        if data is not None:
            kw["data"] = data
        r = dict(analyze=do_analyze, transpose=do_transpose, preview=do_preview, file=do_file, name=do_name)[op](**kw)
        return True, r if isinstance(r, bytes) else json.dumps(r, ensure_ascii=False)
    except ScoreError as e:
        return False, e.detail
    except Exception:
        log.exception("브라우저 변환 오류")
        return False, "처리 중 오류가 났습니다. 새로고침한 뒤 다시 시도해 주세요."
