# Agent Instructions: stt-service

이 파일은 Codex, OpenAI 계열 CLI 에이전트, 기타 코딩 에이전트가 공통으로 읽을 프로젝트 지침이다. Hermes는 `HERMES.md`, Claude Code는 `CLAUDE.md`도 함께 사용한다.

## 반드시 먼저 읽을 파일

1. `HERMES.md`
2. `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`
3. 이 파일 `AGENTS.md`

## 프로젝트 한 줄 설명

Mac mini M4 16GB 기본 모델에서 돌아가는 로컬 회의 STT API. Flutter 녹음 앱이 업로드하는 1분 단위 청크를 `recording_id`로 묶고, STT 및 화자분리/후처리 결과를 API로 제공한다.

## 구현 원칙

- Plan-first: 계획 문서를 갱신하거나 확인한 뒤 구현한다.
- TDD: 새 동작은 실패하는 테스트를 먼저 작성하고 통과시키는 순서로 진행한다.
- Resource-aware: 기본 설정은 저메모리 Mac mini에서 안전해야 한다.
- Queue-first: 업로드 요청에서 STT를 직접 오래 수행하지 말고 큐에 넣고 202를 반환한다.
- Single-worker default: 기본 처리 동시성은 1이다.
- Diarization is optional/deferred: 화자분리는 초기 MVP에서 STT 안정화 후 별도 단계로 둔다.
- No secret edits: `.env`, secrets, deployment scripts, launchd 등록은 사용자 명시 승인 없이 건드리지 않는다.
- No heavy downloads by default: STT 모델 파일 다운로드는 사용자 승인 후 수행한다.

## 예상 기술 스택

- Python 3.11+
- FastAPI
- SQLite MVP metadata/job queue
- Local filesystem audio storage
- ffmpeg
- whisper.cpp 또는 Apple Silicon 친화 STT backend
- pytest, ruff

## API 계약 방향

- `POST /api/v1/recordings/{recording_id}/chunks`
- `POST /api/v1/recordings/{recording_id}/finalize`
- `GET /api/v1/recordings/{recording_id}`
- `GET /api/v1/recordings/{recording_id}/transcript`
- `GET /healthz`
- `GET /readyz`

## Codex 실행 예시

Codex는 git repository 안에서 실행되어야 한다.

```bash
codex exec "Read HERMES.md, AGENTS.md, and docs/plans/2026-05-18-local-meeting-stt-api-plan.md. Implement the next task using TDD, then run tests."
```

작업 결과는 변경 파일, 실행한 테스트, 남은 리스크를 요약한다.
