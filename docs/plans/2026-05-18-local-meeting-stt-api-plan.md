# Local Meeting STT API Implementation Plan

> **For Hermes / Claude Code / Codex:** 프로젝트 구현 전에 `HERMES.md`, `CLAUDE.md`, `AGENTS.md`를 읽고 이 계획을 기준으로 작업한다. 구현은 task 단위로 TDD 방식으로 진행한다.

**Goal:** Mac mini M4 16GB 기본 모델에서 Flutter 녹음 앱의 10초 + 2초 overlap 청크 오디오를 받아, 청크 단위로 STT와 청크 간 일관된 화자분리 결과를 제공하는 로컬 API 서버를 구축한다.

**Architecture:** FastAPI가 청크 업로드를 빠르게 받아 로컬 디스크와 MySQL에 저장하고, 백그라운드 단일 worker가 ffmpeg 정규화 → whisper.cpp STT → ECAPA-TDNN embedding 추출 → recording 단위 voice registry 매칭 → DB 저장을 수행한다. finalize 시점에 전체 concat 오디오로 pyannote 3.1 재분석을 1회 실행해 청크 경계 오차를 보정한다. 텍스트 이어붙이기/표시는 Flutter 클라이언트가 static하게 처리한다.

**Tech Stack:** Python 3.11+, FastAPI, **MySQL 8.0**, SQLAlchemy 2 + alembic, local filesystem, ffmpeg, whisper.cpp + Metal (`large-v3-q5_0` 기본), pyannote/embedding 또는 SpeechBrain ECAPA-TDNN, pyannote-audio 3.1, pytest, ruff.

**DB Credentials (로컬):** database `recording`, user `recording`, password `recordinguser` (host 127.0.0.1:3306). `.env`에서 주입한다.

---

## 0. 현재 환경 판단

작업 전제: **무거운 프로세스를 정리한 clean Mac mini M4 16GB**.

- 물리 메모리: 16GB
- macOS + 기본 데몬 + 다른 사용 중인 앱: ~4GB
- 가용/회수 가능 메모리: 약 **11~12GB** (clean 상태 가정)

해석:

- clean 상태에서는 `large-v3-q5_0` 모델 상주 + 청크당 추론 working memory가 충분히 들어간다 (피크 ~6~7GB).
- 추가로 ECAPA-TDNN embedding 모델 (~100MB)과 finalize 시점의 pyannote 3.1 (~2GB working) 도 순차 실행으로 수용 가능.
- 동시 회의 여러 건이나 다중 worker는 메모리 압박을 일으키므로 기본값으로 두지 않는다.
- 실시간성보다 청크당 처리 시간(~3~5초)이 청크 도착 간격(10초)보다 작도록 유지하는 것이 핵심 SLA.
- 실행 시점에 가용 메모리가 8GB 미만이면 `small-q5_0`, 5GB 미만이면 `base-q5_0`로 자동 다운그레이드한다.
- pyannote finalize 단계는 가용 메모리가 3GB 미만일 때 skip하고 embedding registry 결과만 유지한다.

### 0.1 청크 크기 결정 (10초 + 2초 overlap)

- whisper는 내부적으로 30초 mel 윈도우를 사용하므로 1초 청크는 정확도가 폭락한다 (padding/환각).
- ECAPA-TDNN embedding은 최소 1.5~2초 음성이 필요하다.
- 한국어 어절은 1~2초 사이에 끝나지 않는 경우가 많아 청크 경계 어절 잘림 위험이 있다.
- 10초 청크 + 2초 overlap이 정확도/지연/처리량의 균형점이다.
  - WER 손실 거의 없음
  - embedding 안정
  - 체감 지연 ~13~15초 (회의 자료 용도에 충분)
  - 처리량: 청크당 ~3~5초 < 도착 간격 10초 → 단일 worker로 따라잡음
- Flutter는 ring buffer로 마지막 2초를 다음 청크의 시작 부분과 겹쳐 업로드한다.
- 서버는 청크 N의 시작 2초 구간 segments로 청크 N-1의 마지막 2초 segments를 덮어쓰는 방식으로 dedup한다 (N이 더 많은 좌측 컨텍스트를 가지므로 일반적으로 더 정확).

---

## 1. 제품/API 요구사항

### 1.1 Flutter 앱 → STT 서버 흐름

1. Flutter 앱에서 녹음 시작, 16kHz mono PCM ring buffer 운영
2. 녹음 시작 직전에 `POST /api/v1/recordings`로 서버에서 `recording_id` 발급
3. 매 10초(첫 청크는 10초, 이후 청크는 마지막 2초를 다음 청크 시작에 포함) 청크 파일 생성
4. 각 chunk를 같은 `recording_id`와 증가하는 `chunk_index`로 업로드, `duration_sec=10`, `overlap_sec=2`
5. 서버는 chunk 파일을 저장하고 `jobs` 테이블에 등록 (HTTP 202)
6. 단일 worker가 chunk를 `(recording_id, chunk_index)` 순서로 처리
   - ffmpeg normalize → whisper.cpp STT → ECAPA embedding → registry 매칭 → segments 저장
   - 청크 N의 segments 중 시작 2초 구간은 청크 N-1의 마지막 2초 segments를 덮어쓰기
