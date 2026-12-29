"""GitHub Pages용 정적 사이트를 dist/에 만든다: 화면 + 브라우저에서 돌 파이썬 엔진.

    python build_pages.py [버전]      확인: python -m http.server 8001 -d dist
"""
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP, DIST = ROOT / "backend" / "app", ROOT / "dist"
PY = ["service.py", "browser.py", "engine/__init__.py", "engine/transpose.py", "engine/notation.py", "engine/relocate.py",
      "engine/image_read.py", "engine/image_chords.py", "engine/image_score.py", "engine/photo.py"]


def build(version: str):
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(APP / "static", DIST)
    (DIST / "py" / "engine").mkdir(parents=True)
    for f in PY:
        shutil.copy(APP / f, DIST / "py" / f)
    page = (DIST / "index.html").read_text(encoding="utf-8")
    page, n = re.subn(r'<html lang="ko">', '<html lang="ko" data-engine="browser">', page)
    page, m = re.subn(r'((?:src|href)="[\w.]+\.(?:js|css))\?v=\d+"', rf'\1?v={version}"', page)
    assert (n, m) == (1, 3), "index.html 형식이 바뀌었습니다"
    (DIST / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else str(int(time.time())))
    print("dist/ 완성")
