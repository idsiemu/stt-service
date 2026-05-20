from app.domain.models import TranscriptSegment
from app.domain.transcript_merge import group_by_speaker, merge_segments, to_markdown, to_text


def _seg(start, end, text, speaker="A", chunk_index=0):
    return TranscriptSegment(
        chunk_index=chunk_index, start_sec=start, end_sec=end, text=text, speaker=speaker
    )


def test_merge_sorted_by_start_sec():
    segs = [_seg(5, 6, "c"), _seg(0, 1, "a"), _seg(2, 3, "b")]
    merged = merge_segments(segs)
    assert [s.text for s in merged] == ["a", "b", "c"]


def test_group_consecutive_same_speaker():
    segs = [
        _seg(0, 1, "안녕", "A"),
        _seg(1.5, 2, "하세요", "A"),
        _seg(3, 4, "네", "B"),
        _seg(5, 6, "감사합니다", "A"),
    ]
    groups = group_by_speaker(segs)
    assert len(groups) == 3
    assert groups[0]["speaker"] == "A"
    assert "안녕" in groups[0]["text"] and "하세요" in groups[0]["text"]
    assert groups[1]["speaker"] == "B"
    assert groups[2]["speaker"] == "A"


def test_markdown_render():
    segs = [_seg(0, 5, "hello world", "spk_01")]
    md = to_markdown(segs, "rec-1")
    assert "# Recording rec-1" in md
    assert "spk_01" in md
    assert "hello world" in md


def test_text_render():
    segs = [_seg(60, 65, "안녕", "A")]
    t = to_text(segs)
    assert "[00:01:00]" in t
    assert "A: 안녕" in t