7. Flutter는 `GET /chunks/{N}` 폴링으로 청크별 결과(텍스트 + speaker 라벨) 수신
8. 텍스트 이어붙이기/UI 표시는 Flutter가 static하게 처리
9. 녹음 종료 시 앱이 `POST /finalize` 호출
10. 서버는 누락 chunk를 점검하고, 메모리 여유가 있으면 전체 concat 오디오로 pyannote 3.1 1회 실행해 speaker 라벨 재정렬
11. Flutter는 finalize 응답 또는 polling으로 최종 transcript/Markdown을 조회

### 1.2 필수 API

#### POST /api/v1/recordings

- 새 녹음 세션을 만들고 서버에서 `recording_id`를 발급한다.
- Authorization: Bearer token required
- request body: 없음
- success:
  - HTTP 201
  - body:
    ```json
    {
      "recording_id": "rec-0123456789abcdef0123456789abcdef",
      "status": "created",
      "request_id": "..."
    }
    ```

#### POST /api/v1/recordings/{recording_id}/chunks

- Content-Type: multipart/form-data
- path param:
  - `recording_id`: 같은 녹음본을 식별하는 unique id
- form fields:
  - `chunk_index`: int, 0부터 시작
  - `started_at`: ISO datetime, optional (서버 도착 시각으로 fallback)
  - `duration_sec`: float, default 10
  - `overlap_sec`: float, default 2 (첫 청크 `chunk_index=0`는 0)
  - `is_final`: bool, default false
  - `client_chunk_id`: optional idempotency key
- file:
  - `audio`: webm/m4a/wav 등 Flutter가 보내는 오디오 파일
- success:
  - HTTP 202
  - body:
    ```json
    {
      "recording_id": "meeting-20260518-001",
      "chunk_index": 0,
      "status": "queued",
      "request_id": "..."
    }
    ```

#### GET /api/v1/recordings/{recording_id}/chunks/{chunk_index}

- 청크 단위 처리 결과 조회 (SSE 재연결 시 누락 보정용 / 폴링 fallback)
- response: `ChunkResult` (아래 스키마와 동일)

#### GET /api/v1/recordings/{recording_id}/events  (Server-Sent Events)

- Content-Type: `text/event-stream`
- 클라이언트가 같은 `recording_id`의 진행 상황을 실시간으로 구독
- 헤더:
  - `Accept: text/event-stream`
  - `Last-Event-ID: <id>` (재연결 시 누락 이벤트 재전송)
- 이벤트 종류:
  - `chunk_completed`: data = `ChunkResult` 객체
  - `chunk_failed`: data = `{recording_id, chunk_index, error: {error_code, message}}`
  - `finalize_started`: data = `{recording_id}`
  - `finalize_completed`: data = `{recording_id, diarization_finalized: bool, missing_chunks: [int]}`
  - `heartbeat`: 15초마다 keep-alive
- 서버는 각 이벤트에 `id:` 필드를 부여 (단조 증가). `Last-Event-ID` 헤더가 있으면 그 이후 이벤트만 전송.
- 연결 유휴 최대 1시간 후 자동 종료, 클라이언트 재연결 의무.

#### ChunkResult 스키마 (공통)

```json
{
  "recording_id": "meeting-20260518-001",
  "chunk_index": 7,
  "status": "completed",
  "received_at": "2026-05-18T10:30:15.123Z",
  "processed_at": "2026-05-18T10:30:18.456Z",
  "started_at": "2026-05-18T10:30:00.000Z",
  "duration_sec": 10.0,
  "overlap_sec": 2.0,
  "diarization_mode": "registry",
  "stt_model": "large-v3-q5_0",
  "segments": [
    {
      "id": 1234,
      "chunk_index": 7,
      "start_sec": 70.30,
      "end_sec": 72.85,
      "text": "그러면 다음 주에 진행하는 걸로",
      "speaker": "spk_meeting-20260518-001_01",
      "confidence": 0.91,
      "is_overlap": false
    }
  ]
}
```

- `start_sec`/`end_sec`는 recording 시작 0초 기준 절대 초
- `is_overlap=true` segment는 후속 청크 처리 시 동일 (chunk_index, id) 키로 교체될 수 있음
- 같은 `recording_id` 안에서 `speaker` 라벨은 청크 경계를 넘어 일관됨

#### POST /api/v1/recordings/{recording_id}/finalize

- 녹음 종료 알림
- 서버는 chunk 누락 여부와 최종 병합 작업 상태를 반환

#### GET /api/v1/recordings/{recording_id}

- recording 상태, chunk별 처리 상태, segment 목록 반환

#### GET /api/v1/recordings/{recording_id}/transcript

- format query:
  - `json`
  - `text`
  - `markdown`

