# 사용자별 LLM Connection API 빠른 문서

Flutter 앱에서 사용자별 ChatGPT/Codex 연결을 붙이기 위한 API 요약 문서다.

중요 원칙:

- 이 API는 STT 백엔드 자체 기능이다.
- Hermes Agent의 Codex/ChatGPT 로그인 정보는 사용하지 않는다.
- Hermes `~/.hermes/auth.json`을 읽거나 수정하지 않는다.
- Codex CLI `~/.codex/auth.json`을 읽거나 수정하지 않는다.
- 사용자별 연결 정보는 STT DB의 `llm_connections`, `oauth_device_flows`에 저장된다.
- 토큰/API key/device_auth_id는 DB에 암호화 저장하고, API 응답에는 절대 노출하지 않는다.

Base URL:

```text
http://<mac-mini-host>:8000/api/v1
```

현재 서버 예:

```text
http://210.183.216.166:8000/api/v1
```

Swagger:

```text
http://210.183.216.166:8000/docs
```

인증 헤더:

```http
Authorization: Bearer <STT_SERVICE_ACCESS_TOKEN>
```

`STT_SERVICE_ACCESS_TOKEN`은 STT 백엔드 로그인 JWT다. ChatGPT/Codex/Hermes 토큰이 아니다.

---

## 1. 전체 Flutter 연동 흐름

```text
1. 회원가입 또는 로그인
   POST /auth/register
   또는
   POST /auth/login

2. 응답의 access_token을 Flutter secure storage에 저장

3. Codex/ChatGPT 연결 시작
   POST /llm-connections/codex/device/start

4. 앱 화면에 verificationUri + userCode 표시

5. 사용자가 브라우저에서 인증 페이지를 열고 코드 입력

6. 앱이 주기적으로 연결 상태 확인
   GET /llm-connections/codex/device/status/{deviceSessionId}

7. connected가 되면 connectionId 저장

8. 요약 생성 시 connectionId 사용
   POST /recordings/{recording_id}/summary
```

---

## 2. 인증 API

### 2.1 회원가입

```http
POST /api/v1/auth/register
Content-Type: application/json
```

