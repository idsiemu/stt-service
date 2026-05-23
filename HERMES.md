# stt-service Project Context

이 파일은 Hermes Agent가 자동으로 참고해야 하는 프로젝트 로컬 컨텍스트다. Claude Code는 `CLAUDE.md`, Codex/OpenAI 계열 에이전트는 `AGENTS.md`를 읽을 수 있으므로, 세 파일은 같은 원칙을 공유한다. 중복을 줄이기 위해 세부 구현 계획은 `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`를 기준 문서로 둔다.

## 프로젝트 목표

Mac mini M4 기본형 16GB 메모리 환경에서 Flutter 녹음 앱이 업로드하는 10초 단위 + 2초 overlap 오디오 청크를 받아, 같은 회의/녹음본을 나타내는 `recording_id` 기준으로 순서를 맞추고, 로컬 STT와 청크 간 일관된 화자분리를 수행해 회의 내용을 화자별 텍스트로 제공하는 API 서버를 만든다.

## 현재 요구사항 요약

- Flutter 앱은 녹음 시작 전에 서버의 `POST /api/v1/recordings`를 호출해 `recording_id`를 발급받고, 이후 10초 길이 + 2초 overlap 청크 파일을 해당 `recording_id`로 업로드한다.
- 각 청크 요청에는 같은 녹음본을 식별하는 유니크 값이 포함된다. 프로젝트에서는 이 값을 `recording_id`로 표준화한다.
- API 서버는 청크를 저장하고 순서대로 처리해야 한다.
- 회의자료/회의 녹음본의 내용을 화자별 텍스트로 추출하며, 같은 `recording_id` 내에서 화자 라벨이 청크 경계를 넘어 일관되게 유지되어야 한다.
- 회의 참석자 사전 등록(enrollment)은 없으며, embedding 기반 self-learning registry로 화자 일관성을 유지한다.
- 청크별 결과의 텍스트 이어붙이기는 Flutter 측에서 static하게 처리하고, 서버는 청크 단위 결과(텍스트 + 화자 라벨)를 반환한다.
- 대상 디바이스는 Mac mini M4 16GB 기본 모델이며, **무거운 프로세스 정리 후** 사용한다는 전제다. clean 상태에서 가용 메모리 약 11~12GB를 가정한다.
- 메모리 여유가 부족한 환경에서는 모델/diarization 정책이 자동으로 다운그레이드되어야 한다.

## 설계 원칙

1. STT 모델은 처리 중에만 메모리에 상주시키고, 단일 worker가 직렬로 모델 인스턴스를 재사용한다.
2. 기본 처리 동시성은 1 worker / 1 chunk로 제한한다.
3. STT와 화자분리는 분리된 단계로 둔다.
4. STT는 `whisper.cpp` + Metal 백엔드를 1순위로 한다. 기본 모델은 clean 환경에서 `large-v3-q5_0`, 메모리 부족 시 `small-q5_0` / `base-q5_0`로 자동 다운그레이드.
5. 화자분리는 청크별로 ECAPA-TDNN 계열 embedding을 추출해 `recording_id` 단위 voice registry와 cosine similarity 매칭으로 일관성을 유지한다. finalize 시점에 pyannote 3.1 full diarization으로 보정한다.
6. 회의 참석자 사전 등록(enrollment)은 MVP 범위에서 제공하지 않는다.
7. 청크 도착 즉시 자막처럼 보이는 sub-second latency는 목표가 아니다. 청크당 ~3~5초 처리, 체감 지연 ~13~15초가 허용 범위다.
8. 청크 업로드 API는 빠르게 202를 반환하고, 실제 STT/embedding 처리는 백그라운드 큐에서 직렬 처리한다.
9. 같은 `recording_id`의 청크는 `chunk_index`와 업로드 시각을 기준으로 정렬하되, API 계약상 `chunk_index`를 필수로 둔다.
10. 청크는 10초 길이 + 2초 overlap. 청크 N의 시작 2초는 청크 N-1의 마지막 2초와 동일 시간대를 다시 다룬다. 서버는 N의 결과로 overlap 구간을 덮어쓰는 방식으로 dedup한다.
11. 중복 청크 업로드(`recording_id + chunk_index` 동일)는 409로 처리한다.
12. API 경로는 lowercase hyphen-case를 사용한다.
13. 에러 응답은 `error.error_code`, `message`, `details`, `request_id` 형태로 통일한다.
14. `.env`, 배포 스크립트, 비밀값은 사용자 명시 승인 없이 수정하지 않는다.