#### GET /healthz

- API process alive

#### GET /readyz

- ffmpeg 사용 가능 여부
- STT binary/model 사용 가능 여부
- data directory write 가능 여부
- worker 상태

### 1.3 에러 응답 표준

```json
{
  "error": {
    "error_code": "DUPLICATE_CHUNK",
    "message": "chunk already exists",
    "details": {
      "recording_id": "...",
      "chunk_index": 0
    },
    "request_id": "..."
  }
}
```

주의: 기존 테스트/코드 작성 시 `detail`에만 넣지 말고, 최종 표준은 최상위 `error`다.

---

## 2. 리소스 정책

### 2.1 기본 정책

- API server process와 worker를 분리 가능하게 설계하되 MVP에서는 같은 FastAPI 앱 안에서 시작 가능하게 둔다.
- worker 동시성 기본값: 1
- chunk 처리 병렬성 기본값: 1
- STT 모델 기본값 (clean Mac mini 가정):
  - 1순위: whisper.cpp `large-v3-q5_0` (~3GB weights, 추론 working ~3~4GB, 피크 ~6~7GB)
  - 2순위: whisper.cpp `small-q5_0` (메모리 부족 시 자동 fallback)
  - 3순위: whisper.cpp `base-q5_0` (저메모리 비상)
- Diarization 기본값:
  - 청크별 ECAPA-TDNN embedding 매칭 (`registry` 모드)
  - finalize 시 pyannote 3.1 full diarization (`finalize_full` 모드)
  - 메모리 부족 시 finalize 단계만 skip하고 registry 결과 유지

### 2.2 메모리 기반 정책

워커가 매 청크 처리 직전 가용 메모리를 측정하여 정책을 결정한다.

| 가용 메모리 | STT 모델 | 청크별 embedding | finalize pyannote |
|---|---|---|---|
| ≥ 8GB | `large-v3-q5_0` | ECAPA-TDNN 활성 | 활성 |
| 5~8GB | `small-q5_0` | ECAPA-TDNN 활성 | 활성 (가능 시) |
| 3~5GB | `base-q5_0` | ECAPA-TDNN 활성 | skip (registry만 유지) |
| < 3GB | `base-q5_0` | skip (speaker=null) | skip |

- 동작 중 메모리 압박으로 다운그레이드되면 그 사실을 `recording.meta` JSON에 기록.
- 다운그레이드는 새 청크에만 적용. 이미 처리된 청크는 재처리하지 않는다.

### 2.3 STT 후보 비교 계획

기본은 whisper.cpp + Metal이고, 다음을 보조적으로 벤치마크한다.

1. **whisper.cpp + Metal (기본)**
   - Apple Silicon 친화, ggml 모델, 메모리 효율 좋음
   - Python 통합은 subprocess 래핑
   - `WHISPER_CPP_BIN`, `WHISPER_MODEL_PATH` 환경변수로 주입
2. **mlx-whisper** (후속 비교)
   - 메모리 1.5~2배 사용, 속도는 유사~약간 빠름
   - 16GB 환경에선 권장 X
3. **faster-whisper** (CPU fallback)
   - macOS Metal 백엔드 없음, CPU만 사용 → 느림
   - 비상용

### 2.4 Diarization 정책

#### 2.4.1 청크 단위 embedding registry (실시간)

- 모델: `pyannote/embedding` 또는 SpeechBrain ECAPA-TDNN (~30~100MB)
- 청크 처리 단계:
  1. whisper.cpp가 반환한 segment 단위 (또는 VAD로 잘린 발화 단위) 오디오 슬라이스를 만든다.
  2. 각 슬라이스에서 embedding 벡터 추출.
  3. MySQL `voice_profiles` 테이블에서 `recording_id = ?` 인 기존 프로필들과 cosine similarity 계산.
  4. 최고 유사도가 임계값(기본 0.7) 이상이면 해당 `speaker_id` 할당, 평균 embedding을 EMA(α=0.1)로 갱신.
  5. 임계값 미만이면 새 `speaker_id`(`spk_{recording_id}_{seq:02d}`)를 등록.
  6. 1초 미만 segment 또는 confidence가 낮은 경우 `speaker = "uncertain"`로 기록하고 registry에는 추가하지 않는다.
- 같은 `recording_id` 안에서 speaker 라벨이 청크 경계를 넘어 일관됨을 보장.

#### 2.4.2 Finalize pyannote 재분석 (옵션)

- 트리거: `POST /finalize` 호출 또는 `is_final=true` 청크 처리 완료
- 동작:
  1. 메모리 가용성 점검 (>= 3GB 여유 필요)
  2. 모든 청크의 normalized wav를 시간 순서로 concat (overlap 제거)
  3. `pyannote/speaker-diarization-3.1` 실행 (HF_TOKEN 필요)
  4. pyannote 출력 (start, end, speaker_id) 과 기존 segments 매칭:
     - 시간 겹침이 가장 큰 pyannote 화자 라벨로 segment.speaker 갱신
  5. `recording.diarization_finalized_at` 타임스탬프 기록
