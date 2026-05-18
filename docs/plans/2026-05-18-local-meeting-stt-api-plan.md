# Local Meeting STT API Implementation Plan

> **For Hermes / Claude Code / Codex:** 프로젝트 구현 전에 `HERMES.md`, `CLAUDE.md`, `AGENTS.md`를 읽고 이 계획을 기준으로 작업한다. 구현은 task 단위로 TDD 방식으로 진행한다.

**Goal:** Mac mini M4 16GB 기본 모델에서 Flutter 녹음 앱의 1분 단위 청크 오디오를 받아 회의 STT와 가능한 범위의 화자분리 결과를 제공하는 로컬 API 서버를 구축한다.

**Architecture:** FastAPI가 청크 업로드를 빠르게 받아 로컬 디스크와 SQLite에 저장하고, 백그라운드 단일 worker가 ffmpeg 정규화 → STT → 결과 병합을 수행한다. 화자분리는 초기 MVP에서 STT와 분리하고, 전체 녹음 finalize 이후 메모리 상태를 확인해 선택적으로 실행한다.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, local filesystem, ffmpeg, whisper.cpp/Metal 우선 검토, pytest, ruff.

---

## 0. 현재 환경 판단

사용자가 제공한 Activity Monitor 스크린샷 기준:

- 물리 메모리: 16.00GB
- 사용된 메모리: 12.56GB
- 캐시된 파일: 3.37GB
- 스왑: 0바이트
- 압축됨: 4.72GB
- 즉시 여유/회수 가능 메모리: 약 3.3~3.4GB

해석:

- 외부 API 호출 서버라면 부담이 작지만, 이 프로젝트는 Mac mini 로컬 STT를 목표로 한다.
- medium/large 계열 모델을 상시 로딩하거나 여러 청크를 병렬 처리하면 메모리 압박 가능성이 높다.
- 기본 정책은 `base` 또는 `small` quantized 모델, 단일 worker, 단일 chunk 처리다.
- diarization은 STT보다 메모리/CPU 변동성이 크므로 MVP 기본 경로에서 분리한다.

---

## 1. 제품/API 요구사항

### 1.1 Flutter 앱 → STT 서버 흐름

1. Flutter 앱에서 녹음 시작
2. 앱이 1분 단위 chunk 파일 생성
3. 각 chunk를 같은 `recording_id`와 증가하는 `chunk_index`로 업로드
4. 서버는 chunk 파일을 저장하고 작업 큐에 등록
5. 서버 worker가 chunk를 순서대로 STT 처리
6. 앱은 상태 조회 API로 진행 상황 확인
7. 녹음 종료 시 앱이 finalize API 호출
8. 서버는 누락 chunk를 점검하고 전체 transcript를 병합
9. 가능하면 speaker diarization 후 speaker label을 안정화
10. 앱은 최종 transcript/Markdown을 조회

### 1.2 필수 API

#### POST /api/v1/recordings/{recording_id}/chunks

- Content-Type: multipart/form-data
- path param:
  - `recording_id`: 같은 녹음본을 식별하는 unique id
- form fields:
  - `chunk_index`: int, 0부터 시작 권장
  - `started_at`: ISO datetime, optional
  - `duration_sec`: float, default 60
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
- STT 모델 기본값:
  - 저메모리: whisper.cpp `base-q5_0` 또는 동급
  - 보통: whisper.cpp `small-q5_0` 또는 동급
- diarization 기본값: `deferred` 또는 `disabled`

### 2.2 메모리 기반 정책 예시

- available memory < 5GB:
  - base quantized model
  - single worker
  - diarization skip/defer
- available memory 5~8GB:
  - small quantized model 가능
  - single worker 유지
  - finalize 후 diarization 시도 가능
- available memory > 8GB:
  - small 우선, medium은 수동 opt-in만 허용

### 2.3 STT 후보 비교 계획

초기 구현에서 바로 대형 모델을 설치하지 말고, 다음 순서로 벤치마크한다.

1. whisper.cpp + Metal/CoreML
   - 장점: Apple Silicon 친화, quantized 모델 선택 가능, 프로세스 분리 쉬움
   - 단점: Python 통합은 subprocess 래핑 필요
