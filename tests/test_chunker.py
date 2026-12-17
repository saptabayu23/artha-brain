from artha_brain.ingestion.chunker import chunk_sections
from artha_brain.ingestion.parsers import Section
from tests.conftest import word_count


def test_short_sections_stay_whole_and_keep_citation():
    sections = [Section("alpha beta gamma.", heading="H1"), Section("delta.", page=3)]
    chunks = chunk_sections(sections, word_count, target_tokens=50, overlap_tokens=5)
    assert [(c.text, c.heading, c.page) for c in chunks] == [("alpha beta gamma.", "H1", None), ("delta.", None, 3)]


def test_long_text_is_split_within_limit_with_overlap():
    paragraphs = [" ".join(f"w{p}_{i}" for i in range(30)) + "." for p in range(10)]
    sections = [Section("\n\n".join(paragraphs), heading="Long")]
    chunks = chunk_sections(sections, word_count, target_tokens=100, overlap_tokens=40)
    assert len(chunks) > 2
    assert all(c.token_count <= 100 for c in chunks)
    # every paragraph survives somewhere
    joined = "\n".join(c.text for c in chunks)
    assert all(p in joined for p in paragraphs)
    # overlap: the second chunk starts with the tail of the first
    assert chunks[1].text.split("\n\n")[0] in chunks[0].text


def test_oversize_single_sentence_is_split_by_words():
    sections = [Section(" ".join(f"x{i}" for i in range(500)))]
    chunks = chunk_sections(sections, word_count, target_tokens=100, overlap_tokens=10)
    assert all(c.token_count <= 100 for c in chunks)
    assert sum(len(c.text.split()) for c in chunks) >= 500
