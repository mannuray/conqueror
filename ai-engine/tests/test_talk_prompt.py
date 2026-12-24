"""The Logo prompt for the program writer (AI engine LLD §34.2, Plan T1 Task 2): one fixed system text per
`lib`, byte-identical between builds (the prompt cache), the tank's words as the checker knows them."""

from __future__ import annotations

from pathlib import Path

from conqueror_ai.app.talk_prompt import EXAMPLES, SPEC_DIR, LogoPrompt, load_examples


def prompt(things: list[str] | None = None) -> LogoPrompt:
    return LogoPrompt(SPEC_DIR, EXAMPLES, lambda: things or ["ball", "car"])


def test_the_system_text_is_byte_identical() -> None:
    a, b = prompt(), prompt()
    assert a.system(False) == b.system(False) == a.system(False)
    assert a.system(True) == b.system(True)
    assert a.system(True) != a.system(False)


def test_library_words_only_with_lib() -> None:
    p = prompt()
    assert "\nFIND? :thing" not in p.system(False)  # needs_library: 7070 with the switch off
    assert "\nFIND? :thing" in p.system(True)
    text = p.system(True)
    assert "\nFAIL " not in text and "\nFAIL\n" not in text  # library_only: never a child's


def test_every_word_a_child_may_use_is_listed() -> None:
    text = prompt().system(False)
    for word in ("FORWARD", "RIGHT", "REPEAT", "FIND", "SAY", "IFELSE", "ESCAPE", "WAIT"):
        assert f"\n{word}" in text, word


def test_taught_words_are_listed_sorted() -> None:
    text = prompt(["teddy", "cup", "ball"]).system(False)
    assert "ball, cup, teddy" in text


def test_every_example_parses() -> None:
    examples = load_examples(EXAMPLES)
    assert 15 <= len(examples) <= 25
    for e in examples:
        assert e.ask and e.say and len(e.say) <= 200
        assert (e.program is not None) ^ e.cannot, e.ask
    assert sum(e.cannot for e in examples) >= 3


def test_the_examples_are_in_the_prompt() -> None:
    p = prompt()
    for e in load_examples(EXAMPLES):
        assert e.ask in p.system(True)
        assert (e.ask in p.system(False)) == (not e.library)  # a library example only with the switch on


def test_spec_dir_is_the_repos() -> None:
    assert (SPEC_DIR / "words.yaml").exists() and (SPEC_DIR / "grammar.md").exists()
    assert Path(EXAMPLES).exists()