## 권장 아키텍처

- Language/runtime: Python 3.11+
- API: FastAPI (async)
- Queue: MySQL `jobs` 테이블 + 단일 worker 프로세스. MySQL 8.0의 `SELECT ... FOR UPDATE SKIP LOCKED`로 행 잠금.
- Metadata DB: **MySQL 8.0**, 데이터베이스명 `recording`, 계정 `recording` / 비밀번호 `recordinguser` (로컬 전용, `.env`에서 주입). 마이그레이션은 alembic.
- File storage: 로컬 디스크 `data/recordings/{recording_id}/chunks/`
- Audio normalization: ffmpeg (16kHz mono pcm_s16le 변환)
- STT engine:
  - 기본: whisper.cpp + Metal, `large-v3-q5_0` (clean 메모리 8GB+ 가정)
  - Fallback: `small-q5_0` (메모리 5~8GB), `base-q5_0` (5GB 미만)
  - 후보 2순위: mlx-whisper (벤치마크 후 검토)
  - CPU-only fallback: faster-whisper (마지막 수단)
- Diarization:
  - 청크별: ECAPA-TDNN embedding 추출 → MySQL `voice_profiles` 테이블의 `recording_id` 범위 registry와 cosine similarity 매칭. 임계값 미만이면 새 speaker_id 자동 등록.
  - Finalize: pyannote 3.1 (`pyannote/speaker-diarization-3.1`)을 전체 concat 오디오에 1회 실행. 결과를 기존 라벨에 reconcile하여 청크 경계 오류 보정.
  - 메모리 부족 시 finalize pyannote 단계는 skip하고 청크별 embedding registry 결과만 유지.

## 주요 API 초안

- `POST /api/v1/recordings/{recording_id}/chunks`
  - multipart form-data
  - fields: `chunk_index`, `started_at`, `duration_sec` (default 10), `overlap_sec` (default 2), `is_final`
  - file: `audio`
  - response: 202 Accepted, chunk 저장/큐잉 상태

- `GET /api/v1/recordings/{recording_id}/chunks/{chunk_index}`
  - 청크별 처리 결과 (segments + speaker 라벨) 반환. SSE 재연결 누락 보정 / 폴링 fallback용.

- `GET /api/v1/recordings/{recording_id}/events`  (SSE)
  - text/event-stream으로 `chunk_completed`, `chunk_failed`, `chunk_overlap_updated`, `finalize_started`, `finalize_completed`, `heartbeat` 이벤트를 push.
  - `Last-Event-ID` 헤더로 재연결 시 누락 보정. Flutter는 SSE를 primary로 사용.

- `POST /api/v1/recordings/{recording_id}/finalize`
  - 업로드 종료 알림
  - 누락 chunk 검증 및 전체 후처리(pyannote 재분석) 예약

- `GET /api/v1/recordings/{recording_id}`
  - 녹음 상태, 청크 처리 상태, segments 요약 반환

- `GET /api/v1/recordings/{recording_id}/transcript`
  - 사람이 읽기 좋은 텍스트/Markdown 반환 (Flutter가 static 조립할 수 있도록 json도 지원)

- `GET /healthz`
  - API health

- `GET /readyz`
  - ffmpeg, whisper.cpp binary/model, embedding model, MySQL 연결, storage write 가능 여부 확인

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
