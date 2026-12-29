# TabShift — 악보 키 변환

**바로 쓰기: https://jyw0917.github.io/tab-shifter/** — 악보는 쓰는 사람의 브라우저 안에서만 처리되고 어디로도 전송되지 않는다.

악보 종류(기타 타브 / 베이스 타브 / 건반 오선지)를 고르고 PDF(건반 오선지는 JPG·PNG 사진도)를 올린 뒤 키를 정하면, 조를 옮긴 새 PDF를 만들어 준다.

- **기타 타브**: 타브 숫자, 코드, 오선보 음표를 함께 바꾼다.
- **베이스 타브**: 4줄 타브(EADG)의 숫자, 코드, 오선보 음표를 함께 바꾼다. 5줄 베이스는 지원하지 않는다. Guitar Pro에서 내보낸 악보(Bravura 글꼴)도 읽는다.
- **건반 오선지**: 타브가 없는 악보의 음표(높은음·낮은음자리표), 조표, 임시표, 코드를 바꾼다.
  - **그림으로만 된 PDF**도 읽는다(약 170dpi 이상, 반듯하거나 2° 안쪽으로 기운 것). 음표를 점 단위로 알아보고 다시 그리므로 틀린 곳이 있을 수 있다. 확실하지 않은 곳은 고쳐 쓰지 않고 "확인할 곳"으로 표시하며, 그런 곳이 너무 많거나 너무 흐리면 변환하지 않는다. 손글씨 악보, 휴대폰으로 비스듬히 찍은 사진, 그림으로 된 타브는 지원하지 않는다.
  - 음자리표가 첫 줄에만 있는 **재즈 리드시트**와 손글씨풍 코드(`A-7`, `Gma7`, `F#ø7`)도 읽는다. 획이 굵은 이런 악보는 작은 그림(오선 한 칸 5~8점)도 키워서 읽고, 보통 악보의 작은 그림은 음표를 많이 놓쳐서 거절한다.

개방현처럼 그대로 내릴 수 없는 음은 앞뒤 운지에 맞춰 다른 줄·옥타브로 옮기고, 내추럴 하모닉스는 같은 소리의 하모닉스 자리로 옮긴다.

- 기획: [docs/PRD.md](docs/PRD.md) · 작업계획: [docs/WORK_PLAN.md](docs/WORK_PLAN.md) · PDF 구조 분석: [docs/pdf-structure-notes.md](docs/pdf-structure-notes.md)

## 구조

```
backend/
  app/
    service.py         분석·변환 절차 (서버와 브라우저가 함께 쓴다)
    main.py            FastAPI: API + 화면(static/) 제공 (로컬 개발·Docker용)
    browser.py         브라우저 안(Pyodide)에서 도는 창구 (GitHub Pages용)
    engine/
      transpose.py     PDF 인식(타브 보표·숫자·코드·하모닉스) → 변환 → PDF 재작성
      notation.py      오선보 조옮김 (Finale/Maestro, Guitar Pro/Bravura PDF). 실패하면 기타 타브는 타브·코드만 변환, 건반은 안내 후 중단
      relocate.py      재배치 규칙 (PDF와 무관한 순수 로직)
      photo.py         JPG·PNG 사진 → 한 쪽짜리 그림 PDF (회전, 그늘 정리)
      image_read.py    그림 악보 읽기: 오선 → 음표 머리 → 임시표·음자리표·조표
      image_chords.py  그림 악보의 코드 글자 읽기
      image_score.py   읽은 그림 악보를 옮겨 그리기, 확실하지 않은 곳 찾기
    static/            화면 (index.html, app.js, style.css, backend.js, worker.js)
  tests/               pytest (엔진 단위 테스트 + API 통합 테스트)
  Dockerfile
build_pages.py         GitHub Pages용 정적 사이트(dist/) 만들기
poc/                   Phase 0 PoC 스크립트 (CLI)
samples/               테스트용 악보 PDF (저작권 때문에 저장소에 올리지 않음)
```

## 로컬 실행

Python 3.12가 필요하다(배포 환경과 같은 버전).

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
npm run dev
```

`npm run dev`는 `.venv`의 파이썬으로 uvicorn을 켠다(Node 패키지 설치는 필요 없음).

브라우저에서 http://localhost:8000 을 연다.

## 테스트

```powershell
cd backend; ..\.venv\Scripts\python -m pytest -q
```

## 설정 (환경변수)

| 이름 | 기본값 | 설명 |
|---|---|---|
| `STORAGE_DIR` | `backend/data` | 업로드·결과 임시 저장 폴더 |
| `FILE_TTL_SECONDS` | `3600` | 파일 자동 삭제까지 시간 |
| `MAX_FILE_MB` | `20` | 업로드 최대 크기 |
| `MAX_PAGES` | `30` | 최대 페이지 수 |
| `RATE_PER_MIN` | `20` | IP당 분당 요청 수 |
| `MAX_WAITING` | `15` | 변환 차례를 기다릴 수 있는 최대 요청 수 (넘으면 503) |
| `PORT` | `8000` | (Docker) 서버 포트 |

## 배포 (GitHub Pages)

`main`에 푸시하면 `.github/workflows/pages.yml`이 테스트를 돌리고, 통과하면 사이트를 새로 올린다. 서버는 없다. 화면이 Pyodide(브라우저용 파이썬)와 PyMuPDF를 jsDelivr에서 내려받아 같은 엔진을 돌린다.

푸시하기 전에 로컬에서 확인하려면:

```powershell
.venv\Scripts\python build_pages.py
.venv\Scripts\python -m http.server 8001 -d dist
```

## 다른 배포 방법 (Docker)

```powershell
docker build -t tabshift backend
docker run -p 8000:8000 tabshift
```

Render는 저장소 맨 위의 `render.yaml`을 읽어 그대로 만든다(Blueprint). Fly.io, Railway 등에는 `backend/` 폴더를 Docker 서비스로 올리면 된다(서버 하나가 화면과 API를 함께 제공).

## 라이선스

[AGPL-3.0](LICENSE). PDF 처리에 쓰는 PyMuPDF가 AGPL이라서 이 저장소도 같은 라이선스로 공개한다.