- 실패/skip 시 사용자에게 알리지 않고 registry 결과를 그대로 유지

#### 2.4.3 모드

- `disabled`: speaker = null
- `registry`: 청크별 embedding 매칭만 (MVP 기본)
- `registry+finalize`: registry + finalize pyannote (clean 환경 권장)
- `full`: 향후 streaming 전용 ASR과 통합 시 정의

---

## 3. 권장 디렉터리 구조

```text
/Users/smk/Documents/stt-service/
├── HERMES.md
├── CLAUDE.md
├── AGENTS.md
├── README.md
├── pyproject.toml
├── alembic.ini
├── .gitignore
├── .env.example          # MySQL/Whisper/HF 토큰 예시 (실제 .env는 사용자 승인 후 작성)
├── alembic/
│   ├── env.py
│   └── versions/
├── app/
│   ├── main.py
│   ├── settings.py        # pydantic-settings, .env 로드
│   ├── api/
│   │   ├── errors.py
│   │   └── recordings.py
│   ├── domain/
│   │   ├── models.py
│   │   ├── resource_policy.py
│   │   └── transcript_merge.py
│   ├── storage/
│   │   ├── files.py
│   │   ├── db.py          # SQLAlchemy engine/session
│   │   ├── orm.py         # recordings, chunks, jobs, segments, voice_profiles ORM 모델
│   │   └── voice_profiles.py
│   ├── workers/
│   │   ├── queue.py       # MySQL FOR UPDATE SKIP LOCKED 기반
│   │   └── processor.py
│   ├── audio/
│   │   └── normalize.py   # ffmpeg
│   ├── stt/
│   │   ├── base.py
│   │   ├── mock.py
│   │   └── whisper_cpp.py # subprocess adapter, large-v3-q5_0 default
│   └── diarization/
│       ├── base.py
│       ├── embedding.py   # ECAPA-TDNN / pyannote/embedding adapter
│       ├── registry.py    # cosine similarity matching + EMA
│       └── pyannote_full.py # finalize 시 1회 실행
├── scripts/
│   ├── benchmark_stt.py
│   └── check_readiness.py
├── tests/
│   ├── test_recording_api.py
│   ├── test_resource_policy.py
│   ├── test_transcript_merge.py
│   ├── test_voice_profiles.py
│   ├── test_overlap_dedup.py
│   └── test_error_response.py
└── docs/
    ├── plans/
    │   └── 2026-05-18-local-meeting-stt-api-plan.md
    └── flutter-upload-contract.md
```

---

## 4. 구현 작업 계획

### Task 1: 프로젝트 문서/컨텍스트 확정

**Objective:** Hermes, Claude Code, Codex가 같은 프로젝트 목표와 제약을 읽도록 한다.

**Files:**
- Create/Update: `HERMES.md`
- Create/Update: `CLAUDE.md`
- Create/Update: `AGENTS.md`
- Create/Update: `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`
- Create: `.gitignore`
- Create: `README.md`

**Verification:**

```bash
find . -maxdepth 3 -type f \( -name 'HERMES.md' -o -name 'CLAUDE.md' -o -name 'AGENTS.md' -o -name '*.md' \) | sort
```

Expected: 세 agent 파일과 plan 문서가 존재한다.

---

### Task 2: Python/FastAPI skeleton 구성

**Objective:** API 서버 skeleton과 테스트 실행 환경을 만든다.

**Files:**
- Create: `pyproject.toml`
- Create: `app/__init__.py`
- Create: `app/main.py`
- Create: `app/settings.py`
- Create: `tests/test_health.py`

**TDD Steps:**

1. `tests/test_health.py`에 `/healthz` 테스트를 먼저 작성한다.
2. `pytest tests/test_health.py -q`를 실행해 실패를 확인한다.
3. FastAPI app과 `/healthz`를 구현한다.
4. 테스트를 통과시킨다.

**Expected dependencies:**

- fastapi
- uvicorn[standard]
- pydantic-settings
- pytest
- httpx
- ruff

---

### Task 3: 에러 응답 표준 구현

**Objective:** 모든 API 에러가 `error.error_code`, `message`, `details`, `request_id` 형태를 갖도록 한다.

**Files:**
- Create: `app/api/errors.py`
- Modify: `app/main.py`
- Test: `tests/test_error_response.py`

**Core behavior:**

- validation error
- not found
- duplicate chunk
- payload too large

모두 같은 envelope를 사용한다.

---

### Task 4: 도메인 모델 정의

**Objective:** recording, chunk, transcript segment, processing status 모델을 정의한다.

**Files:**
- Create: `app/domain/models.py`
- Test: `tests/test_domain_models.py`

**Models:**

- `RecordingStatus`: created, receiving, processing, completed, failed
- `ChunkStatus`: queued, processing, completed, failed
- `TranscriptSegment`: start_sec, end_sec, text, speaker, chunk_index
- `RecordingSummary`: status API response model

