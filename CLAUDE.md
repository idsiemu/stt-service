# Claude Code Context: stt-service

Claude Code는 이 프로젝트에서 작업하기 전에 반드시 `HERMES.md`와 `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`를 먼저 읽는다.

## 핵심 목표

Mac mini M4 16GB 기본 모델에서 Flutter 녹음 앱이 전송하는 1분 단위 청크 오디오를 받아, `recording_id` 기준으로 같은 회의 녹음본을 조립하고 로컬 STT 및 가능한 범위의 화자분리 결과를 제공하는 FastAPI 기반 API 서버를 만든다.

## Claude Code 작업 규칙

- `/plan` 또는 자체 계획 후 바로 구현하지 말고, 기존 계획 문서와 충돌 여부를 먼저 확인한다.
- 구현 전 테스트를 먼저 작성한다.
- `recording_id`, `chunk_index`, `is_final` 기반 업로드 계약을 유지한다.
- 기본 동시성은 1 worker / 1 chunk를 유지한다.
- 16GB Mac mini에서 메모리 압박이 생길 수 있으므로 large/medium 모델이나 무거운 diarization을 기본값으로 두지 않는다.
- `.env`, secrets, launchd plist, 배포 스크립트는 사용자 명시 승인 없이 생성/수정하지 않는다.
- API 경로는 lowercase hyphen-case를 사용한다.
- 에러 응답은 `error.error_code`, `message`, `details`, `request_id`를 포함한다.

## 주요 문서

- `HERMES.md`: 프로젝트 원칙과 컨텍스트의 source of truth
- `AGENTS.md`: Codex/OpenAI 계열 에이전트와 공유하는 작업 지침
- `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`: 구현 순서, 파일 구조, 테스트/검증 계획

## 권장 Claude Code 실행 방식

단일 작업은 print mode를 선호한다.

```bash
claude -p "Read HERMES.md and docs/plans/2026-05-18-local-meeting-stt-api-plan.md, then implement Task N using TDD." --max-turns 10
```

큰 작업은 작업 단위로 나누고, 각 작업 후 테스트를 실행한다.
