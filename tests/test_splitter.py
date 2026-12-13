from docs_assistant.splitter import RecursiveCharacterTextSplitter


def test_short_text_is_one_chunk():
    assert RecursiveCharacterTextSplitter(1000, 200).split_text("  Hello world.\n") == ["Hello world."]


def test_chunks_respect_size_and_overlap():
    para = " ".join(f"word{i}" for i in range(400))  # ~3.2k chars, no newlines
    chunks = RecursiveCharacterTextSplitter(1000, 200).split_text(para)
    assert len(chunks) > 3
    assert all(len(c) <= 1000 for c in chunks)
    # consecutive chunks overlap
    for a, b in zip(chunks, chunks[1:]):
        assert b.split(" ")[0] in a


def test_prefers_paragraph_breaks():
    text = "A" * 600 + "\n\n" + "B" * 600
    assert RecursiveCharacterTextSplitter(1000, 200).split_text(text) == ["A" * 600, "B" * 600]


def test_matches_langchain_reference_output():
    # Expected output produced with LangChain JS (@langchain/textsplitters, what n8n runs):
    # new RecursiveCharacterTextSplitter({ chunkSize: 40, chunkOverlap: 10 }).splitText(text)
    text = ("iSEM.ai user guide.\n\nTo add a false positive, open the case screen and press Add.\n"
            "Fields: FDS code, entity id, remarks.")
    got = RecursiveCharacterTextSplitter(40, 10).split_text(text)
    assert got == EXPECTED_40_10


def test_schema_card_fits_one_chunk():
    card = "Table: dbo.X\nColumns: " + ", ".join(f"C{i} int" for i in range(300))
    assert len(card) < 5000
    assert RecursiveCharacterTextSplitter(5000, 500).split_text(card) == [card]


def test_matches_langchain_js_on_random_texts():
    import json
    from pathlib import Path

    cases = json.loads((Path(__file__).parent / "fixtures" / "splitter_js.json").read_text())
    for c in cases:
        assert RecursiveCharacterTextSplitter(c["cs"], c["ov"]).split_text(c["text"]) == c["expected"]


EXPECTED_40_10 = ['iSEM.ai user guide.', 'To add a false positive, open the case', 'the case screen and press Add.', 'Fields: FDS code, entity id, remarks.']