---

### Task 5: 로컬 파일 저장소 구현

**Objective:** 업로드된 chunk를 안전한 경로에 저장한다.

**Files:**
- Create: `app/storage/files.py`
- Test: `tests/test_file_storage.py`

**Rules:**

- `recording_id` path traversal 방지 (UUID 또는 영숫자+하이픈만 허용)
- chunk 원본 파일: `data/recordings/{recording_id}/chunks/raw/chunk-{index:06d}.{ext}`
- normalize된 wav: `data/recordings/{recording_id}/chunks/wav/chunk-{index:06d}.wav`
- 중복 chunk 정책은 MVP에서 409
- 최대 파일 크기 제한 (10초 청크면 wav 320KB 정도, raw 압축본은 ~100~200KB 예상. 안전하게 5MB 제한)

---

### Task 6: MySQL metadata/job queue 구현

**Objective:** chunk 업로드 상태와 처리 작업을 MySQL에 저장한다.

**Files:**
- Create: `app/storage/db.py`         # SQLAlchemy engine, session factory, async support
- Create: `app/storage/orm.py`        # ORM 모델 정의
- Create: `alembic.ini`
- Create: `alembic/env.py`
- Create: `alembic/versions/0001_init.py`
- Create: `app/workers/queue.py`
- Test: `tests/test_sqlite_queue.py` → `tests/test_db_queue.py`

**Connection:**

- `DATABASE_URL=mysql+pymysql://recording:recordinguser@127.0.0.1:3306/recording?charset=utf8mb4`
- async 사용 시 `mysql+aiomysql://...`. MVP는 sync로 시작 가능.

**Tables (alembic 0001_init):**

- `recordings`
  - `recording_id` VARCHAR(64) PK
  - `status` ENUM('created','receiving','processing','completed','failed')
  - `created_at`, `updated_at` DATETIME
  - `finalized_at` DATETIME NULL
  - `diarization_finalized_at` DATETIME NULL
  - `meta` JSON
- `chunks`
  - `id` BIGINT AUTO_INCREMENT PK
  - `recording_id` VARCHAR(64) FK
  - `chunk_index` INT
  - `duration_sec` FLOAT
  - `overlap_sec` FLOAT
  - `started_at` DATETIME
  - `received_at` DATETIME
  - `is_final` BOOLEAN
  - `raw_path`, `wav_path` VARCHAR(512)
  - `status` ENUM('queued','processing','completed','failed')
  - `error_message` TEXT NULL
  - UNIQUE (`recording_id`, `chunk_index`)
- `jobs`
  - `id` BIGINT PK
  - `recording_id`, `chunk_index`
  - `kind` ENUM('chunk_stt','finalize_pyannote')
  - `status` ENUM('pending','processing','completed','failed')
  - `attempts` INT default 0
  - `claimed_by`, `claimed_at`
  - `created_at`, `updated_at`
- `segments`
  - `id` BIGINT PK
  - `recording_id`, `chunk_index`
  - `start_sec`, `end_sec` FLOAT (recording 시작 기준 절대 시간)
  - `text` TEXT
  - `speaker` VARCHAR(64) NULL
  - `confidence` FLOAT NULL
  - `embedding_id` BIGINT NULL FK → voice_profiles
  - INDEX (`recording_id`, `start_sec`)
- `voice_profiles`
  - `id` BIGINT PK
  - `recording_id` VARCHAR(64)
  - `speaker_id` VARCHAR(64)
  - `centroid` BLOB (float32 vector, 192 또는 256 dim packed)
  - `sample_count` INT
  - `created_at`, `updated_at`
  - UNIQUE (`recording_id`, `speaker_id`)

**Queue behavior (MySQL 8.0):**

- enqueue chunk job: INSERT into `jobs`
- fetch next pending: `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` ordered by `recording_id`, `chunk_index`, `created_at`
- 처리 시작 시 status = 'processing', claimed_by/at 기록
- 완료/실패 시 status 갱신, attempts 증가
- retry count 정책: max 3, 그 이상은 failed로 고정

---

### Task 7: chunk upload API 구현

**Objective:** Flutter 앱이 보낼 10초 chunk (+ 2초 overlap)를 수신한다.

**Files:**
- Create: `app/api/recordings.py`
- Modify: `app/main.py`
- Test: `tests/test_recording_api.py`

**TDD cases:**

- 정상 업로드는 202 반환
- 같은 `recording_id + chunk_index` 중복은 409
- `chunk_index < 0`은 422
- `duration_sec` 범위 외 (예: > 30) 는 422
- `overlap_sec` >= `duration_sec` 인 경우 422
- 파일 없음은 422
- 너무 큰 파일은 413 또는 표준 에러
- 첫 청크 (`chunk_index = 0`) 는 `overlap_sec` 0 이어야 함 (자동 강제)
- DB transaction: recordings upsert + chunks insert + jobs enqueue 가 한 트랜잭션 안에서 처리되어야 함

