"""logogen's checks of the built-in library (Tank Logo LLD §31.7, Plan S2 Task 4): what the text shows - logogen
cannot compile it; the firmware's native image test does."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from logogen import emit, model

ROOT = Path(__file__).resolve().parents[2]

GOOD = """; the four public words
TO FIND :thing
  $END :thing
END

TO FIND? :thing
  OUTPUT "false
END

TO WANDER :seconds
  $END "
END

TO EXPLORE
  $END "
END

TO $END :thing
  FAIL 7050 :thing
END
"""


def spec() -> model.Spec:
    return model.load(ROOT)


def check(src: str) -> None:
    model.check_library(src, spec())


def test_the_good_library_passes() -> None:
    check(GOOD)


def test_the_repo_library_passes() -> None:
    s = spec()
    assert s.library_src.startswith(";") or "TO FIND" in s.library_src
    model.check_library(s.library_src, s)


@pytest.mark.parametrize(
    ("src", "line", "says"),
    [
        (GOOD + "\nTO FIND :thing\n  $END :thing\nEND\n", 22, "FIND is defined twice"),
        (GOOD.replace("TO WANDER :seconds", "TO WANDER"), 10, "WANDER takes 1 input"),
        (GOOD.replace('  OUTPUT "false\n', "  $END :thing\n"), 6, "FIND? gives a value"),
        (GOOD + "\nTO $END :x\n  FAIL 7050 :x\nEND\n", 22, "$END is defined twice"),
        (GOOD + '\nFIND "ball\n', 22, "outside TO ... END"),
        (GOOD.replace('TO EXPLORE\n  $END "\nEND\n', ""), 0, "EXPLORE is not defined"),
        (GOOD + "\nTO SQUARE\n  FD 50\nEND\n", 22, "SQUARE"),
        (GOOD + "\nTO $A\n  FD 50\n", 22, "no END"),
    ],
)
def test_a_bad_library_is_refused_with_its_line(src: str, line: int, says: str) -> None:
    with pytest.raises(ValueError, match=re.escape(says)) as e:
        check(src)
    if line:
        assert f"line {line}" in str(e.value)


def test_words_carry_the_library_flags() -> None:
    s = spec()
    assert s.word("FIND").library and s.word("WANDER").library and s.word("EXPLORE").library
    f = s.word("FIND?")
    assert f.library and f.needs_library and f.kind == "reporter" and f.needs == ["ai", "encoders"]
    assert s.word("FAIL").library_only and not s.word("FAIL").library
    o = s.word("OUTSIDE?")
    assert o.wire is not None and (o.wire.msg, o.wire.name, o.wire.run) == ("ask", "outside?", True)
    assert s.fail_codes == [7024, 7050, 7054]
    assert set(s.library_limits) == {"code", "consts", "items", "text", "procs"}
    assert 7069 in s.errors and 7070 in s.errors


def test_words_h_and_library_h() -> None:
    s = spec()
    h = emit.render_words_h(s)
    assert "inline constexpr uint16_t kFailCodes[] = {7024, 7050, 7054};" in h
    assert (
        "kLibProcs" in h
        and "kLibCode" in h
        and "bool library; bool library_only; bool needs_library;" in h
    )
    lib = emit.render_library_h(s)
    assert "kLibrarySource[]" in lib and "kLibrarySourceLen" in lib


def test_a_run_case_can_ask_for_the_library() -> None:
    assert any(r.library for r in spec().run_cases) or "bool library;" in emit.render_running_h(
        spec()
    )
