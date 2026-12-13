# TabShift — 타브 악보 키 변환

일렉기타 타브 악보 PDF를 올리고 키를 고르면, 타브 숫자와 코드 이름을 바꾼 새 PDF를 만들어 준다.
개방현처럼 그대로 내릴 수 없는 음은 앞뒤 운지에 맞춰 다른 줄·옥타브로 옮기고, 내추럴 하모닉스는 같은 소리의 하모닉스 자리로 옮긴다.

- 기획: [docs/PRD.md](docs/PRD.md) · 작업계획: [docs/WORK_PLAN.md](docs/WORK_PLAN.md) · PDF 구조 분석: [docs/pdf-structure-notes.md](docs/pdf-structure-notes.md)

## 구조

```
backend/
  app/
    main.py            FastAPI: API + 화면(static/) 제공
    engine/
      transpose.py     PDF 인식(타브 보표·숫자·코드·하모닉스) → 변환 → PDF 재작성
      notation.py      오선보 조옮김 (Finale/Maestro PDF). 실패하면 타브·코드만 변환
      relocate.py      재배치 규칙 (PDF와 무관한 순수 로직)
    static/            화면 (index.html, app.js, style.css)
  tests/               pytest (엔진 단위 테스트 + API 통합 테스트)
  Dockerfile
poc/                   Phase 0 PoC 스크립트 (CLI)
samples/               테스트용 악보 PDF (저작권 때문에 저장소에 올리지 않음)
```

## 로컬 실행

```powershell
python -m venv .venv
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

## 배포 (Docker)

```powershell
docker build -t tabshift backend
docker run -p 8000:8000 tabshift
```

Render, Fly.io, Railway 등에 `backend/` 폴더를 Docker 서비스로 올리면 된다(서버 하나가 화면과 API를 함께 제공).

> ⚠ PyMuPDF는 AGPL 라이선스다. 서비스를 공개하면 이 저장소의 소스도 공개해야 한다(또는 상용 라이선스). PRD 미결정 사항 #4 참고.
