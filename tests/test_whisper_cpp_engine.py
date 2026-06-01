from pathlib import Path

from app.stt.whisper_cpp import WhisperCppEngine


def test_whisper_cpp_command_keeps_timestamps_for_speaker_alignment():
    engine = WhisperCppEngine(binary="/bin/whisper-cli", model_dir=Path("/models"))

    cmd = engine._build_command(
        Path("/tmp/chunk.wav"),
        model="large-v3-q5_0",
        language="ko",
    )

    assert "--output-json" in cmd
    assert "-nt" not in cmd
    assert "--no-timestamps" not in cmd
    assert "-np" in cmd


def test_parse_whisper_json_preserves_subsegment_timing():
    data = {
        "transcription": [
            {
                "offsets": {"from": 0, "to": 3000},
                "text": "- 진짜 모르시는구나? - 있지",
            },
            {
                "offsets": {"from": 3000, "to": 5000},
                "text": "그럼 없겠어?",
            },
        ]
    }

    segments = WhisperCppEngine.parse_json(data)

    assert [(s.start_sec, s.end_sec, s.text) for s in segments] == [
        (0.0, 3.0, "- 진짜 모르시는구나? - 있지"),
        (3.0, 5.0, "그럼 없겠어?"),
    ]
