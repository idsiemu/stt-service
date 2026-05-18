# stt-service Project Context

이 파일은 Hermes Agent가 자동으로 참고해야 하는 프로젝트 로컬 컨텍스트다. Claude Code는 `CLAUDE.md`, Codex/OpenAI 계열 에이전트는 `AGENTS.md`를 읽을 수 있으므로, 세 파일은 같은 원칙을 공유한다. 중복을 줄이기 위해 세부 구현 계획은 `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`를 기준 문서로 둔다.

## 프로젝트 목표

Mac mini M4 기본형 16GB 메모리 환경에서 Flutter 녹음 앱이 업로드하는 1분 단위 오디오 청크를 받아, 같은 회의/녹음본을 나타내는 `recording_id` 기준으로 순서를 맞추고, 로컬 STT와 가능한 범위의 화자분리를 수행해 회의 내용을 텍스트로 제공하는 API 서버를 만든다.

## 현재 요구사항 요약

- Flutter 앱에서 녹음 시작 후 1분 단위 청크 파일을 서버로 업로드한다.
- 각 청크 요청에는 같은 녹음본을 식별하는 유니크 값이 포함된다. 프로젝트에서는 이 값을 `recording_id`로 표준화한다.
- API 서버는 청크를 저장하고 순서대로 처리해야 한다.
- 회의자료/회의 녹음본의 내용을 화자별 텍스트로 추출해야 한다.
- 대상 디바이스는 Mac mini M4 16GB 기본 모델이다.
- 기존 프로세스가 이미 돌아가고 있어 메모리가 넉넉하지 않다.
- 제공된 Activity Monitor 스크린샷 기준:
  - 물리 메모리: 16.00GB
  - 사용된 메모리: 12.56GB
  - 캐시된 파일: 3.37GB
  - 스왑: 0바이트
  - 앱 메모리: 5.43GB
  - 와이어드: 1.82GB
  - 압축됨: 4.72GB
  - 결론: 즉시 여유/회수 가능 메모리는 대략 3.3~3.4GB 수준으로 보고 설계한다.

## 설계 원칙

1. 로컬 대형 모델을 상시 메모리에 올리지 않는다.
2. 기본 처리 동시성은 1 worker / 1 chunk로 제한한다.
3. STT와 화자분리는 분리된 단계로 둔다.
4. STT는 먼저 안정성과 메모리 사용량이 좋은 `whisper.cpp` 계열을 우선 검토한다.
5. 화자분리는 처음부터 무거운 pyannote 상시 실행으로 고정하지 않는다.
6. 1분 청크별 실시간성보다 전체 회의 안정성과 Mac mini의 응답성을 우선한다.
7. 청크 업로드 API는 빠르게 202를 반환하고, 실제 STT 처리는 백그라운드 큐에서 직렬 처리한다.
8. 같은 `recording_id`의 청크는 `chunk_index`와 업로드 시각을 기준으로 정렬하되, API 계약상 `chunk_index`를 필수로 둔다.
9. 중복 청크 업로드는 멱등성 또는 명확한 409 정책 중 하나를 구현 계획에서 결정한다. 초기 MVP는 동일 `recording_id + chunk_index` 중복을 409로 처리한다.
10. API 경로는 lowercase hyphen-case를 사용한다.
11. 에러 응답은 `error.error_code`, `message`, `details`, `request_id` 형태로 통일한다.
12. `.env`, 배포 스크립트, 비밀값은 사용자 명시 승인 없이 수정하지 않는다.

## 권장 아키텍처

- Language/runtime: Python 3.11+
- API: FastAPI
- Queue: 초기 MVP는 SQLite-backed 작업 테이블 + 단일 worker 프로세스. 이후 Redis/RQ 또는 Celery 확장 가능.
- Metadata DB: SQLite MVP. 여러 클라이언트/운영 확장 시 PostgreSQL로 이전.
- File storage: 로컬 디스크 `data/recordings/{recording_id}/chunks/`
- Audio normalization: ffmpeg
- STT engine 후보:
  - 1순위: whisper.cpp + Metal/CoreML, quantized base 또는 small
  - 2순위: mlx-whisper, Apple Silicon 최적화가 필요할 때 비교
  - 3순위: faster-whisper CPU fallback. 메모리와 속도 검증 후 채택
- Diarization 후보:
  - MVP light: STT chunk 결과를 시간순으로 결합하고 화자분리는 옵션/후처리로 둔다.
  - v1: 전체 녹음본 finalize 이후에만 diarization 실행. 메모리 여유가 낮으면 자동 skip/defer.
  - full: pyannote-audio 또는 별도 diarization 서비스는 메모리 검증 후 선택한다.

## 주요 API 초안

- `POST /api/v1/recordings/{recording_id}/chunks`
  - multipart form-data
  - fields: `chunk_index`, `started_at`, `duration_sec`, `is_final`
  - file: `audio`
  - response: 202 Accepted, chunk 저장/큐잉 상태

- `POST /api/v1/recordings/{recording_id}/finalize`
  - 업로드 종료 알림
  - 누락 chunk 검증 및 전체 후처리 예약

- `GET /api/v1/recordings/{recording_id}`
  - 녹음 상태, 청크 처리 상태, STT 결과, 화자별 segments 반환

- `GET /api/v1/recordings/{recording_id}/transcript`
  - 사람이 읽기 좋은 텍스트/Markdown 반환

- `GET /healthz`
  - API health

- `GET /readyz`
  - ffmpeg, STT binary/model, storage write 가능 여부 확인

## 에이전트 운영 규칙

- 구현 전에는 반드시 `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`를 읽고 계획을 따른다.
- 새 기능 구현은 테스트 먼저 작성한다.
- 로컬 STT 모델 설치, 대용량 모델 다운로드, `.env` 작성, launchd 서비스 등록, 배포 스크립트 작성/수정은 사용자 확인 후 수행한다.
- Mac mini 16GB 저메모리 조건을 깨는 병렬 처리나 대형 모델 기본값을 넣지 않는다.
- 구현 중 리소스 측정 결과가 나오면 이 파일과 계획 문서를 함께 업데이트한다.

## 문서 맵

- `HERMES.md`: Hermes용 프로젝트 컨텍스트
- `CLAUDE.md`: Claude Code용 진입 컨텍스트
- `AGENTS.md`: Codex/OpenAI 계열 에이전트용 진입 컨텍스트
- `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`: 전체 구현 계획
