import importlib.util
import pathlib
import sys

spec = importlib.util.spec_from_file_location("size_check", pathlib.Path(__file__).parents[1] / "size_check.py")
assert spec and spec.loader
sc = importlib.util.module_from_spec(spec)
sys.modules["size_check"] = sc  # dataclasses need the module registered
spec.loader.exec_module(sc)


def test_function_over_limits_is_reported() -> None:
    rows = [sc.Fn(file="a.cpp", name="big", nloc=41, ccn=3), sc.Fn(file="a.cpp", name="ok", nloc=40, ccn=10)]
    assert sc.violations(rows, {"a.cpp": 100}, set()) == ["a.cpp:big  nloc 41 > 40"]


def test_complexity_and_file_size() -> None:
    rows = [sc.Fn(file="b.cpp", name="knot", nloc=10, ccn=11)]
    assert sc.violations(rows, {"b.cpp": 401}, set()) == ["b.cpp  401 lines > 400", "b.cpp:knot  ccn 11 > 10"]


def test_allow_list_silences() -> None:
    rows = [sc.Fn(file="a.cpp", name="big", nloc=90, ccn=30)]
    assert sc.violations(rows, {"a.cpp": 900}, {"a.cpp", "a.cpp:big"}) == []


def test_parse_allow_ignores_comments() -> None:
    assert sc.parse_allow("a.cpp:f  # long table\n\n# note\nb.cpp  # big\n") == {"a.cpp:f", "b.cpp"}


def test_web_files_have_their_line_budgets() -> None:  # review S-W1: the HTML pages in the size check
    w = sc.WEB_DIR
    lines = {f"{w}/bar.js": 400, f"{w}/room.js": 401, f"{w}/settings.html": 1050, f"{w}/ai.html": 921}
    assert sc.web_violations(lines) == [f"{w}/ai.html  921 lines > 920", f"{w}/room.js  401 lines > 400"]


def test_the_web_files_pass_today() -> None:
    files = sc.web_sources()
    assert f"{sc.WEB_DIR}/settings.html" in files and all(not p.startswith(f"{sc.WEB_DIR}/test") for p in files)
    assert sc.web_violations(files) == []


def test_more_than_four_parameters_is_reported() -> None:  # review 2026-12-24 (design-notes §313)
    rows = [sc.Fn(file="a.cpp", name="wide", nloc=5, ccn=1, params=5), sc.Fn(file="a.cpp", name="ok", nloc=5, ccn=1, params=4)]
    assert sc.violations(rows, {"a.cpp": 10}, set()) == ["a.cpp:wide  params 5 > 4"]


def test_a_params_entry_allows_only_the_parameters() -> None:
    rows = [sc.Fn(file="a.cpp", name="wide", nloc=41, ccn=1, params=5)]
    assert sc.violations(rows, {"a.cpp": 10}, {"a.cpp:wide@params"}) == ["a.cpp:wide  nloc 41 > 40"]


def test_python_sources_are_the_packages_and_tools_not_tests() -> None:
    files = [str(p.relative_to(sc.ROOT)) for p in sc.py_sources()]
    assert "ai-engine/src/conqueror_ai/app/talk.py" in files
    assert any(f.startswith("tools/talk/") for f in files) and any(f.startswith("logo/generator/") for f in files)
    assert not any("/tests/" in f or "generated" in f for f in files)


def test_the_whole_tree_passes_today() -> None:
    assert sc.main() == 0


def test_self_and_cls_are_not_counted_as_parameters() -> None:
    assert sc.real_params(3, "finish( self , a , b )") == 2
    assert sc.real_params(2, "make( cls , a )") == 1
    assert sc.real_params(2, "move( a , b )") == 2
    assert sc.real_params(2, "Foo::go(int self_ms, int b)") == 2  # C++: a name starting self is a parameter
