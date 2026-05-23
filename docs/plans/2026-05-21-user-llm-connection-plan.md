# User Auth and User-Scoped LLM Connection Implementation Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** Flutter 앱 사용자별 로그인/session과 사용자별 LLM 연결 정보를 STT 백엔드 안에 구현해, 요약/분석 호출이 반드시 해당 사용자의 LLM credential로만 실행되도록 한다.

**Architecture:** Hermes Agent의 Codex/ChatGPT 연결은 서버 운영/개발용으로 고정하고, 앱 사용자 요약 경로에서는 절대 호출하지 않는다. STT 백엔드는 자체 FastAPI 라우터, DB 테이블, token encryption layer, provider adapter를 갖고 `current_user -> recording.user_id -> llm_connection.user_id` 검증 후 요약 작업을 수행한다.

**Tech Stack:** Python 3.11+, FastAPI, SQLAlchemy 2, Alembic, MySQL 8.0, cryptography AES-GCM/Fernet, pytest. MVP provider는 공식 구현이 확실한 `openai_api_key`를 우선 지원하고, Codex/ChatGPT device flow는 공식 OAuth/token API 가능성 확인 후 별도 adapter로 추가한다.

---

## 0. Feasibility Review

### 0.1 가능한 부분

- 앱 사용자 식별, 초대코드 기반 activation, app session token 발급/검증은 현재 FastAPI 구조에 자연스럽게 추가 가능하다.
- 사용자별 `recording_id`, chunks, segments, transcript, summary 소유권 검증도 현재 ORM에 `user_id`를 추가하는 방식으로 구현 가능하다.
- 사용자별 LLM credential 저장은 DB 암호문 + 환경변수 encryption key 방식으로 구현 가능하다.
- `POST /api/v1/recordings/{recording_id}/summary` API와 meeting summary 저장은 현재 transcript API 위에 추가 가능하다.
- Hermes auth/provider 설정은 전혀 건드릴 필요가 없다. Python 코드에서 Hermes CLI나 Hermes auth 파일을 호출하지 않으면 분리된다.

### 0.2 리스크 / 결정 필요 사항

1. Codex/ChatGPT 구독 계정 연결
   - 백엔드에서 사용자별 Codex/ChatGPT 구독 계정으로 API 호출하려면 공식 OAuth/device flow 또는 공식 token API가 필요하다.
   - 공식 지원이 불확실하면, MVP는 `OpenAI API Key 직접 등록`으로 시작해야 한다.
   - 비공식 세션 쿠키/CLI auth 파일 재사용은 금지한다. Hermes 계정 오염과 provider 정책 리스크가 크다.

2. 현재 인증 구현
   - 현재 `app/api/auth.py`는 전체 API를 단일 `API_TOKEN`으로 보호하는 shared-token middleware다.
   - 사용자별 분리에는 부족하다. 이를 public auth endpoints + app_session 기반 `current_user` dependency로 교체해야 한다.

3. 현재 DB 스키마
   - 현재 `recordings.recording_id`가 primary key이고 user scope가 없다.
   - 사용자별 격리를 위해 `recordings.user_id`를 추가하고, 조회/업로드/이벤트/요약 모든 경로에서 user check가 필요하다.
   - `chunks`, `segments`, `voice_profiles`, `events`, `jobs`는 `recording_id`로 recording을 따라가거나 직접 `user_id`를 둘 수 있다. 보안 검증 단순화를 위해 핵심 조회 테이블에는 `user_id`를 직접 두는 것을 권장한다.

4. 토큰 암호화 키
   - `LLM_TOKEN_ENCRYPTION_KEY` 또는 `APP_SECRET_KEY`가 필요하다.
   - `.env` 수정은 프로젝트 규칙상 사용자 승인 후만 한다. 구현은 settings 필드만 추가하고 실제 값 주입은 별도 승인으로 진행한다.

---

## 1. Target API

### Auth MVP

- `POST /api/v1/auth/activate`
  - body: `{ "inviteCode": "SMK-USER-001", "deviceName": "iPhone", "devicePublicId": "..." }`
  - response: `{ "userId": "usr_...", "sessionToken": "app_sess_...", "displayName": "..." }`

