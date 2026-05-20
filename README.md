# stt-service

Mac mini M4 16GB 환경에서 Flutter 녹음 앱이 업로드하는 **10초 + 2초 overlap** 오디오 청크를 받아, 청크별 STT와 청크 간 일관된 화자분리 결과를 제공하는 FastAPI 서버다.

## 먼저 읽을 문서

- `HERMES.md`: 프로젝트 원칙과 컨텍스트 (source of truth)
- `CLAUDE.md` / `AGENTS.md`: Claude Code / Codex용 진입 컨텍스트
- `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`: 전체 구현 계획
- `docs/flutter-api-contract.md`: Flutter 앱이 사용할 API 계약 (SSE 포함)

## 아키텍처 한눈에

```
Flutter → POST /chunks (10초 + 2초 overlap)
            │
            ├─→ raw file 저장 (data/recordings/{rid}/chunks/raw)
            ├─→ MySQL: recordings/chunks/jobs INSERT
            ↓
        worker (단일):
          ffmpeg normalize → whisper.cpp STT → ECAPA embedding
          → voice_profiles registry 매칭 → segments INSERT
          → overlap dedup (이전 청크 마지막 2초 덮어쓰기)
          → events INSERT + 인메모리 pub/sub broadcast
            ↓
Flutter ← SSE chunk_completed event (GET /events)
```

## 기술 스택

- Python 3.11+, FastAPI
- MySQL 8.0 (database `recording`, user `recording`/`recordinguser`)
- SQLAlchemy 2 + alembic
- ffmpeg (시스템 의존성)
- STT: whisper.cpp + Metal (large-v3-q5_0 기본, 메모리 부족 시 small/base로 다운그레이드)
- 화자분리: ECAPA-TDNN embedding registry (recording_id 범위) + finalize 시 pyannote 3.1
- Tests: pytest

## 로컬 설정

### 1. MySQL 준비

`recording` 데이터베이스와 사용자는 이미 생성되어 있다 (`mysql -u recording -precordinguser`로 접속 가능). 비번/계정을 다시 만들려면:

```bash
mysql -u root -prootuser -e "
CREATE DATABASE IF NOT EXISTS recording CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS recording_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'recording'@'localhost' IDENTIFIED BY 'recordinguser';
GRANT ALL PRIVILEGES ON recording.* TO 'recording'@'localhost';
GRANT ALL PRIVILEGES ON recording_test.* TO 'recording'@'localhost';
FLUSH PRIVILEGES;"
```

### 2. Python 환경 + 의존성

```bash
uv venv --python 3.11
uv pip install -e '.[dev]'
```

### 3. 환경변수

`.env.example` 을 `.env` 로 복사하고 필요한 값 채우기. (사용자 명시 승인 없이 자동 생성하지 않음)

```bash
cp .env.example .env
# 편집: WHISPER_CPP_BIN, WHISPER_MODEL_DIR, HF_TOKEN 등
```

### 4. DB 마이그레이션

```bash
.venv/bin/alembic upgrade head            # 운영 DB
TESTING=true .venv/bin/alembic upgrade head  # 테스트 DB
```

### 5. 테스트

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
```

현재 37개 테스트 통과, lint clean.

### 6. 서버 실행 (개발)

```bash
.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

워커는 별도 프로세스로 실행하거나 단일 호출:

```bash
.venv/bin/python -c "from app.workers.runner import run_forever; run_forever()"
```

## 현재 상태

### 완료

- 프로젝트 skeleton (FastAPI + pydantic-settings + alembic)
- 에러 envelope 표준 (`error.error_code / message / details / request_id`)
- 도메인 모델 (RecordingStatus, ChunkStatus, TranscriptSegment, ...)
- MySQL ORM + alembic 0001 (recordings/chunks/jobs/segments/voice_profiles/events)
- 파일 저장소 (path traversal 방지, 5MB 한도)
- 청크 업로드 API (10초 + 2초 overlap, 중복 409, idempotency)
- 청크 단위 결과 조회 (`GET /chunks/{N}`)
- recording 상태/transcript 조회 (json/text/markdown)
- finalize API
- **SSE 이벤트 스트림** (`GET /events`, Last-Event-ID 재연결 지원)
- worker pipeline: normalize → STT → embedding → registry 매칭 → overlap dedup → 이벤트 발행
- ECAPA-TDNN 인터페이스 + 결정적 mock embedding
- voice_profiles registry (cosine similarity + EMA centroid 업데이트)
- 메모리 기반 resource_policy (large-v3-q5_0 / small-q5_0 / base-q5_0 자동 선택)
- whisper.cpp subprocess adapter (모델 다운로드는 비활성)
- pyannote 3.1 finalize 인터페이스 (실제 호출은 HF_TOKEN 설정 후)
- mock STT engine (테스트용)
- Flutter API 계약 문서 (`docs/flutter-api-contract.md`)

### 사용자 승인 필요 (미실행)

- `.env` 작성
- whisper.cpp 빌드 및 모델 다운로드 (`large-v3-q5_0` ≈ 1.1GB)
- pyannote 3.1 모델 다운로드 (HF_TOKEN 필요)
- launchd plist / 배포 자동화

## 디렉터리

```
app/
  api/         # health, errors, recordings (chunks/SSE/status/transcript/finalize)
  audio/       # ffmpeg normalize
  diarization/ # base, mock, registry, pyannote_full
  domain/      # models, resource_policy, transcript_merge
  storage/     # db, orm, files
  stt/         # base, mock, whisper_cpp
  workers/     # queue, processor, runner, events, factory
alembic/       # 0001_init.py
tests/         # 37 tests, pytest
docs/
  plans/2026-05-18-local-meeting-stt-api-plan.md
  flutter-api-contract.md
```

## 주요 설계 결정

자세한 근거는 `HERMES.md` 와 `docs/plans/...` 참조.

- **청크 10초 + 2초 overlap**: whisper 정확도와 ECAPA embedding 안정성을 모두 확보하면서 체감 지연 ~15초 유지
- **화자 일관성**: `recording_id` 범위의 voice_profiles 테이블에서 cosine similarity로 매칭. 동일 사람은 같은 `spk_{rid}_{nn}` 라벨이 청크를 건너 유지됨.
- **Flutter는 SSE primary, polling fallback**: 끊김 시 `Last-Event-ID` 헤더로 누락 이벤트 재전송. 텍스트 이어붙이기는 Flutter 측 static 처리.
- **자동 다운그레이드**: 가용 메모리에 따라 large-v3 → small → base 모델 자동 선택. finalize pyannote 도 메모리 여유가 부족하면 skip.
- **`.env` 자동 생성 금지**: 사용자 명시 승인 후에만 작성.