---

### Task 8: mock STT engine과 transcript merge 구현

**Objective:** 실제 모델 없이 end-to-end 흐름을 검증할 수 있게 한다.

**Files:**
- Create: `app/stt/base.py`
- Create: `app/stt/mock.py`
- Create: `app/domain/transcript_merge.py`
- Test: `tests/test_transcript_merge.py`

**Behavior:**

- chunk index 순서대로 segment 병합
- speaker가 없으면 `speaker_unknown` 또는 null 유지
- Markdown/text formatter 제공

---

### Task 9: worker processor 구현

**Objective:** queued chunk를 STT + embedding 매칭 처리하고 결과를 DB에 저장한다.

**Files:**
- Create: `app/workers/processor.py`
- Test: `tests/test_processor.py`
- Test: `tests/test_overlap_dedup.py`

**Pipeline (청크 단위):**

1. job claim (FOR UPDATE SKIP LOCKED)
2. resource_policy.decide() → 현재 메모리 기반 모델/diarization 모드 결정
3. ffmpeg normalize: raw → 16kHz mono pcm_s16le wav
4. STT (whisper.cpp subprocess) → segments [{start, end, text}]
   - start/end는 청크 내 상대 시간 → recording 절대 시간 = `chunks.started_at + relative`
5. diarization 모드에 따라:
   - `disabled`: speaker = null
   - `registry`/`registry+finalize`:
     - 각 segment의 오디오 슬라이스에서 embedding 추출
     - `voice_profiles` WHERE recording_id=? 와 cosine similarity 계산
     - 매칭 또는 신규 등록 후 speaker_id 부여
6. **Overlap dedup**: chunk_index N > 0 인 경우, segments 중 절대 시간이 `chunks[N-1].started_at + duration_sec - overlap_sec` 이전인 것을 chunks[N-1]의 같은 시간대 segments로 덮어쓰기 (transaction 안에서 DELETE 후 INSERT)
7. segments INSERT
8. chunks.status = 'completed', jobs.status = 'completed'
9. 청크가 is_final=true 인 경우 finalize job 추가 enqueue (정책에 따라)

**Rules:**

- 기본 worker concurrency = 1
- 처리 중 예외 발생 시 chunks/jobs failed 상태와 error_message 저장
- 재시도는 max 3회, 그 이상은 최종 failed
- mock STT/embedding으로 테스트 가능해야 한다 (real model 의존성 없이 unit test)

---

### Task 10: recording status/transcript API 구현

**Objective:** 앱이 진행 상황과 결과를 조회할 수 있게 한다.

**Files:**
- Modify: `app/api/recordings.py`
- Test: `tests/test_recording_status_api.py`

**Endpoints:**

- `GET /api/v1/recordings/{recording_id}`
- `GET /api/v1/recordings/{recording_id}/transcript?format=json|text|markdown`

---

### Task 11: finalize API 구현

**Objective:** 녹음 종료 이후 전체 후처리 hook을 제공한다.

**Files:**
- Modify: `app/api/recordings.py`
- Test: `tests/test_finalize_api.py`

**Behavior:**

- `is_final` chunk 또는 finalize API 호출 시 recording 상태를 receiving → processing/completed로 전환
- 누락된 chunk index가 있으면 details에 표시
- diarization job은 설정이 켜져 있고 리소스 조건이 맞을 때만 enqueue

---

### Task 12: resource policy 구현

**Objective:** Mac mini 16GB 환경에서 가용 메모리에 따라 안전한 처리 정책을 결정한다.

**Files:**
- Create: `app/domain/resource_policy.py`
- Test: `tests/test_resource_policy.py`

**Behavior (2.2 표 참조):**

- `psutil.virtual_memory().available` 측정 후 정책 결정
- 반환값: `{stt_model: 'large-v3-q5_0'|'small-q5_0'|'base-q5_0', diarization_mode: 'disabled'|'registry'|'registry+finalize'}`
- 동작 중 다운그레이드 발생 시 recordings.meta JSON에 history 기록 (`{ "downgrades": [...]}`)
- medium/large 비양자화 모델은 explicit opt-in 없이는 금지

---

### Task 13: ffmpeg readiness/audio normalization

**Objective:** 업로드된 다양한 오디오 포맷을 STT용 wav/pcm으로 정규화한다.

**Files:**
- Create: `app/audio/normalize.py`
- Test: `tests/test_audio_normalize.py`
- Script: `scripts/check_readiness.py`

**Rules:**

- ffmpeg가 없으면 `/readyz`에서 false
- normalize command는 timeout을 둔다.
- 원본 chunk는 보존한다.

---

### Task 14: whisper.cpp adapter 구현

**Objective:** 실제 로컬 STT backend를 subprocess adapter로 붙인다. 기본 모델은 `large-v3-q5_0`.

**Files:**
- Create: `app/stt/whisper_cpp.py`
- Test: `tests/test_whisper_cpp_adapter.py`
- Docs: `README.md`

**Rules:**