- `POST /api/v1/auth/refresh`
  - Authorization: Bearer app_session_token
  - response: new app session token

- `POST /api/v1/auth/logout`
  - Authorization: Bearer app_session_token
  - revokes current session

### LLM Connections MVP

- `POST /api/v1/llm-connections/openai-api-key`
  - Authorization: Bearer app_session_token
  - body: `{ "apiKey": "sk-...", "accountEmail": "optional", "model": "gpt-4.1-mini" }`
  - stores encrypted key only; never returns key

- `GET /api/v1/llm-connections`
  - returns only metadata: connection id, provider, email, model, status, created_at

- `DELETE /api/v1/llm-connections/{connection_id}`
  - marks revoked; does not expose token

### Codex Device Flow Placeholder

Only implement after official feasibility is confirmed:

- `POST /api/v1/llm-connections/codex/device/start`
- `GET /api/v1/llm-connections/codex/device/status/{device_session_id}`

Until then, return `501 PROVIDER_NOT_SUPPORTED` or hide from Flutter UI.

### Summary

- `POST /api/v1/recordings/{recording_id}/summary`
  - Authorization: Bearer app_session_token
  - body: `{ "llmConnectionId": "llmconn_...", "summaryType": "meeting_minutes" }`
  - checks:
    - recording belongs to current user
    - connection belongs to current user
    - transcript exists
  - response: `{ "recordingId": "...", "summaryId": "sum_...", "markdown": "..." }`

- `GET /api/v1/recordings/{recording_id}/summary`
  - returns saved summaries for current user's recording only

---

## 2. Data Model Plan

### New tables

```text
user_accounts
- id varchar(32) primary key       # usr_...
- display_name varchar(128)
- invite_code_hash varchar(255) nullable
- disabled_at datetime nullable
- created_at datetime

user_devices
- id varchar(32) primary key       # dev_...
- user_id varchar(32) fk user_accounts.id
- device_name varchar(128)
- device_public_id varchar(128)
- created_at datetime
- last_seen_at datetime nullable

app_sessions
- id varchar(32) primary key       # sess_...
- user_id varchar(32) fk user_accounts.id
- device_id varchar(32) fk user_devices.id
- session_token_hash varchar(255)
- expires_at datetime
- revoked_at datetime nullable
- created_at datetime

llm_connections
- id varchar(32) primary key       # llmconn_...
- user_id varchar(32) fk user_accounts.id
- provider varchar(32)             # openai_api_key, codex_device, etc.
- account_email varchar(255) nullable
- model varchar(128)
- status varchar(32)               # connected, revoked, expired, failed
- encrypted_access_token text nullable
- encrypted_refresh_token text nullable
- encrypted_api_key text nullable
- token_expires_at datetime nullable
- scopes json nullable
- created_at datetime
- updated_at datetime
- revoked_at datetime nullable

meeting_summaries
- id varchar(32) primary key       # sum_...
- user_id varchar(32) fk user_accounts.id
- recording_id varchar(64)
- llm_connection_id varchar(32) fk llm_connections.id
- provider varchar(32)
- model varchar(128)
- summary_type varchar(64)
- markdown mediumtext/text
- created_at datetime
```

### Existing table changes

Minimum required:

```text
recordings
+ user_id varchar(32) nullable first migration, then not null after backfill policy
+ title varchar(255) nullable
+ started_at datetime nullable
+ ended_at datetime nullable
+ index(user_id, recording_id)
```

Recommended direct user_id addition for simpler authorization and future cleanup:

```text
chunks + user_id varchar(32), index(user_id, recording_id, chunk_index)
segments + user_id varchar(32), index(user_id, recording_id, start_sec)
voice_profiles + user_id varchar(32), index(user_id, recording_id)
events + user_id varchar(32), index(user_id, recording_id, id)
jobs + user_id varchar(32), index(user_id, status, created_at)
```

---

## 3. Implementation Tasks

