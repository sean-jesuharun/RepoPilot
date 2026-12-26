from repopilot.context.notes import Notebook, ranked_map, recent
from repopilot.context.repo_map import RepoMapper
from repopilot.models import Message, MessageRole


def test_notes():
    book = Notebook(2)
    item = book.add("EXPLORE", "read", "base", {"path": "file.py"}, "start" + "x" * 5000 + "error")
    assert "x" * 500 not in book.summary("base")
    assert "historical" in book.retrieve(item.key, "patch")
    assert "current" in book.retrieve(item.key, "base", 20)
    assert not book.retrieve(item.key, "base", -5)
    for i in range(2):
        book.add("PATCH", "edit", "new", {}, str(i))
    assert not book.retrieve(item.key, "base")


def test_ranking():
    src = {"big.py": "def irrelevant(): pass\n" * 120, "small.py": "def divide(a,b): return a/b"}
    assert ranked_map(RepoMapper(), src, "divide wrong").startswith("small.py")
    assert ranked_map(RepoMapper(), src, "divide wrong") == ranked_map(
        RepoMapper(), dict(reversed(src.items())), "divide wrong"
    )


def test_recent():
    history = [
        Message(role=r, content="")
        for r in [MessageRole.ASSISTANT, MessageRole.TOOL, MessageRole.TOOL] * 10
    ]
    assert recent(history) == history[-9:]


def test_retained_middle_and_eviction():
    book = Notebook(max_bytes=16000)
    item = book.add(
        "EXPLORE",
        "read",
        "base",
        {"hypothesis": "A", "question": "x" * 181},
        "a" * 7000 + "missing_fact" + "b" * 7000,
    )
    assert "missing_fact" in book.retrieve(item.key, "next", 6990)
    assert "hypothesis=A" in book.summary("next")
    assert book.notes[item.key].question == ""
    book.add("PATCH", "read", "patch", {}, "c" * 3000)
    assert not book.retrieve(item.key, "patch")
    assert item.key not in book.notes and book.evictions == book.misses == 1
    assert book.add("PATCH", "read", "patch", {}, "d" * 16001).unavailable
    assert "unavailable" in book.summary("patch")


def test_rank_related_test():
    src = {"a.py": "def irrelevant(): pass", "tests/test_foo.py": "def test_case(): divide(4,2)"}
    assert ranked_map(RepoMapper(), src, "divide wrong").startswith("tests/test_foo.py")