- 모델 다운로드는 자동 실행하지 않는다 (사용자 승인 후 별도 스크립트로 진행).
- `WHISPER_CPP_BIN`, `WHISPER_MODEL_DIR` 설정 사용. 모델 파일명은 `ggml-large-v3-q5_0.bin`, `ggml-small-q5_0.bin`, `ggml-base-q5_0.bin`.
- subprocess CLI: `whisper-cli -m {model} -f {wav} -l ko -of json --output-json -nt -np ...`
- output JSON parsing으로 segments (start, end, text) 추출
- subprocess timeout: 청크당 30초 (10초 청크 기준 3배 마진)
- stderr capture, exit code 검사
- 실제 STT 통합 테스트는 모델 파일이 존재할 때만 실행 (`@pytest.mark.skipif(not model exists)`)

---

### Task 15: diarization 구현 (embedding registry + finalize)

**Objective:** 청크 간 화자 일관성을 embedding registry로 보장하고, finalize 시 pyannote 3.1로 보정한다.

#### Task 15a: embedding adapter

**Files:**
- Create: `app/diarization/base.py`         # protocol/interface
- Create: `app/diarization/embedding.py`    # ECAPA-TDNN 또는 pyannote/embedding wrapper
- Create: `app/diarization/mock.py`         # 결정적 embedding for test
- Test: `tests/test_diarization_embedding.py`

**Rules:**

- 모델 후보: `pyannote/embedding` (HF 토큰 필요) 또는 SpeechBrain `ecapa-tdnn` (의존성 큼)
- 입력: numpy float32 mono 16kHz waveform slice
- 출력: float32 vector (192 or 256 dim)
- 1초 미만 슬라이스는 `low_confidence=True` 플래그와 함께 반환

#### Task 15b: voice_profiles registry

**Files:**
- Create: `app/storage/voice_profiles.py`
- Create: `app/diarization/registry.py`
- Test: `tests/test_voice_profiles.py`

**Behavior:**

- `match_or_register(recording_id, embedding) -> (speaker_id, is_new)`
- recording_id 범위에서만 매칭 (전역 검색 X — enrollment 없음)
- cosine similarity threshold default 0.7 (settings에서 조정 가능)
- 매칭 시 centroid를 EMA(α=0.1)로 갱신: `c_new = (1-α)*c_old + α*emb`
- 신규 등록 시 speaker_id = `spk_{recording_id}_{next_seq:02d}`
- `low_confidence=True` embedding은 `speaker = "uncertain"`로 segment에 기록하고 registry에는 반영하지 않음

#### Task 15c: finalize pyannote pass

**Files:**
- Create: `app/diarization/pyannote_full.py`
- Test: `tests/test_pyannote_full.py` (opt-in, 모델 있을 때만)

**Behavior:**

- finalize job kind = 'finalize_pyannote'로 워커가 처리
- 가용 메모리 < 3GB이면 skip + recordings.meta에 reason 기록
- 전체 청크 wav 파일을 시간 순으로 concat (overlap 구간은 청크 N의 정본 segments 기준으로 잘라냄)
- `pyannote/speaker-diarization-3.1` 파이프라인 실행 (HF_TOKEN 필요)
- pyannote 출력 turns와 기존 segments를 시간 겹침 기준으로 매칭하여 speaker 라벨 재정렬
- registry의 speaker_id와 pyannote의 speaker는 매핑 테이블로 reconcile (다수결: pyannote 라벨 X의 turn들이 가장 많이 매칭된 registry speaker_id를 정본으로)
- `recordings.diarization_finalized_at` 기록

---

### Task 16: benchmark script 작성

**Objective:** Mac mini에서 모델별 속도/메모리를 측정한다.

**Files:**
- Create: `scripts/benchmark_stt.py`
- Docs: `docs/benchmarking.md`

**Measurements:**

- 10초 샘플 처리 시간 (목표: < 5초로 청크 도착 간격 따라잡기)
- 1분/10분 샘플 처리 시간 (전체 회의 시뮬레이션용)
- peak RSS
- CPU 사용률, GPU(Metal) 활용도
- 모델별 결과: base-q5_0, small-q5_0, large-v3-q5_0
- embedding 추출 시간 (1초/5초 segment)
- finalize pyannote 1시간 오디오 처리 시간/메모리

**Important:** 실제 모델 다운로드/벤치마크 실행은 사용자 승인 후 진행한다.

---

### Task 17: Flutter 앱 연동 계약 문서화

**Objective:** Flutter 녹음 앱이 정확히 어떤 request를 보내야 하는지 문서화한다.

**Files:**
- Create: `docs/flutter-upload-contract.md`

**Include:**

- multipart 예시 (`duration_sec=10`, `overlap_sec=2`)
- `recording_id` 생성 위치 및 형식 권장 (예: `meeting-{YYYYMMDD}-{nnn}` 또는 UUIDv4)
- `chunk_index` 0부터 증가, 단조 증가
- **Ring buffer + overlap upload 패턴** 의사 코드 (Layer: AudioCapture → RingBuffer(12s capacity) → ChunkAssembler → Uploader)
  - 첫 청크: 0~10초, overlap_sec=0
  - 이후 청크 N: (10N-2)초 ~ (10N+8)초, overlap_sec=2