### Task 1: Add auth domain models and migration

**Objective:** 사용자/account/session/LLM/summary 테이블과 기존 recording user scope를 DB에 추가한다.

**Files:**
- Modify: `app/storage/orm.py`
- Create: `alembic/versions/0002_user_auth_llm_connections.py`
- Test: `tests/test_user_auth_models.py`

**Steps:**
1. ORM에 `UserAccount`, `UserDevice`, `AppSession`, `LlmConnection`, `MeetingSummary` 추가.
2. `Recording`에 `user_id`, `title`, `started_at`, `ended_at` 추가.
3. 가능하면 `Chunk`, `Segment`, `VoiceProfile`, `Event`, `Job`에도 `user_id` 추가.
4. Alembic 0002 migration 작성.
5. SQLite/MySQL 호환 가능한 단위 테스트 작성.

**Verification:**
- `uv run pytest tests/test_user_auth_models.py -q`
- `alembic upgrade head`는 사용자 DB 준비 후 별도 실행.

### Task 2: Token hashing and encryption utilities

**Objective:** app session token은 hash로만 저장하고, LLM credential은 암호화 저장한다.

**Files:**
- Create: `app/security/tokens.py`
- Create: `app/security/crypto.py`
- Modify: `app/settings.py`
- Test: `tests/test_security_tokens.py`, `tests/test_security_crypto.py`

**Rules:**
- session token 원문은 발급 시 한 번만 반환.
- DB에는 `sha256` 또는 HMAC hash만 저장.
- LLM credential은 AES-GCM/Fernet 암호문 저장.
- 로그/에러에 token 원문 출력 금지.
- `llm_token_encryption_key` setting은 추가하되 `.env` 실제 값은 작성하지 않는다.

### Task 3: Replace shared API_TOKEN middleware with user session dependency

**Objective:** shared `API_TOKEN` 방식에서 사용자별 `Authorization: Bearer app_sess_...` 인증으로 전환한다.

**Files:**
- Modify: `app/api/auth.py`
- Create: `app/domain/auth.py`
- Modify: `app/main.py`
- Test: `tests/test_api_auth.py`

**Rules:**
- Public paths: `/healthz`, `/readyz`, `/docs`, `/openapi.json`, `/api/v1/auth/activate`.
- Protected endpoints use dependency `CurrentUser = Depends(get_current_user)`.
- Missing token: 401 `AUTH_REQUIRED`.
- Invalid/revoked/expired session: 403 `AUTH_INVALID` or `AUTH_EXPIRED`.

### Task 4: Implement invite-code activation

**Objective:** 3명 MVP용 초대코드 기반 사용자 activation을 구현한다.

**Files:**
- Create: `app/api/auth_routes.py`
- Create: `app/services/auth_service.py`
- Modify: `app/main.py`
- Test: `tests/test_auth_activate.py`

**Behavior:**
- `POST /api/v1/auth/activate` accepts invite code and device info.
- Valid invite code creates/fetches user, creates device, creates app session.
- Returns user id and app session token.
- Reusing disabled invite/user returns 403.

### Task 5: User-scope all recording endpoints

**Objective:** 모든 recording/chunk/transcript/finalize/events endpoint가 current user 소유 데이터만 다루도록 한다.

**Files:**
- Modify: `app/api/recordings.py`
- Modify: `app/workers/queue.py`
- Modify: `app/workers/events.py`
- Modify: `app/workers/processor.py`
- Test: `tests/test_recording_user_scope.py`

**Rules:**
- 새 recording 생성 시 `user_id=current_user.id` 저장.
- 조회 시 `recording_id + user_id`로 조회.
- `recording.user_id != current_user.id`이면 403 또는 존재를 숨기려면 404. 보안상 404 권장.
- jobs/events에도 user_id를 실어 worker와 SSE filtering을 명확히 한다.

### Task 6: Implement LLM connection CRUD with OpenAI API key MVP

**Objective:** 사용자별 LLM connection 저장/조회/삭제를 구현한다.