Request:

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123",
  "password_confirm": "secret-pass-123",
  "display_name": "사용자1"
}
```

Success: `201 Created`

```json
{
  "user_id": "usr_0123456789abcdefabcd",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

주요 에러:

```text
409 EMAIL_ALREADY_REGISTERED
422 PASSWORD_MISMATCH
422 validation error
```

curl:

```bash
curl -X POST http://210.183.216.166:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{
    "email":"user@example.com",
    "password":"secret-pass-123",
    "password_confirm":"secret-pass-123",
    "display_name":"사용자1"
  }'
```

### 2.2 로그인

```http
POST /api/v1/auth/login
Content-Type: application/json
```

Request:

```json
{
  "email": "user@example.com",
  "password": "secret-pass-123"
}
```

Success: `200 OK`

```json
{
  "user_id": "usr_0123456789abcdefabcd",
  "email": "user@example.com",
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

주요 에러:

```text
403 INVALID_CREDENTIALS
```

curl:

```bash
curl -X POST http://210.183.216.166:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"user@example.com","password":"secret-pass-123"}'
```

Flutter 저장 권장:

```text
access_token: secure storage
user_id: local state/debug display
email: local state/debug display
```

---

## 3. Codex/ChatGPT Device Flow 연결

Flutter에서 기본으로 사용할 연결 방식이다.

### 3.1 연결 시작

```http
POST /api/v1/llm-connections/codex/device/start
Authorization: Bearer <access_token>
Content-Type: application/json
```

Request:

```json
{
  "model": "gpt-5-codex"
}
```

`model`은 선택값이며 기본값은 `gpt-5-codex`다.

Success: `201 Created`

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

Flutter 화면 표시 예:

```text
ChatGPT/Codex 계정 연결

1. 아래 주소를 브라우저에서 여세요.
https://auth.openai.com/codex/device

2. 아래 코드를 입력하세요.
ABCD-EFGH

인증 완료까지 잠시 기다려 주세요.
```

curl:

```bash
TOKEN='여기에_STT_access_token'

curl -X POST http://210.183.216.166:8000/api/v1/llm-connections/codex/device/start \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"model":"gpt-5-codex"}'
```

응답 필드:

| field | type | 설명 |
|---|---|---|
| `deviceSessionId` | string | 이 device flow를 추적하는 STT 서버 내부 세션 ID |
| `verificationUri` | string | 사용자가 열어야 하는 인증 페이지 |
| `userCode` | string | 사용자가 인증 페이지에 입력할 코드 |
| `expiresIn` | number | 만료까지 남은 초. 보통 900초 |
| `interval` | number | status polling 권장 간격. 보통 5초 |
| `status` | string | 최초 상태. `pending` |

보안상 응답에 포함되지 않는 값:

```text
access_token
refresh_token
device_auth_id
authorization_code
code_verifier
```

### 3.2 연결 상태 확인

```http
GET /api/v1/llm-connections/codex/device/status/{device_session_id}
Authorization: Bearer <access_token>
```

Flutter는 start 응답의 `interval` 값을 기준으로 polling한다.

대기 중: `200 OK`

```json
{
  "status": "pending"
}
```

연결 완료: `200 OK`

```json
{
  "status": "connected",
  "connectionId": "llmconn_0123456789abcdefabcd",
  "provider": "codex",
  "accountEmail": null,
  "model": "gpt-5-codex"
}
```

만료: `200 OK`

```json
{
  "status": "expired"
}
```

다른 사용자의 `deviceSessionId` 조회: `404`

```json
{
  "error": {
    "error_code": "OAUTH_DEVICE_FLOW_NOT_FOUND",
    "message": "OAuth device flow does not exist",
    "details": {
      "device_session_id": "devsess_..."
    },
    "request_id": "..."
  }
}
```

curl:

```bash
TOKEN='여기에_STT_access_token'
DEVSESS='devsess_0123456789abcdefabcd'

curl http://210.183.216.166:8000/api/v1/llm-connections/codex/device/status/$DEVSESS \
  -H "Authorization: Bearer $TOKEN"
```

Flutter polling pseudo code:

```dart
Future<LlmConnectionResult> pollCodexDeviceStatus({
  required String baseUrl,
  required String token,
  required String deviceSessionId,
  required int intervalSeconds,
}) async {
  while (true) {
    await Future.delayed(Duration(seconds: intervalSeconds));

    final resp = await http.get(
      Uri.parse('$baseUrl/llm-connections/codex/device/status/$deviceSessionId'),
      headers: {'Authorization': 'Bearer $token'},
    );

    if (resp.statusCode != 200) {
      throw Exception('device status failed: ${resp.statusCode} ${resp.body}');
    }

    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    final status = body['status'] as String;

    if (status == 'pending') continue;
    if (status == 'expired') throw Exception('Codex connection expired');
    if (status == 'connected') {
      return LlmConnectionResult(
        connectionId: body['connectionId'] as String,
        provider: body['provider'] as String,
        accountEmail: body['accountEmail'] as String?,
        model: body['model'] as String,
      );
    }

    throw Exception('unknown status: $status');
  }
}
```

---

## 4. OpenAI API Key fallback 연결

Codex/ChatGPT device flow가 정책 변경 등으로 동작하지 않을 때의 fallback이다.

이 방식은 사용자의 ChatGPT 구독 계정을 쓰는 것이 아니라 사용자가 제공한 OpenAI API key로 공식 OpenAI API를 호출하는 구조다.

```http
POST /api/v1/llm-connections/openai-api-key
Authorization: Bearer <access_token>
Content-Type: application/json
```

Request:

```json
{
  "account_email": "openai-billing-user@example.com",
  "model": "gpt-4.1-mini",
  "api_key": "sk-...",
  "scopes": ["summary"]
}
```

Success: `201 Created`

```json
{
  "connection_id": "llmconn_0123456789abcdefabcd",
  "provider": "openai_api_key",
  "account_email": "openai-billing-user@example.com",
  "model": "gpt-4.1-mini",
  "status": "connected",
  "scopes": ["summary"],
  "created_at": "2026-05-22T12:00:00",
  "updated_at": "2026-05-22T12:00:00"
}
```

보안:

- `api_key`는 응답에 반환하지 않는다.
- DB에는 암호화 저장한다.

---

## 5. LLM connection 목록 조회

```http
GET /api/v1/llm-connections
Authorization: Bearer <access_token>
```

Success: `200 OK`

```json
{
  "connections": [
    {
      "connection_id": "llmconn_0123456789abcdefabcd",
      "provider": "codex",
      "account_email": null,
      "model": "gpt-5-codex",
      "status": "connected",
      "scopes": ["codex", "chatgpt"],
      "created_at": "2026-05-22T12:00:00",
      "updated_at": "2026-05-22T12:00:00"
    }
  ]
}
```

특징:

- 현재 로그인 사용자 소유 connection만 반환한다.
- `status=connected`, `revoked_at is null` connection만 반환한다.
- 토큰/API key는 반환하지 않는다.

curl:

```bash
TOKEN='여기에_STT_access_token'

curl http://210.183.216.166:8000/api/v1/llm-connections \
  -H "Authorization: Bearer $TOKEN"
```

---

## 6. LLM connection 해제

```http
DELETE /api/v1/llm-connections/{connection_id}
Authorization: Bearer <access_token>
```

Success: `204 No Content`

응답 body 없음.

다른 사용자의 connection 또는 이미 해제된 connection: `404 LLM_CONNECTION_NOT_FOUND`

curl:

```bash
TOKEN='여기에_STT_access_token'
CONN='llmconn_0123456789abcdefabcd'

curl -X DELETE http://210.183.216.166:8000/api/v1/llm-connections/$CONN \
  -H "Authorization: Bearer $TOKEN"
```

---

## 7. 요약 생성 API

녹음 transcript가 준비된 뒤 사용자별 LLM connection으로 요약을 생성한다.

현재 MVP 구현은 실제 외부 LLM 호출 대신 local placeholder markdown을 저장한다. 사용자/recording/connection 소유권 검증과 summary 저장 흐름은 구현되어 있다. 실제 Codex/OpenAI provider adapter는 다음 단계에서 붙이면 된다.

```http
POST /api/v1/recordings/{recording_id}/summary
Authorization: Bearer <access_token>
Content-Type: application/json
```

Request:

```json
{
  "llmConnectionId": "llmconn_0123456789abcdefabcd",
  "summaryType": "meeting_minutes"
}
```

Success: `201 Created`

```json
{
  "recordingId": "meeting-20260518-001",
  "summaryId": "sum_0123456789abcdefabcd",
  "llmConnectionId": "llmconn_0123456789abcdefabcd",
  "provider": "codex",
  "model": "gpt-5-codex",
  "markdown": "# Meeting Summary\n..."
}
```

서버 내부 검증:

```text
recording.user_id == current_user.id
llm_connection.user_id == current_user.id
llm_connection.status == connected
llm_connection.revoked_at is null
transcript segment가 하나 이상 존재
```

주요 에러:

```text
404 RECORDING_NOT_FOUND
404 LLM_CONNECTION_NOT_FOUND
409 TRANSCRIPT_NOT_READY
```

curl:

```bash
TOKEN='여기에_STT_access_token'
RID='meeting-20260518-001'
CONN='llmconn_0123456789abcdefabcd'

curl -X POST http://210.183.216.166:8000/api/v1/recordings/$RID/summary \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"llmConnectionId\":\"$CONN\",\"summaryType\":\"meeting_minutes\"}"
```

---

## 8. 요약 목록 조회

```http
GET /api/v1/recordings/{recording_id}/summary
Authorization: Bearer <access_token>
```

Success: `200 OK`

```json
{
  "recordingId": "meeting-20260518-001",
  "summaries": [
    {
      "summaryId": "sum_0123456789abcdefabcd",
      "llmConnectionId": "llmconn_0123456789abcdefabcd",
      "provider": "codex",
      "model": "gpt-5-codex",
      "summaryType": "meeting_minutes",
      "markdown": "# Meeting Summary\n...",
      "createdAt": "2026-05-22T12:00:00"
    }
  ]
}
```

주요 에러:

```text
404 RECORDING_NOT_FOUND
```

---

## 9. Legacy 수동 Codex token 등록 API

이 endpoint는 남아 있지만 Flutter 기본 UX에서는 사용하지 않는다.

```http
POST /api/v1/llm-connections/codex
Authorization: Bearer <access_token>
Content-Type: application/json
```

Request:

```json
{
  "account_email": "chatgpt-user@example.com",
  "model": "gpt-5-codex",
  "access_token": "...",
  "refresh_token": "...",
  "scopes": ["summary"]
}
```

Success: `201 Created`

```json
{
  "connection_id": "llmconn_0123456789abcdefabcd",
  "provider": "codex",
  "account_email": "chatgpt-user@example.com",
  "model": "gpt-5-codex",
  "status": "connected",
  "scopes": ["summary"],
  "created_at": "2026-05-22T12:00:00",
  "updated_at": "2026-05-22T12:00:00"
}
```

주의:

- Flutter 앱에서는 이 endpoint를 쓰지 않는 것을 권장한다.
- 운영/테스트/관리자 용도로만 남긴다.

---

## 10. 공통 에러 envelope

```json
{
  "error": {
    "error_code": "ERROR_CODE",
    "message": "human-readable message",
    "details": {},
    "request_id": "..."
  }
}
```

인증 관련:

```text
401 AUTH_REQUIRED: Authorization Bearer 토큰 없음
403 AUTH_INVALID: JWT 만료/위조/잘못된 토큰
```

LLM connection 관련:

```text
404 OAUTH_DEVICE_FLOW_NOT_FOUND
404 LLM_CONNECTION_NOT_FOUND
502 CODEX_DEVICE_CODE_REQUEST_FAILED
502 CODEX_DEVICE_CODE_INCOMPLETE
502 CODEX_DEVICE_POLL_FAILED
502 CODEX_DEVICE_AUTHORIZATION_INCOMPLETE
502 CODEX_TOKEN_EXCHANGE_FAILED
502 CODEX_TOKEN_EXCHANGE_INCOMPLETE
```

요약 관련:

```text
404 RECORDING_NOT_FOUND
409 TRANSCRIPT_NOT_READY
```

---

## 11. Flutter 구현 체크리스트

- [ ] `access_token`은 secure storage에 저장한다.
- [ ] 모든 LLM/STT API 요청에 `Authorization: Bearer <access_token>`을 붙인다.
- [ ] Codex 연결 시작 후 `verificationUri`, `userCode`를 사용자에게 표시한다.
- [ ] status polling 간격은 start 응답의 `interval`을 따른다.
- [ ] `pending`이면 계속 polling한다.
- [ ] `expired`면 사용자에게 다시 연결 시작을 안내한다.
- [ ] `connected`면 `connectionId`를 저장한다.
- [ ] 요약 요청에는 저장한 `connectionId`를 `llmConnectionId`로 보낸다.
- [ ] 토큰/API key/device_auth_id를 Flutter에 저장하지 않는다.
- [ ] 다른 사용자의 recording/connection은 서버가 404로 숨긴다.

---

## 12. 현재 구현 상태

구현 완료:

```text
POST /auth/register
POST /auth/login
POST /llm-connections/codex/device/start
GET  /llm-connections/codex/device/status/{device_session_id}
POST /llm-connections/openai-api-key
GET  /llm-connections
DELETE /llm-connections/{connection_id}
POST /recordings/{recording_id}/summary
GET  /recordings/{recording_id}/summary
```

아직 다음 단계로 남은 부분:

```text
실제 Codex/OpenAI provider adapter로 summary markdown 생성
토큰 refresh 만료 처리 고도화
accountEmail 자동 조회 가능 여부 확인
```

현 단계에서 중요한 점:

```text
사용자별 연결 저장/소유권 검증/암호화 저장/Hermes 분리는 완료되어 있다.
요약 생성의 실제 LLM 호출만 다음 단계에서 provider adapter로 교체하면 된다.
```
