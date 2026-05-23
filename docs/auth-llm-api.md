# Auth / LLM Connection API

최근 추가된 사용자 인증 및 사용자별 LLM 연결 API 문서다.

- Base URL: `http://<mac-mini-host>:8000/api/v1`
- Swagger UI: `http://<mac-mini-host>:8000/docs`
- OpenAPI JSON: `http://<mac-mini-host>:8000/openapi.json`
- `/auth/register`, `/auth/login` 외의 API는 JWT 필요
- JWT는 STT 서비스 자체 로그인 토큰이며 ChatGPT/Codex/Hermes 토큰이 아니다.
- Hermes Agent의 Codex/ChatGPT 계정은 이 API에서 사용하지 않는다.

Authorization header:

```http
Authorization: Bearer {jwt}
```

---

## 1. 회원가입

### POST `/auth/register`

이메일/비밀번호/비밀번호확인으로 사용자를 생성한다. 성공하면 바로 사용할 수 있는 JWT를 반환한다.

Request:

```http
POST /api/v1/auth/register
Content-Type: application/json
```

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123",
  "password_confirm": "secret-pass-123",
  "display_name": "사용자1"
}
```

Fields:

| field | required | 설명 |
|---|---:|---|
| `email` | yes | 로그인 이메일. 서버에서 trim/lowercase 처리 |
| `password` | yes | 8~128자 |
| `password_confirm` | yes | `password`와 동일해야 함 |
| `display_name` | no | 표시 이름, 최대 128자 |

Success — `201 Created`:

```json
{
  "user_id": "usr_0123456789abcdefabcd",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

주요 에러:

| HTTP | error_code | 의미 |
|---:|---|---|
| 409 | `EMAIL_ALREADY_REGISTERED` | 이미 등록된 이메일 |
| 422 | `PASSWORD_MISMATCH` | 비밀번호/확인이 다름 |
| 422 | FastAPI validation | 이메일 형식, 비밀번호 길이 오류 |

curl 예시:

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{
    "email":"user@example.com",
    "password":"secret-pass-123",
    "password_confirm":"secret-pass-123",
    "display_name":"사용자1"
  }'
```

---

## 2. 로그인

### POST `/auth/login`

이메일/비밀번호로 로그인하고 JWT를 발급받는다.

Request:

```http
POST /api/v1/auth/login
Content-Type: application/json
```

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123"
}
```

Success — `200 OK`:

```json
{
  "user_id": "usr_0123456789abcdefabcd",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

주요 에러:

| HTTP | error_code | 의미 |
|---:|---|---|
| 403 | `INVALID_CREDENTIALS` | 이메일 또는 비밀번호 오류, 또는 비활성 사용자 |

Flutter 저장 권장:

- `access_token`: secure storage 저장
- `user_id`, `email`: 로컬 상태/표시용
- 이후 모든 recording/LLM 요청에 `Authorization: Bearer {jwt}` 추가

curl 예시:

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"user@example.com","password":"secret-pass-123"}'
```

---

## 3. LLM 연결 등록 — Codex/ChatGPT device flow

Flutter 앱에서 사용해야 하는 기본 연결 방식이다. Hermes의 Codex 연결 UX와 동일하게 서버가 코드를 발급하고, 사용자가 ChatGPT/Codex 인증 페이지에 코드를 입력하면 STT 서버가 사용자별 `llm_connection`을 생성한다.

중요:

- 이 API는 Hermes 계정을 사용하지 않는다.
- Hermes `~/.hermes/auth.json`, Codex CLI `~/.codex/auth.json`을 읽거나 수정하지 않는다.
- OpenAI/Codex device auth 응답에서 받은 token은 STT DB에 사용자별로 암호화 저장된다.
- 응답에는 access token / refresh token / device_auth_id가 절대 포함되지 않는다.

### POST `/llm-connections/codex/device/start`

Codex device flow를 시작하고 앱에 표시할 인증 URL과 사용자 코드를 반환한다.

Request:

```http
POST /api/v1/llm-connections/codex/device/start
Authorization: Bearer ***
Content-Type: application/json
```

```json
{
  "model": "gpt-5-codex"
}
```

Success — `201 Created`:

```json
{
  "deviceSessionId": "devsess_0123456789abcdefabcd",
  "verificationUri": "https://auth.openai.com/codex/device",
  "userCode": "ABCD-EFGH",
  "expiresIn": 900,
  "interval": 5,
  "status": "pending"
}
```

Flutter 표시 예:

```text
브라우저에서 아래 주소를 여세요.
https://auth.openai.com/codex/device

아래 코드를 입력하세요.
ABCD-EFGH
```

### GET `/llm-connections/codex/device/status/{device_session_id}`

사용자가 코드를 입력했는지 확인한다. Flutter는 `interval` 값을 기준으로 polling한다.

Request:

```http
GET /api/v1/llm-connections/codex/device/status/devsess_0123456789abcdefabcd
Authorization: Bearer ***
```

대기 중 — `200 OK`:

```json
{
  "status": "pending"
}
```

완료 — `200 OK`:

```json
{
  "status": "connected",
  "connectionId": "llmconn_0123456789abcdefabcd",
  "provider": "codex",
  "accountEmail": null,
  "model": "gpt-5-codex"
}
```

만료 — `200 OK`:

```json
{
  "status": "expired"
}
```

소유권 규칙:

- `device_session_id`는 생성한 사용자만 조회 가능하다.
- 다른 사용자가 조회하면 `404 OAUTH_DEVICE_FLOW_NOT_FOUND`를 반환한다.
- 완료 후 생성되는 `llm_connection.user_id`는 반드시 현재 사용자 ID다.

### POST `/llm-connections/codex`

수동 토큰 등록용 legacy endpoint다. Flutter UX에서는 사용하지 않는다. 테스트/관리자용으로만 남겨둔다.

---

## 4. LLM 연결 등록 — OpenAI API Key fallback

### POST `/llm-connections/openai-api-key`

Codex/ChatGPT 구독 계정의 공식 OAuth/device flow가 불확실할 때 사용할 수 있는 공식 API key 방식 fallback이다.

Request:

```http
POST /api/v1/llm-connections/openai-api-key
Authorization: Bearer {jwt}
Content-Type: application/json
```

```json
{
  "account_email": "openai-billing-user@example.com",
  "model": "gpt-4.1-mini",
  "api_key": "sk-...",
  "scopes": ["summary"]
}
```

Fields:

| field | required | default | 설명 |
|---|---:|---|---|
| `account_email` | no | null | 표시용 계정 이메일 |
| `model` | no | `gpt-4.1-mini` | 사용할 OpenAI API 모델명 |
| `api_key` | yes | — | OpenAI API key. DB에 암호화 저장 |
| `scopes` | no | `[]` | 용도 표시 |

Success — `201 Created`:

```json
{
  "connection_id": "llmconn_0123456789abcdefabcd",
  "provider": "openai_api_key",
  "account_email": "openai-billing-user@example.com",
  "model": "gpt-4.1-mini",
  "status": "connected",
  "scopes": ["summary"],
  "created_at": "2026-05-21T12:00:00",
  "updated_at": "2026-05-21T12:00:00"
}
```

---

## 5. LLM 연결 목록 조회

### GET `/llm-connections`

현재 로그인 사용자에게 연결된 활성 LLM connection 목록만 반환한다.

Request:

```http
GET /api/v1/llm-connections
Authorization: Bearer {jwt}
```

Success — `200 OK`:

```json
{
  "connections": [
    {
      "connection_id": "llmconn_0123456789abcdefabcd",
      "provider": "codex",
      "account_email": "chatgpt-user@example.com",
      "model": "gpt-5-codex",
      "status": "connected",
      "scopes": ["summary"],
      "created_at": "2026-05-21T12:00:00",
      "updated_at": "2026-05-21T12:00:00"
    }
  ]
}
```

특징:

- revoked/deleted connection은 목록에서 제외된다.
- 다른 사용자의 connection은 절대 반환되지 않는다.
- token/api_key 원문은 반환되지 않는다.

curl 예시:

```bash
curl http://localhost:8000/api/v1/llm-connections \
  -H "Authorization: Bearer $JWT"
```

---

## 6. LLM 연결 삭제 / 해제

### DELETE `/llm-connections/{connection_id}`

현재 로그인 사용자의 LLM connection을 revoke한다. 물리 삭제가 아니라 `status=revoked`, `revoked_at`을 기록하는 soft delete다.

Request:

```http
DELETE /api/v1/llm-connections/llmconn_0123456789abcdefabcd
Authorization: Bearer {jwt}
```

Success — `204 No Content`

응답 body 없음.

주요 에러:

| HTTP | error_code | 의미 |
|---:|---|---|
| 404 | `LLM_CONNECTION_NOT_FOUND` | 없는 connection, 이미 revoked, 또는 다른 사용자의 connection |

curl 예시:

```bash
curl -X DELETE http://localhost:8000/api/v1/llm-connections/llmconn_0123456789abcdefabcd \
  -H "Authorization: Bearer $JWT"
```

---

## 7. 요약 생성 시 LLM connection 사용

### POST `/recordings/{recording_id}/summary`

최근 추가된 summary API는 recording과 LLM connection 소유권을 검증한다.

Request:

```http
POST /api/v1/recordings/{recording_id}/summary
Authorization: Bearer {jwt}
Content-Type: application/json
```

```json
{
  "llmConnectionId": "llmconn_0123456789abcdefabcd",
  "summaryType": "meeting_minutes"
}
```

서버 검증:

```text
recording.user_id == current_user.id
llm_connection.user_id == current_user.id
llm_connection.status == connected
llm_connection.revoked_at is null
```

Success — `201 Created`:

```json
{
  "recordingId": "meeting-001",
  "summaryId": "sum_0123456789abcdefabcd",
  "llmConnectionId": "llmconn_0123456789abcdefabcd",
  "provider": "codex",
  "model": "gpt-5-codex",
  "markdown": "# Meeting Summary\n..."
}
```

주요 에러:

| HTTP | error_code | 의미 |
|---:|---|---|
| 404 | `RECORDING_NOT_FOUND` | 없거나 다른 사용자의 recording |
| 404 | `LLM_CONNECTION_NOT_FOUND` | 없거나 다른 사용자의 connection 또는 revoked |
| 409 | `TRANSCRIPT_NOT_READY` | segment/transcript가 아직 없음 |

주의:

- 현재 summary body는 MVP placeholder다.
- 실제 Codex/OpenAI 호출은 provider adapter 붙인 뒤 교체 예정이다.
- 그래도 사용자/recording/connection 검증과 summary 저장 흐름은 이미 완성되어 있다.

---

## 8. 공통 인증 에러

| HTTP | error_code | 의미 |
|---:|---|---|
| 401 | `AUTH_REQUIRED` | Authorization Bearer JWT 없음 |
| 403 | `AUTH_INVALID` | JWT 만료/위조/잘못된 토큰 |

---

## 9. Swagger로 퉁칠 수 있는지

가능은 하지만 현재 Swagger는 “엔드포인트, request schema, response schema” 확인용으로 보는 게 맞다.

현재 코드에는 각 endpoint에 긴 설명/예제/보안 주석을 풍부하게 넣지는 않았기 때문에, Flutter 개발자가 그대로 보기에는 이 문서가 더 안전하다.

추천:

- 개발 중 빠른 테스트: Swagger `/docs`
- Flutter 구현 기준 문서: 이 파일 `docs/auth-llm-api.md`
- 전체 녹음/STT 포함 API 계약: `docs/flutter-api-contract.md`