- retry 정책 (네트워크 오류 시 max 3회 exponential backoff, idempotency는 `client_chunk_id`로 처리)
- finalize 호출 시점 (사용자가 녹음 종료 버튼 누른 직후, 마지막 청크 업로드 완료 후)
- 청크 결과 polling 패턴 (GET `/chunks/{N}` 2초 간격 polling, completed 또는 failed면 stop)
- 텍스트/화자 라벨의 static aggregation 가이드 (segments를 `start_sec` 오름차순 정렬, 연속된 같은 speaker는 한 줄로 묶기)

---

### Task 18: 운영 방식 정리

**Objective:** 개발/로컬 운영 커맨드를 정리한다.

**Files:**
- Update: `README.md`
- Optional later: `scripts/run_dev.sh`

**Caution:** launchd plist나 배포 스크립트는 사용자 승인 전 생성하지 않는다.

---

## 5. 검증 커맨드 목표

초기 skeleton 이후:

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
ruff check .
alembic upgrade head
pytest -q
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

STT backend 연동 이후:

```bash
python scripts/check_readiness.py
python scripts/benchmark_stt.py --sample samples/ten-second.wav --engine whisper-cpp --model large-v3-q5_0
python scripts/benchmark_stt.py --sample samples/one-hour.wav --engine whisper-cpp --model large-v3-q5_0 --simulate-chunks
```

---

## 6. 리스크와 결정 필요 사항

1. Flutter 녹음 포맷
   - webm/opus, m4a/aac, wav 중 실제 포맷 확인 필요
   - ffmpeg normalization으로 흡수 가능하게 설계
   - 단, 10초 청크에서 codec init overhead가 발생할 수 있으므로 raw PCM 또는 wav 권장 검토

2. 화자분리 품질
   - registry 방식은 같은 사람이 한참 후 다시 말할 때 새 speaker로 잡힐 위험이 있음 → finalize pyannote가 보정
   - 동시 발화는 registry/pyannote 모두 약함
   - 회의 환경 DER 기대치 10~15%, 사용자에게 사전 고지

3. STT 모델 선택
   - 기본 `large-v3-q5_0` 가정은 **clean Mac mini** 전제
   - 다른 무거운 프로세스가 동시에 실행되면 자동 다운그레이드
   - 사용자가 Mac mini를 정리하지 않으면 정확도 손실 발생 → readyz에 가용 메모리 표시

4. pyannote 의존성
   - HF 토큰 필요. `.env`의 `HF_TOKEN`으로 주입 (사용자 승인 후)
   - 모델 다운로드 캐시 위치(`~/.cache/huggingface`) 디스크 공간 확인

5. 저장소 정책
   - 로컬 디스크에 raw chunk와 normalized wav가 쌓인다. 10초 wav 약 320KB → 1시간 회의 ~115MB.
   - 보관 기간/자동 삭제 정책 필요. 기본 정책 안: completed 후 30일 경과 시 raw 삭제, transcript만 유지.

6. 동시 사용자
   - 기본 설계는 단일 Mac mini의 개인/소규모 회의 처리.
   - 동시 회의 2건 이상 시 큐 backlog로 응답 지연. SLA 별도 정의 필요.

7. 청크 도착 순서 어긋남
   - 네트워크 사정으로 chunk_index가 비순차 도착 가능 → 워커는 `(recording_id, chunk_index)` 순서로만 처리
   - 앞 청크가 누락된 경우 뒤 청크는 pending 상태로 대기 (timeout 후 finalize에서 누락 reporting)

---

## 7. MVP 완료 기준

- Flutter 앱이 10초 chunk + 2초 overlap을 업로드할 수 있다.
- API는 chunk를 저장하고 202를 반환한다.
- 동일 `recording_id`의 chunk가 `chunk_index` 순서대로 처리된다.
- mock STT/embedding으로 end-to-end 테스트가 통과한다.
- whisper.cpp adapter가 large-v3-q5_0 모델로 10초 샘플을 < 5초에 처리한다.
- ECAPA-TDNN embedding registry가 같은 `recording_id` 내에서 동일 화자에게 동일 `speaker_id`를 할당한다.
- finalize pyannote 옵션이 동작하고, 스킵 시에도 registry 결과는 보존된다.
- recording status API와 transcript API가 동작한다.
- overlap dedup 테스트가 통과한다 (청크 N 처리 후 N-1의 마지막 2초 segments가 갱신되는 케이스).
- Mac mini 16GB 기준 가용 메모리에 따른 자동 다운그레이드 정책이 구현된다.
- MySQL `recording` 데이터베이스에 alembic 마이그레이션이 적용되고, `recording`/`recordinguser` 계정으로 접속한다.