2. mlx-whisper
   - 장점: Apple Silicon 최적화 가능성
   - 단점: 의존성과 실제 메모리 사용량 검증 필요
3. faster-whisper
   - 장점: Python 통합 쉬움
   - 단점: macOS/Apple Silicon에서 기대 성능과 메모리 확인 필요

### 2.4 diarization 정책

- 실시간 chunk마다 speaker diarization을 강제하지 않는다.
- chunk 단위 STT 결과는 우선 `speaker: null` 또는 `speaker_01`로 저장할 수 있다.
- finalize 이후 전체 오디오를 대상으로 speaker diarization을 실행해야 speaker id가 chunk 경계를 넘어 안정화된다.
- pyannote-audio는 메모리/모델/토큰 이슈가 있으므로 MVP 필수 의존성으로 넣지 않는다.
- diarization은 `disabled`, `light`, `full` 모드로 확장 가능하게 설계한다.

---

## 3. 권장 디렉터리 구조

```text
/Users/smk/Documents/stt-service/
├── HERMES.md
├── CLAUDE.md
├── AGENTS.md
├── README.md
├── pyproject.toml
├── .gitignore
├── app/
│   ├── main.py
│   ├── settings.py
│   ├── api/
│   │   ├── errors.py
│   │   └── recordings.py
│   ├── domain/
│   │   ├── models.py
│   │   ├── resource_policy.py
│   │   └── transcript_merge.py
│   ├── storage/
│   │   ├── files.py
│   │   └── sqlite.py
│   ├── workers/
│   │   ├── queue.py
│   │   └── processor.py
│   ├── stt/
│   │   ├── base.py
│   │   ├── mock.py
│   │   └── whisper_cpp.py
│   └── diarization/
│       ├── base.py
│       └── noop.py
├── scripts/
│   ├── benchmark_stt.py
│   └── check_readiness.py
├── tests/
│   ├── test_recording_api.py
│   ├── test_resource_policy.py
│   ├── test_transcript_merge.py
│   └── test_error_response.py
└── docs/
    └── plans/
        └── 2026-05-18-local-meeting-stt-api-plan.md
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

- `recording_id` path traversal 방지
- chunk 파일은 `data/recordings/{recording_id}/chunks/chunk-{index}` 형태
- 중복 chunk 정책은 MVP에서 409
- 최대 파일 크기 제한 적용

---

### Task 6: SQLite metadata/job queue 구현

**Objective:** chunk 업로드 상태와 처리 작업을 SQLite에 저장한다.

**Files:**
- Create: `app/storage/sqlite.py`
- Create: `app/workers/queue.py`
- Test: `tests/test_sqlite_queue.py`

**Tables:**

- `recordings`
- `chunks`
- `jobs`
- `segments`

**Queue behavior:**

- enqueue chunk job
- fetch next pending job ordered by recording_id/chunk_index/created_at
- mark processing/completed/failed
- retry count 저장

---

### Task 7: chunk upload API 구현

**Objective:** Flutter 앱이 보낼 1분 chunk를 수신한다.

**Files:**
- Create: `app/api/recordings.py`
- Modify: `app/main.py`
- Test: `tests/test_recording_api.py`

**TDD cases:**

- 정상 업로드는 202 반환
- 같은 `recording_id + chunk_index` 중복은 409
- `chunk_index < 0`은 422
- 파일 없음은 422
- 너무 큰 파일은 413 또는 표준 에러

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

**Objective:** queued chunk를 STT 처리하고 결과를 DB에 저장한다.

**Files:**
- Create: `app/workers/processor.py`
- Test: `tests/test_processor.py`

**Rules:**

- 기본 worker concurrency = 1
- 처리 중 예외 발생 시 failed 상태와 error_message 저장
- mock STT로 테스트 가능해야 한다.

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

**Objective:** Mac mini 16GB 저메모리 조건에서 안전한 처리 정책을 결정한다.

**Files:**
- Create: `app/domain/resource_policy.py`
- Test: `tests/test_resource_policy.py`

**Behavior:**

- available memory < 5GB: base quantized, concurrency 1, diarization disabled/deferred
- available memory >= 5GB: small quantized allowed, concurrency 1, diarization deferred
- medium/large는 explicit opt-in 없이는 금지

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

**Objective:** 실제 로컬 STT backend를 subprocess adapter로 붙인다.

**Files:**
- Create: `app/stt/whisper_cpp.py`
- Test: `tests/test_whisper_cpp_adapter.py`
- Docs: `README.md`

**Rules:**

- 모델 다운로드는 자동 실행하지 않는다.
- `WHISPER_CPP_BIN`, `WHISPER_MODEL_PATH` 설정으로 binary/model 경로를 받는다.
- subprocess timeout과 stderr capture를 구현한다.
- 실제 STT 통합 테스트는 모델이 있을 때만 opt-in으로 실행한다.

---

### Task 15: diarization interface/noop 구현

**Objective:** 향후 화자분리를 붙일 수 있도록 인터페이스와 noop 구현을 먼저 둔다.

**Files:**
- Create: `app/diarization/base.py`
- Create: `app/diarization/noop.py`
- Test: `tests/test_diarization_interface.py`

**Rules:**

- MVP 기본은 noop
- full diarization implementation은 별도 벤치마크 후 결정
- API response schema는 speaker field를 미리 지원한다.

---

### Task 16: benchmark script 작성

**Objective:** Mac mini에서 모델별 속도/메모리를 측정한다.

**Files:**
- Create: `scripts/benchmark_stt.py`
- Docs: `docs/benchmarking.md`

**Measurements:**

- 1분 샘플 처리 시간
- peak RSS
- CPU 사용률 또는 elapsed time
- 모델별 결과: base-q5_0, small-q5_0

**Important:** 실제 모델 다운로드/벤치마크 실행은 사용자 승인 후 진행한다.

---

### Task 17: Flutter 앱 연동 계약 문서화

**Objective:** Flutter 녹음 앱이 정확히 어떤 request를 보내야 하는지 문서화한다.

**Files:**
- Create: `docs/flutter-upload-contract.md`

**Include:**

- multipart 예시
- `recording_id` 생성 위치
- `chunk_index` 증가 규칙
- retry 정책
- finalize 호출 시점
- 네트워크 오류 시 재전송 정책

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
pytest -q
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

STT backend 연동 이후:

```bash
python scripts/check_readiness.py
python scripts/benchmark_stt.py --sample samples/one-minute.wav --engine whisper-cpp --model base-q5_0
```

---

## 6. 리스크와 결정 필요 사항

1. Flutter 녹음 포맷
   - webm/opus, m4a/aac, wav 중 실제 포맷 확인 필요
   - ffmpeg normalization으로 흡수 가능하게 설계

2. 화자분리 품질
   - STT보다 훨씬 까다롭고 메모리 부담이 크다.
   - MVP에서는 STT 우선, diarization은 finalize 후 옵션으로 검증한다.

3. STT 모델 선택
   - 스크린샷 기준 여유 메모리 3.4GB 수준이라 base/small quantized부터 시작한다.
   - medium/large는 수동 opt-in만 허용한다.

4. 저장소 정책
   - 로컬 디스크에 raw chunk와 normalized wav가 쌓인다.
   - 보관 기간/자동 삭제 정책 필요.

5. 동시 사용자
   - 기본 설계는 단일 Mac mini의 개인/소규모 회의 처리다.
   - 다중 사용자/동시 회의는 큐 backlog와 처리 시간 SLA를 따로 잡아야 한다.

---

## 7. MVP 완료 기준

- Flutter 앱이 1분 chunk를 업로드할 수 있다.
- API는 chunk를 저장하고 202를 반환한다.
- 동일 `recording_id`의 chunk가 순서대로 처리된다.
- mock STT로 end-to-end 테스트가 통과한다.
- whisper.cpp adapter가 설정된 환경에서 1분 샘플을 처리한다.
- recording status API와 transcript API가 동작한다.
- Mac mini 16GB 기준 기본 동시성 1과 quantized 모델 설정이 문서/코드에 반영된다.
- diarization은 최소 noop/interface가 있고, full 구현은 벤치마크 후 진행 가능하다.
