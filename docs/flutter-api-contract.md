# Flutter ↔ STT Service API Contract

이 문서는 Flutter 녹음 앱이 STT 서비스 API를 호출/구독하는 방법을 정의한다. 서버 구현 변경 시 이 문서도 함께 갱신한다.

- Base URL: `http://<mac-mini-host>:8000/api/v1`
- 모든 path는 lowercase-hyphen-case
- 모든 요청에 `X-Request-Id` 헤더(UUIDv4) 권장. 서버는 응답에 같은 값을 echo한다. 없으면 서버가 부여.
- 에러는 항상 동일 envelope (`error.error_code / message / details / request_id`)
- 오디오 포맷: webm/opus, m4a/aac, wav 모두 허용. 서버에서 16kHz mono PCM으로 normalize.
- `/healthz`, `/readyz`, `/api/v1/auth/register`, `/api/v1/auth/login` 외의 앱 API는 `Authorization: Bearer {jwt}` 헤더가 필요하다.
- access token은 STT 서비스 자체 JWT다. ChatGPT/Codex/Hermes 토큰이 아니다.

---

## 1. 사용자 인증

### POST `/auth/register`

이메일/비밀번호 기반 회원가입. 가입 성공 시 바로 사용할 수 있는 JWT를 반환한다.

Request:

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123",
  "password_confirm": "secret-pass-123",
  "display_name": "사용자1"
}
```

Success — 201:

```json
{
  "user_id": "usr_01...",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

### POST `/auth/login`

Request:

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123"
}
```

Success — 200:

```json
{
  "user_id": "usr_01...",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

Flutter 저장값:

- `access_token`: 이후 모든 STT/LLM 요청의 Authorization 헤더에 사용
- `user_id`, `email`: 표시/디버깅용

Authorization 예:

```http
Authorization: Bearer eyJ...
```

---

## 2. LLM connection 관리

중요: 이 connection은 STT 백엔드 DB에 사용자별로 저장되는 앱용 연결이다. Hermes Agent의 Codex/ChatGPT 연결과 완전히 분리된다.

### POST `/llm-connections/codex/device/start`

Flutter 기본 Codex 연결 방식. 서버가 Hermes와 같은 device-code UX를 자체 구현한다. Hermes 계정/auth 파일은 사용하지 않는다.

Request:

```json
{
  "model": "gpt-5-codex"
}
```

Success — 201:

```json
{
  "deviceSessionId": "devsess_...",
  "verificationUri": "https://auth.openai.com/codex/device",
  "userCode": "ABCD-EFGH",
  "expiresIn": 900,
  "interval": 5,
  "status": "pending"
}
```

앱은 `verificationUri`와 `userCode`를 표시하고, 사용자가 인증 페이지에서 코드를 입력하는 동안 아래 status API를 polling한다.

### GET `/llm-connections/codex/device/status/{device_session_id}`

대기 중:

```json
{
  "status": "pending"
}
```

연결 완료:

```json
{
  "status": "connected",
  "connectionId": "llmconn_...",
  "provider": "codex",
  "accountEmail": null,
  "model": "gpt-5-codex"
}
```

만료:

```json
{
  "status": "expired"
}
```

주의: 응답에는 access token, refresh token, device_auth_id가 절대 나오지 않는다. 다른 사용자의 `device_session_id`는 404 처리한다.

### POST `/llm-connections/codex`

Legacy/manual-token endpoint. Flutter에서는 사용하지 않는다. 테스트/관리자용으로만 남겨둔다.

### POST `/llm-connections/openai-api-key`

Codex 공식 device/OAuth flow가 불확실할 때의 공식 API-key fallback.

Request:

```json
{
  "account_email": "user@example.com",
  "model": "gpt-4.1-mini",
  "api_key": "sk-...",
  "scopes": ["summary"]
}
```

Success 응답 shape는 Codex connection과 동일하며 `provider`는 `openai_api_key`다.

### GET `/llm-connections`

현재 로그인 사용자에게 연결된 활성 LLM connection 목록.

### DELETE `/llm-connections/{connection_id}`

현재 로그인 사용자의 connection만 revoke한다. 다른 사용자의 connection_id는 찾을 수 없는 것처럼 404 처리한다.

---

## 3. 녹음 라이프사이클 개요

```
[Flutter]                                   [STT API]
  │ recording 시작                                │
  ├── POST /recordings ─────────────────────►  recording_id 발급
  │ ◄── 201 {recording_id, status: created}        │
  │  - 16kHz mono PCM ring buffer 시작
  │                                               │
  ├── GET /recordings/{rid}/events  ──────────► SSE 연결 (구독 시작)
  │   (text/event-stream)                         │
  │                                               │
  │ 매 10초 청크 완성                              │
  ├── POST /recordings/{rid}/chunks  ───────►  202 queued
  │   (multipart, duration=10, overlap=2)         │
  │                                               │  worker가 청크 처리
  │ ◄── event: chunk_completed  ─────────────────┤  처리 완료시 SSE push
  │     data: {ChunkResult}                       │
  │                                               │
  │  ... 반복 ...                                  │
  │                                               │
  │ 사용자가 녹음 종료                              │
  ├── POST /recordings/{rid}/chunks  ───────►  마지막 청크 (is_final=true)
  ├── POST /recordings/{rid}/finalize ──────►  finalize 요청
  │                                               │
  │ ◄── event: finalize_started ─────────────────┤
  │ ◄── event: finalize_completed ───────────────┤  pyannote 재분석 끝
  │     (speaker 라벨 갱신됨 → 전체 재로드)
  │                                               │
  ├── GET /recordings/{rid}/transcript?format=markdown ── 최종 transcript
```

---

## 4. 레코딩 생성

### POST `/recordings`

새 녹음 세션을 시작하기 전에 서버에서 `recording_id`를 발급받는다. 이후 청크 업로드, SSE 구독, finalize, transcript 조회에 이 값을 그대로 사용한다.

- Authorization: required
- Request body: 없음

### 성공 응답 — 201 Created

```json
{
  "recording_id": "rec-0123456789abcdef0123456789abcdef",
  "status": "created",
  "request_id": "9f3a..."
}
```

Flutter 권장 흐름:

1. 사용자가 녹음 시작 버튼을 누르면 `POST /recordings` 호출
2. 응답의 `recording_id`를 현재 녹음 세션 상태에 저장
3. 같은 `recording_id`로 `/recordings/{recording_id}/events` 구독
4. 같은 `recording_id`로 `/recordings/{recording_id}/chunks` 업로드 시작

---

## 5. 청크 업로드

### POST `/recordings/{recording_id}/chunks`

- Content-Type: `multipart/form-data`
- Path:
  - `recording_id`: 같은 녹음을 식별하는 unique id (영숫자, 하이픈, 언더스코어만 허용, 1~64자)
- Form fields:
  | name | type | required | default | 설명 |
  |---|---|---|---|---|
  | `chunk_index` | int | yes | — | 0부터 단조증가 |
  | `started_at` | ISO8601 datetime | no | 서버 도착 시각 | recording 시작 시각 + (chunk_index × (duration - overlap)) 권장 |
  | `duration_sec` | float | no | 10.0 | 청크 음성 길이 |
  | `overlap_sec` | float | no | 2.0 | 이전 청크 끝과 겹치는 길이. 첫 청크는 0 |
  | `is_final` | bool | no | false | 마지막 청크면 true |
  | `client_chunk_id` | string | no | — | idempotency key (네트워크 재시도 시 중복 방지) |
- File field: `audio` — webm/m4a/wav. **권장: wav 16kHz mono PCM** (서버 처리 단계 절약)
- Body 크기 한도: 5 MB (10초 wav는 ~320KB로 충분)

### 성공 응답 — 202 Accepted

```json
{
  "recording_id": "meeting-20260518-001",
  "chunk_index": 0,
  "status": "queued",
  "request_id": "9f3a..."
}
```

### 에러 케이스

| HTTP | error_code | 의미 | Flutter 대응 |
|---|---|---|---|
| 409 | `DUPLICATE_CHUNK` | 같은 (recording_id, chunk_index) 이미 존재 | 재시도 X. 그대로 진행 (이전 업로드 성공한 것) |
| 422 | `INVALID_CHUNK_INDEX` | chunk_index < 0 또는 비정수 | 클라이언트 버그. 로그 |
| 422 | `INVALID_OVERLAP` | overlap_sec >= duration_sec 또는 first chunk에 overlap > 0 | 클라이언트 버그 |
| 422 | `MISSING_AUDIO` | 파일 누락 | 재전송 |
| 413 | `PAYLOAD_TOO_LARGE` | 5MB 초과 | 압축 후 재전송, 또는 사용자 알림 |
| 415 | `UNSUPPORTED_AUDIO_FORMAT` | ffmpeg가 읽지 못하는 포맷 | 클라이언트 버그 |
| 500 | `STORAGE_FAILURE` | 디스크 write 실패 | exponential backoff 재시도 |

### 재시도 정책 (Flutter 측)

- 네트워크 오류 (timeout, connection refused 등): exponential backoff max 3회 (1s, 2s, 4s)
- `client_chunk_id`를 같은 값으로 보내면 서버가 idempotent하게 처리 (DUPLICATE_CHUNK 응답이라도 무시하고 진행)
- 5xx 응답: 최대 5회 backoff
- 4xx 응답: 재시도 금지

---

## 6. SSE 이벤트 구독 (실시간 결과 수신)

### GET `/recordings/{recording_id}/events`

- Headers:
  - `Accept: text/event-stream`
  - `Last-Event-ID: <id>` (선택, 재연결 시 누락 이벤트 재전송)
- Response: `text/event-stream` 무한 스트림
- 연결 유휴 한도: 1시간. 서버가 닫으면 클라이언트 재연결.
- 서버는 15초마다 `heartbeat` 이벤트 전송 (proxy/방화벽 타임아웃 방지).

### 이벤트 종류

#### `chunk_completed`

청크 STT + diarization 완료. data는 `ChunkResult` 전체.

```
id: 47
event: chunk_completed
data: {"recording_id":"meeting-20260518-001","chunk_index":7,"status":"completed","received_at":"2026-05-18T10:30:15.123Z","processed_at":"2026-05-18T10:30:18.456Z","started_at":"2026-05-18T10:30:00.000Z","duration_sec":10.0,"overlap_sec":2.0,"diarization_mode":"registry","stt_model":"large-v3-q5_0","segments":[{"id":1234,"chunk_index":7,"start_sec":70.30,"end_sec":72.85,"text":"그러면 다음 주에 진행하는 걸로","speaker":"spk_meeting-20260518-001_01","confidence":0.91,"is_overlap":false}]}
```

#### `chunk_failed`

```
id: 48
event: chunk_failed
data: {"recording_id":"meeting-20260518-001","chunk_index":8,"error":{"error_code":"STT_TIMEOUT","message":"whisper subprocess exceeded 30s","details":{}}}
```

#### `chunk_overlap_updated`

청크 N+1 처리 시 청크 N의 마지막 2초 segments가 dedup으로 갱신된 경우. data에는 변경된 segments만 포함.

```
id: 49
event: chunk_overlap_updated
data: {"recording_id":"meeting-20260518-001","chunk_index":6,"replaced_segment_ids":[1220,1221],"new_segments":[{"id":1240,...}]}
```

#### `finalize_started`

```
id: 100
event: finalize_started
data: {"recording_id":"meeting-20260518-001","missing_chunks":[]}
```

#### `finalize_completed`

pyannote 재분석이 끝나서 speaker 라벨이 갱신되었을 수 있음. 클라이언트는 전체 segments를 재로드 권장.

```
id: 101
event: finalize_completed
data: {"recording_id":"meeting-20260518-001","diarization_finalized":true,"missing_chunks":[],"total_segments":342,"recording_duration_sec":3600.5}
```

#### `heartbeat`

```
id: 50
event: heartbeat
data: {"ts":"2026-05-18T10:30:30.000Z"}
```

### 재연결 패턴 (Flutter)

```dart
String? _lastEventId;

void connect(String recordingId) {
  final headers = <String, String>{'Accept': 'text/event-stream'};
  if (_lastEventId != null) headers['Last-Event-ID'] = _lastEventId!;

  final req = http.Request('GET', Uri.parse('$base/recordings/$recordingId/events'))
    ..headers.addAll(headers);

  http.Client().send(req).then((resp) {
    resp.stream
      .transform(utf8.decoder)
      .transform(const LineSplitter())
      .listen(_parseSseLine, onError: (_) => _scheduleReconnect(recordingId));
  });
}

void _parseSseLine(String line) {
  if (line.startsWith('id: ')) _pendingId = line.substring(4);
  else if (line.startsWith('event: ')) _pendingEvent = line.substring(7);
  else if (line.startsWith('data: ')) _pendingData = line.substring(6);
  else if (line.isEmpty) {  // 이벤트 종료
    _dispatch(_pendingEvent, _pendingData);
    if (_pendingId != null) _lastEventId = _pendingId;
    _pendingId = _pendingEvent = _pendingData = null;
  }
}

void _scheduleReconnect(String recordingId) {
  Future.delayed(const Duration(seconds: 2), () => connect(recordingId));
  // 재연결 후 누락 보정: GET /recordings/{recording_id} 한번 호출해서 전체 상태 동기화
  _refreshAll(recordingId);
}
```

---

## 7. ChunkResult 스키마 (상세)

| field | type | nullable | 설명 |
|---|---|---|---|
| `recording_id` | string | no | path와 동일 |
| `chunk_index` | int | no | 0부터 |
| `status` | enum | no | `queued` / `processing` / `completed` / `failed` |
| `received_at` | ISO8601 | no | 서버 도착 시각 |
| `processed_at` | ISO8601 | yes | 처리 완료 시각 (status=completed 시) |
| `started_at` | ISO8601 | no | recording 시작 기준 절대 시각 |
| `duration_sec` | float | no | 청크 길이 |
| `overlap_sec` | float | no | overlap 길이 |
| `diarization_mode` | enum | no | `disabled` / `registry` / `registry+finalize` |
| `stt_model` | string | no | 실제 사용된 모델명 (auto-downgrade 결과 반영) |
| `segments` | array | no | TranscriptSegment[] |

### TranscriptSegment

| field | type | nullable | 설명 |
|---|---|---|---|
| `id` | int | no | 서버 부여 PK |
| `chunk_index` | int | no | 어느 청크에서 나온 segment인지 |
| `start_sec` | float | no | recording 시작 0초 기준 절대 초 |
| `end_sec` | float | no | 동일 |
| `text` | string | no | STT 결과 텍스트 (한국어) |
| `speaker` | string | yes | speaker_id. `spk_{recording_id}_{nn}` 또는 `uncertain` 또는 null |
| `confidence` | float | yes | 0.0~1.0 |
| `is_overlap` | bool | no | true면 후속 청크 처리 시 갱신 가능 |

---

## 8. 상태 / 트랜스크립트 조회 (폴링 fallback)

### GET `/recordings/{recording_id}`

전체 recording 상태 + 청크 진행률 + 화자 목록.

```json
{
  "recording_id": "meeting-20260518-001",
  "status": "processing",
  "created_at": "2026-05-18T10:30:00.000Z",
  "finalized_at": null,
  "diarization_finalized_at": null,
  "total_chunks_received": 12,
  "chunks_completed": 11,
  "chunks_failed": 0,
  "speakers": [
    {"speaker_id": "spk_meeting-20260518-001_01", "first_seen_sec": 0.5, "segment_count": 23},
    {"speaker_id": "spk_meeting-20260518-001_02", "first_seen_sec": 12.0, "segment_count": 18}
  ],
  "stt_model": "large-v3-q5_0",
  "diarization_mode": "registry"
}
```

### GET `/recordings/{recording_id}/chunks/{chunk_index}`

청크 단위 `ChunkResult`. SSE 누락 보정용.

### GET `/recordings/{recording_id}/transcript?format=json|text|markdown`

전체 transcript.

- `json`: `{segments: TranscriptSegment[]}` 절대 시간 오름차순
- `text`: 화자 라벨 prefix 붙은 plain text
- `markdown`: 화자별 그룹핑 + 시간 인덱스

예 (`format=markdown`):

```markdown
# Meeting 20260518-001

_2026-05-18 10:30:00 ~ 11:30:30_

**[00:00:00] spk_..._01**
> 안녕하세요 회의 시작하겠습니다

**[00:00:12] spk_..._02**
> 네 자료 공유드릴게요
```

---

## 9. 종료 / Finalize

### POST `/recordings/{recording_id}/finalize`

- Body: 없음 (또는 `{}`)
- 동작:
  - 마지막 `is_final=true` 청크가 처리됐는지 확인
  - 누락된 chunk_index가 있으면 details에 표시
  - `finalize_pyannote` job을 enqueue (메모리 여유 있을 때)
- 응답:
  ```json
  {
    "recording_id": "meeting-20260518-001",
    "status": "finalize_queued",
    "missing_chunks": [],
    "request_id": "..."
  }
  ```
- finalize 완료는 SSE `finalize_completed` 이벤트로 통지.

---

## 10. 요약 생성 / 조회

### POST `/recordings/{recording_id}/summary`

현재 로그인 사용자의 recording과 LLM connection을 검증한 뒤 summary row를 생성한다.

Request:

```json
{
  "llmConnectionId": "llmconn_...",
  "summaryType": "meeting_minutes"
}
```

Success — 201:

```json
{
  "recordingId": "meeting-20260518-001",
  "summaryId": "sum_...",
  "llmConnectionId": "llmconn_...",
  "provider": "codex",
  "model": "gpt-5-codex",
  "markdown": "# Meeting Summary\n..."
}
```

서버 검증:

- `recording.user_id == current_user.id`
- `llm_connection.user_id == current_user.id`
- connection이 revoked 상태가 아님
- transcript segment가 하나 이상 존재함

현재 MVP 구현은 Hermes를 호출하지 않고 local placeholder markdown을 저장한다. 실제 Codex/OpenAI provider adapter는 공식 호출 방식 확정 후 이 내부 구현을 교체한다.

### GET `/recordings/{recording_id}/summary`

현재 로그인 사용자의 summary 목록만 반환한다.

---

## 11. Flutter 측 권장 아키텍처

```
AudioCapture (16kHz mono PCM)
      │
      ▼
RingBuffer (12s capacity)        ← 마지막 2초 = 다음 청크 overlap
      │
      ▼ (매 10초)
ChunkAssembler                   ← 첫 청크 [0,10], 이후 [10N-2, 10N+8]
      │
      ▼
Uploader (POST /chunks)          ← exponential backoff 재시도
      │
      └─────────────────┐
                        ▼
                   TranscriptStore  ◄── SseClient (GET /events)
                        │
                        ▼
                    UI (segments 정렬 + speaker 그룹핑)
```

### Static Aggregation 규칙

1. 받은 `ChunkResult`를 `chunk_index` 키로 저장 (Map<int, ChunkResult>)
2. 같은 chunk_index 재도착 시 그대로 교체 (overlap dedup 반영)
3. `chunk_overlap_updated` 이벤트는 segment id 단위 patch
4. UI에 표시할 때: `chunks.values.expand((c) => c.segments).sort by start_sec`
5. 연속된 같은 speaker는 한 turn으로 묶기 (UI 가독성)
6. `is_overlap=true` segment는 잠정 표시 가능, 다음 청크 도착 시 교체

### 첫 청크 / 후속 청크 시간 계산

```
firstChunk:   started_at = recordingStartTs,
              duration_sec = 10, overlap_sec = 0,
              audio = [0..10s]

chunk N (N>=1):
              started_at = recordingStartTs + (10-2) * N seconds = recordingStartTs + 8N
              duration_sec = 10, overlap_sec = 2
              audio = [8N-2 .. 8N+8] (즉 마지막 2초 + 새 8초)

absolute start time of segment in chunk N
  = chunks[N].started_at + (segment.start_within_chunk_sec - overlap_sec)
  = recordingStartTs + 8N + (rel - 2)
```

서버가 이미 절대 시간으로 환산해 segments를 반환하므로 Flutter는 추가 계산 불필요. 단 `started_at`을 정확히 보내는 것이 중요.

---

## 12. 에러 envelope 표준

```json
{
  "error": {
    "error_code": "STT_TIMEOUT",
    "message": "human-readable description",
    "details": { "...optional context": "..." },
    "request_id": "9f3a..."
  }
}
```

에러 코드 일람:

- `INVALID_RECORDING_ID`, `INVALID_CHUNK_INDEX`, `INVALID_OVERLAP`, `MISSING_AUDIO`
- `DUPLICATE_CHUNK`
- `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_AUDIO_FORMAT`
- `RECORDING_NOT_FOUND`, `CHUNK_NOT_FOUND`
- `STORAGE_FAILURE`, `DB_FAILURE`
- `STT_FAILURE`, `STT_TIMEOUT`, `STT_MODEL_NOT_LOADED`
- `EMBEDDING_FAILURE`
- `FINALIZE_BUSY` (이미 진행 중)

---

## 13. 헬스 / readiness

- `GET /healthz` — 서버 alive (200 OK)
- `GET /readyz` — 의존성 점검:
  ```json
  {
    "ffmpeg": true,
    "whisper_cpp_bin": true,
    "whisper_model_loaded": true,
    "mysql": true,
    "data_dir_writable": true,
    "embedding_model_ready": true,
    "available_memory_gb": 11.4,
    "active_stt_model": "large-v3-q5_0",
    "diarization_mode": "registry+finalize"
  }
  ```
- 하나라도 false면 503 반환.

---

## 14. 버전 / 변경 정책

- API 호환성 깨지는 변경은 `/api/v2` 로 분리.
- 마이너 필드 추가는 v1 유지. Flutter는 unknown field를 무시한다.
- 이 문서가 단일 source of truth. 서버/Flutter 양측은 본 문서와 동기화 유지.
