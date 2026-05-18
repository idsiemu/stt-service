# stt-service

Mac mini M4 16GB 기본 모델에서 Flutter 녹음 앱의 1분 단위 오디오 청크를 받아 로컬 STT와 회의 transcript 생성을 수행하는 API 서버 프로젝트다.

현재 단계는 구현 전 전체 계획/에이전트 컨텍스트 구성 단계다.

## 먼저 읽을 문서

- `HERMES.md`: Hermes Agent용 프로젝트 컨텍스트
- `CLAUDE.md`: Claude Code용 프로젝트 컨텍스트
- `AGENTS.md`: Codex/OpenAI 계열 에이전트용 프로젝트 컨텍스트
- `docs/plans/2026-05-18-local-meeting-stt-api-plan.md`: 전체 구현 계획

## 핵심 방향

- FastAPI 기반 API 서버
- Flutter 앱이 `recording_id`와 `chunk_index`로 1분 단위 chunk 업로드
- 로컬 디스크 + SQLite 기반 MVP
- 단일 worker / 단일 chunk 처리 기본값
- whisper.cpp + Apple Silicon Metal/CoreML 계열 우선 검토
- 화자분리는 MVP에서 STT와 분리하고 finalize 이후 선택적으로 실행

## 현재 리소스 기준

사용자 제공 Activity Monitor 스크린샷 기준 Mac mini M4 16GB에서 여유/회수 가능 메모리는 약 3.3~3.4GB로 판단했다. 따라서 large/medium 모델과 병렬 처리 기본값은 피하고, quantized base/small 모델과 단일 worker를 기본 설계로 둔다.

## 구현 시작 방법

구현 전 계획 문서를 읽고 Task 2부터 TDD 방식으로 진행한다.

```bash
# 예시
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest -q
```

아직 `pyproject.toml`과 앱 skeleton은 만들지 않았다. 다음 단계에서 계획에 따라 생성한다.
