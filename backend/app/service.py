"""악보 분석·변환 절차. 서버(main.py)와 브라우저(browser.py)가 똑같이 쓴다. 웹 프레임워크에 기대지 않는다.

파일은 storage 아래 32자리 ID 폴더에 둔다: original.pdf, result.pdf, marked.pdf, meta.json
"""
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path

import fitz

from .engine import Unsupported, analyze, look_images, process, transpose_images, transpose_notation
from .engine.notation import choose_interval
from .engine.photo import photo_kind, photo_to_pdf
from .engine.transpose import signature_key

MAX_MB = int(os.environ.get("MAX_FILE_MB", "20"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "30"))
KIND_NAMES = dict(tab="기타 타브", bass="베이스 타브", keys="건반 오선지")
FRETS = dict(tab=(22, 21, 24), bass=(20, 21, 22, 24))  # 맨 앞이 기본값
NOT_FINALE = "이 악보의 음표는 아직 읽을 수 없습니다. 건반 악보는 Finale로 만든 PDF의 높은음·낮은음자리표만 지원합니다."
COARSE = 11.5  # 오선 한 칸이 이보다 적은 점이면(약 170dpi 아래) 틀린 곳이 늘어난다. 8점 아래면 읽지 않는다
BLURRY = "그림이 흐리거나 기울어져 있어서 음표를 믿을 만큼 읽지 못했습니다. 더 선명한 악보 파일로 시도해 주세요."
log = logging.getLogger("uvicorn.error")