**Files:**
- Create: `app/api/llm_connections.py`
- Create: `app/services/llm_connections.py`
- Create: `app/llm/base.py`
- Create: `app/llm/openai_api_key.py`
- Modify: `app/main.py`
- Test: `tests/test_llm_connections.py`

**Behavior:**
- API key 저장 시 즉시 암호화.
- list response에는 token/api key 절대 포함하지 않음.
- delete는 hard delete 대신 `revoked_at`, `status=revoked`.
- 다른 user connection id 접근은 404/403.

### Task 7: Implement summary generation endpoint

**Objective:** transcript를 사용자별 LLM credential로 요약하고 결과를 저장한다.

**Files:**
- Create: `app/api/summaries.py` 또는 extend `app/api/recordings.py`
- Create: `app/services/summary_service.py`
- Create: `app/llm/prompts.py`
- Test: `tests/test_summary_api.py`

**Core validation:**
```python
current_user = authenticate(app_session_token)
recording = get_recording_for_user(recording_id, current_user.id)
connection = get_llm_connection_for_user(llm_connection_id, current_user.id)
```

**Rules:**
- transcript 없는 recording은 409 `TRANSCRIPT_NOT_READY`.
- revoked/expired connection은 409 `LLM_CONNECTION_UNAVAILABLE`.
- LLM provider failure는 502 `LLM_PROVIDER_ERROR`.
- summary 저장 시 `user_id`, `recording_id`, `llm_connection_id`, `provider`, `model` 모두 기록.

### Task 8: Codex/ChatGPT device flow feasibility spike

**Objective:** 공식적으로 사용자별 Codex/ChatGPT device flow를 백엔드에서 사용할 수 있는지 확인한다.

**Files:**
- Create: `docs/research/codex-device-flow-feasibility.md`
- Optional create: `app/llm/codex_device.py` only if official API exists

**Checklist:**
- 공식 문서에서 device authorization endpoint 확인.
- access token으로 요약/analysis API 호출 가능한지 확인.
- refresh token 수명/회수 정책 확인.
- ToS/정책 위반 소지가 없는지 확인.
- Hermes auth.json, Codex CLI local auth, browser cookie 재사용은 명시적으로 금지.

### Task 9: Flutter contract update

**Objective:** Flutter가 activation, session token 저장, LLM connection, summary 요청을 구현할 수 있도록 문서화한다.

**Files:**
- Modify: `docs/flutter-api-contract.md`
- Test/Verification: 문서 예시 curl 또는 HTTP request 검토

**Include:**
- `Authorization: Bearer app_session_token` 적용 위치.
- `connectionId`는 metadata만 저장하고 token은 앱에 저장하지 않는다는 점.
- 401/403/409/502 처리 UX.

---

## 4. Security Requirements

- Hermes CLI, Hermes config, Hermes auth file, Hermes provider switching은 앱 사용자 LLM 호출 경로에서 절대 사용하지 않는다.
- LLM credential 원문은 DB, 로그, response, exception에 남기지 않는다.
- 모든 user-owned data access는 `current_user.id`로 scope를 좁힌다.
- `recording_id` 단독 조회 금지. 항상 user scope와 함께 조회한다.
- connection id 단독 조회 금지. 항상 user scope와 함께 조회한다.
- `.env`, 실제 encryption key, 실제 API key, provider token은 사용자 승인 없이 작성/수정하지 않는다.

---

## 5. Recommended MVP Sequence

1. DB/ORM migration으로 user scope를 먼저 만든다.
2. app session 인증을 붙인다.
3. recording endpoints에 user scope를 적용한다.
4. OpenAI API key 기반 LLM connection을 구현한다.
5. summary endpoint를 구현한다.
6. Flutter contract를 갱신한다.
7. Codex/ChatGPT device flow는 공식 가능성 확인 후 별도 구현한다.

이 순서가 안전한 이유:
- 보안 경계(user_id)가 먼저 생긴다.
- Hermes 계정과 앱 사용자 credential이 섞일 여지가 없다.
- Codex device flow가 불확실해도 MVP 요약 기능은 OpenAI API key로 진행 가능하다.