class ScoreError(Exception):
    """사용자에게 그대로 보여 줄 안내."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def read_meta(d: Path) -> dict:
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))


def write_meta(d: Path, meta: dict):
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def analyze_upload(data: bytes, filename, storage: Path):
    if photo_kind(data):
        try:
            data = photo_to_pdf(data)
        except Exception:
            raise ScoreError(422, "사진을 열 수 없습니다. 파일이 손상되었거나 너무 클 수 있습니다.")
    elif not data.startswith(b"%PDF"):
        raise ScoreError(415, "PDF나 사진(JPG, PNG) 파일만 올릴 수 있습니다.")
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        raise ScoreError(422, "PDF를 열 수 없습니다. 파일이 손상되었을 수 있습니다.")
    if doc.needs_pass:
        raise ScoreError(422, "암호가 걸린 PDF는 변환할 수 없습니다.")
    if doc.page_count > MAX_PAGES:
        raise ScoreError(413, f"페이지가 너무 많습니다. 최대 {MAX_PAGES}페이지까지 변환할 수 있습니다.")
    doc.close()

    upload_id = uuid.uuid4().hex
    d = storage / upload_id
    d.mkdir()
    (d / "original.pdf").write_bytes(data)
    try:
        info = analyze(str(d / "original.pdf"))
        info["image"] = None
        if not info["note_staves"] and not info["tab_staves"]:
            add_image_info(info, str(d / "original.pdf"))
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise ScoreError(422, "악보를 분석하지 못했습니다.")
    name = Path(filename or "악보.pdf").stem[:80]
    write_meta(d, dict(filename=name, analysis=info))

    return dict(upload_id=upload_id, filename=name, reasons={k: refuse(info, k) for k in KIND_NAMES}, **info)


def add_image_info(info: dict, path: str):
    """글자 대신 그림으로 된 악보인지 본다. info["image"]: None(아님) / "keys"(옮길 수 있음) / "tab"(그림 타브) / "blurry"(너무 흐림)"""
    look = look_images(path)
    if look is None:
        return
    info["image"] = "tab" if look["tabs"] else "blurry" if look["dots"] < 8 and not look["bold"] else "keys"
    if info["image"] == "keys":
        info["coarse"] = look["dots"] < COARSE or look["tilt"] > 1
        info["supported"] = dict(tab=False, bass=False, keys=True)
        info.update(image_keys(look["sig"]))


def image_keys(sig: int, order=()):
    """조표로 정한 원키와 바뀔 키. order는 읽은 코드 차례: 첫·끝 코드가 모두 나란한 단조면 단조로 본다."""
    minor = bool(order) and all(c.split("/")[0].startswith(signature_key(sig, True)) and "maj" not in c for c in (order[0], order[-1]))
    return dict(key=signature_key(sig, minor), targets={n: signature_key(sig + choose_interval(sig, n)[1], minor) for n in range(-6, 7) if n})


def refuse(info: dict, kind: str):
    """이 악보를 그 종류로 변환할 수 없는 이유. 변환할 수 있으면 None."""
    if info["supported"][kind]:
        return None
    if info.get("image") == "keys":
        return "그림으로 된 오선지 악보입니다. 악보 종류를 ‘건반 오선지’로 바꿔 주세요."
    if info.get("image") == "tab":
        return "그림으로 된 타브 악보는 아직 바꿀 수 없습니다. 악보 프로그램에서 내보낸 타브 PDF로 시도해 주세요."
    if info.get("image") == "blurry":
        return BLURRY
    if not info["has_text"]:
        return "악보를 읽지 못했습니다. 스캔·사진 악보라면 오선이 반듯하고 선명해야 합니다."
    other = next((k for k in KIND_NAMES if info["supported"][k]), None)
    if other:
        what = dict(tab="6줄 기타 타브 악보", bass="4줄 베이스 타브 악보", keys="타브가 없는 오선지 악보")[other]
        return f"{what}입니다. 악보 종류를 ‘{KIND_NAMES[other]}’로 바꿔 주세요."
    if kind != "keys":
        return f"타브 악보를 찾지 못했습니다. {6 if kind == 'tab' else 4}줄 타브가 있는 악보인지 확인해 주세요."
    if info["note_staves"]:
        return NOT_FINALE
    return "오선지 악보를 찾지 못했습니다. 다섯 줄 오선이 있는 악보인지 확인해 주세요."


def check_request(req):
    """req: semitones, kind, max_fret, capo를 가진 객체."""
    if req.semitones == 0 or not -6 <= req.semitones <= 6:
        raise ScoreError(422, "키 변경은 -6 ~ +6 사이에서 0이 아닌 값으로 골라 주세요.")
    allowed = FRETS.get(req.kind, FRETS["tab"])
    if req.max_fret is not None and req.max_fret not in allowed:
        raise ScoreError(422, f"최대 프렛은 {', '.join(map(str, sorted(allowed)))} 중에서 골라 주세요.")
    if req.capo and req.kind != "tab":
        raise ScoreError(422, "카포는 기타 타브 악보에서만 쓸 수 있습니다.")
    if req.capo and req.semitones < 0:
        raise ScoreError(422, "카포는 키를 올릴 때만 쓸 수 있습니다.")


def check_score(req, analysis: dict):
    reason = refuse(analysis, req.kind)
    if reason:
        raise ScoreError(422, reason)
    if req.capo and analysis["bass_frets"]:
        raise ScoreError(422, "베이스 타브가 함께 있는 악보에는 카포를 쓸 수 없습니다. 카포를 끄고 변환해 주세요.")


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
        return mid, dict(status="done", notes=r["notes"], warnings=r["warnings"]), dict(plan=r["plan"], plans=r["plans"], tunings=r["tunings"])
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
        raise ScoreError(422, NOT_FINALE)
    after = analyze(str(mid))
    if any(after[k] != analysis[k] for k in ("notes", "note_staves")):
        log.info("건반 악보 변환 안 함: 음표 수가 달라짐")
        raise ScoreError(422, "이 악보는 안전하게 옮길 수 없습니다. 다른 악보로 시도해 주세요.")
    note = dict(status="done", notes=r["notes"], warnings=r["warnings"], missed=r["missed"], sig=r["sig"],
                chords_lost=max(0, analysis["chords"] - after["chords"]))
    return mid, note, dict(plan=r["plan"], plans=r["plans"])


def convert_images(d: Path, semitones: int, progress=None):
    """그림 악보를 옮겨 result.pdf와 (확인할 곳이 있으면) marked.pdf를 만든다. → (결과, 오선보 상태)"""
    try:
        r = transpose_images(str(d / "original.pdf"), str(d / "result.pdf"), semitones, marked=str(d / "marked.pdf"), progress=progress)
    except Unsupported as e:
        log.info("그림 악보 변환 안 함: %s", e)
        raise ScoreError(422, "이 그림 악보는 바꿀 수 없습니다. 높은음·낮은음자리표만 있는 악보를 지원합니다.")
    if not r["notes"] or len(r["issues"]) > max(10, .1 * r["notes"]):
        raise ScoreError(422, BLURRY)
    issues = [dict(page=q["page"], kind="unsure", text=q["text"]) for q in r["issues"]]
    key = image_keys(r["sig"][0], r["order"])
    result = dict(counts=dict(chords=r["chords"], unsure=len(issues)), chords=r["names"], issues=issues, capo=None,
                  key=dict(original=key["key"], target=key["targets"][semitones]))
    return result, dict(status="done", image=True, notes=r["notes"], warnings=0, missed=0, sig=r["sig"], chords_lost=0, unread=r["pages"])


def convert(req, src: Path, storage: Path, progress=None):
    meta = read_meta(src)
    job_id = uuid.uuid4().hex
    d = storage / job_id
    d.mkdir()
    shutil.copy(src / "original.pdf", d / "original.pdf")
    try:
        t0 = time.time()
        src_pdf, image = d / "original.pdf", meta["analysis"].get("image")
        if image:
            result, notation = convert_images(d, req.semitones, progress)
            notation["coarse"] = meta["analysis"]["coarse"]
        elif req.kind == "keys":
            src_pdf, notation, spelling = convert_keys(d, req.semitones, meta["analysis"])
        elif req.capo:  # 악보는 그대로, 카포만 끼운다
            notation, spelling = dict(status="capo"), dict(capo=req.semitones)
        else:
            src_pdf, notation, spelling = convert_notation(d, req.semitones, meta["analysis"])
        if not image:
            frets = {k: v[0] for k, v in FRETS.items()}
            if req.max_fret and req.kind in frets:
                frets[req.kind] = req.max_fret
            opts = dict(max_fret=frets["tab"], bass_fret=frets["bass"], **spelling)
            result = process(str(src_pdf), req.semitones, str(d / "result.pdf"), marked=str(d / "marked.pdf"), **opts)
            if meta["analysis"].get("targets"):
                result["key"] = dict(original=meta["analysis"]["key"], target=meta["analysis"]["targets"][str(req.semitones)])
        elapsed = round(time.time() - t0, 2)
    except ScoreError:
        shutil.rmtree(d, ignore_errors=True)
        raise
    except Exception:
        log.exception("변환 실패")
        shutil.rmtree(d, ignore_errors=True)
        raise ScoreError(500, "변환 중 오류가 났습니다. 다른 악보로 시도해 주세요.")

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


def result_name(d: Path, marked: bool) -> str:
    meta = read_meta(d)
    return f"{meta['filename']}_{meta['sign']}{'_변경표시' if marked else ''}.pdf"


def page_png(pdf: Path, page: int) -> bytes:
    doc = fitz.open(str(pdf))
    if not 1 <= page <= doc.page_count:
        raise ScoreError(404, "페이지가 없습니다.")
    return doc[page - 1].get_pixmap(matrix=fitz.Matrix(1.6, 1.6)).tobytes("png")
