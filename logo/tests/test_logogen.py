import json
from pathlib import Path

import pytest

from logogen import emit, emit_wire, model, skill_ends

ROOT = Path(__file__).resolve().parents[2]


def spec() -> model.Spec:
    return model.load(ROOT)


def test_words_load_and_forward_has_its_range() -> None:
    s = spec()
    fd = s.word("FORWARD")
    assert fd.level == 1 and fd.kind == "command" and fd.needs == ["encoders"]
    assert fd.inputs[0].min_milli == 1000 and fd.inputs[0].max_milli == 500000
    assert s.alias_target("FD") == "FORWARD"


def test_presets_are_strings_and_off_survives_yaml() -> None:
    assert "OFF" in spec().presets["colour"]


def test_normalize_reads() -> None:
    assert (
        emit.normalize_reads("(REPEAT 4 [ (FD 50)\n (RT 90) ])") == "(REPEAT 4 [(FD 50) (RT 90)])"
    )
    assert emit.normalize_reads("(TO SIDE ( ) [ (OUTPUT 50) ])") == "(TO SIDE () [(OUTPUT 50)])"


def test_c_string_escapes_quotes_newlines_and_utf8() -> None:
    assert emit.c_string('a"b\\c\nd') == '"a\\"b\\\\c\\nd"'
    assert emit.c_string("—") == '"\\342\\200\\224"'


def test_cases_include_v11_and_carry_expectations() -> (
    None
):  # Plan N10: the runner builds v1.1 (lists)
    cases = spec().cases
    names = [c.name for c in cases]
    assert "a template with two values" in names  # version v1.1
    fd600 = next(c for c in cases if c.name == "a range known before running")
    assert (fd600.code, fd600.line, fd600.col) == (7025, 1, 4)
    sq = next(c for c in cases if c.name.startswith("the spec's first program"))
    assert sq.your_words == "SQUARE:1:0;"


def test_words_h_mentions_every_word_and_error() -> None:
    s = spec()
    text = emit.render_words_h(s)
    for w in s.words:
        assert f'"{w.name}"' in text
    assert "7029" in text and "kCases" not in text


def test_ifelse_inputs_are_yes_and_no_not_booleans() -> None:
    ins = spec().word("IFELSE").inputs
    assert [i.name for i in ins] == ["test", "yes", "no"]
    assert ins[1].what == "steps in [ ]"


def test_colour_rgb_and_look_deg_follow_the_presets() -> None:
    s = spec()
    text = emit.render_words_h(s)
    assert "inline constexpr Rgb kColourRgb[] = {{255, 0, 0}," in text
    assert "{0, 0, true}" in text  # LOOK HOME
    assert "kRunTimeS = 300" in text and "kNesting = 100" in text


def test_a_colour_without_rgb_is_refused() -> None:
    s = spec()
    del s.colour_rgb["RED"]
    with pytest.raises(ValueError, match="colour_rgb: RED"):
        model._check_preset_data(s)  # pyright: ignore[reportPrivateUsage]


def test_run_cases_carry_their_world_and_ending() -> None:
    runs = spec().run_cases
    square = next(r for r in runs if r.name == "a square")
    assert square.does.startswith("FORWARD 50 | RIGHT 90") and square.end_code == 0
    blocked = next(r for r in runs if r.name == "an obstacle ends a program without BLOCKED?")
    assert (blocked.cut_short, blocked.end_code, blocked.end_line) == (1, 7024, 1)
    text = emit.render_running_h(spec())
    assert "#define LOGO_RUN_CASES(X) X(0)" in text


def test_world_motion_numbers_are_checked() -> None:
    with pytest.raises(ValueError, match="motion 0"):
        model._bits([0])  # pyright: ignore[reportPrivateUsage]


def test_world_answers_and_skill_ends_are_carried_and_checked() -> None:
    wait = next(r for r in spec().run_cases if r.name.startswith("WAIT UNTIL SEE?"))
    assert (wait.answers, wait.skill_ends) == ("0 0 1", "done")
    assert model._answers([True, None, 120]) == "1 N 120"  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValueError, match="answer"):
        model._answers(["yes"])  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValueError, match="skill end"):
        model._skill_ends(["gone"], [], {"done"})  # pyright: ignore[reportPrivateUsage]


def test_world_list_answers_end_words_and_values() -> None:  # Plan N11 (Tank Logo LLD §29.3-§29.4)
    assert model._answers([[[120, 40], [-30, 200]], []]) == "[[120,40],[-30,200]] []"  # pyright: ignore[reportPrivateUsage]
    raw = [{"ended": "seen"}, {"value": False}, "no_place"]
    ends = model._skill_ends(raw, ["seen"], {"no_place"})  # pyright: ignore[reportPrivateUsage]
    assert ends == "ended:seen value:0 no_place"
    with pytest.raises(ValueError, match="skill end"):
        model._skill_ends([{"ended": "gone"}], ["seen"], set())  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(TypeError, match="list answer"):
        model._answers([[1.5]])  # pyright: ignore[reportPrivateUsage]


def test_every_word_has_a_colour_group() -> None:
    s = spec()
    assert all(w.group in model.GROUPS for w in s.words)
    groups = {
        n: s.word(n).group for n in ("FORWARD", "RIGHT", "WAIT", "LED", "DISTANCE", "AND", "FIRST")
    }
    assert groups == {
        "FORWARD": "move",
        "RIGHT": "turn",
        "WAIT": "flow",
        "LED": "show",
        "DISTANCE": "sense",
        "AND": "maths",
        "FIRST": "maths",
    }


def test_words_json_carries_the_group() -> None:
    data = json.loads(emit.render_words_json(spec()))
    fd = next(w for w in data["words"] if w["name"] == "FORWARD")
    assert fd["group"] == "move"


def test_a_word_without_a_group_is_refused() -> None:
    with pytest.raises(ValueError, match="FD2: unknown group"):
        model._load_words([{"name": "FD2", "kind": "command", "level": 1}])  # pyright: ignore[reportPrivateUsage]


def test_a_command_with_more_inputs_than_an_effect_holds_is_refused() -> None:
    """Review 2026-12-24: the VM's effect holds kMaxEffectArgs inputs; a bigger command would overrun it."""
    four = [{"name": f"a{i}", "type": "number"} for i in range(4)]
    word = {"name": "FD4", "kind": "command", "level": 1, "group": "move", "inputs": four}
    with pytest.raises(ValueError, match="FD4: more than 3 inputs"):
        model._load_words([word])  # pyright: ignore[reportPrivateUsage]


def test_words_h_carries_the_effect_input_limit() -> None:
    assert "inline constexpr uint8_t kMaxEffectArgs = 3;" in emit.render_words_h(spec())


AI_WORDS: dict[str, tuple[str, list[str], list[str]]] = {
    "FIND": ("command", ["thing"], ["ai", "encoders"]),
    "WANDER": ("command", ["number"], ["ai", "encoders"]),
    "EXPLORE": ("command", [], ["ai", "encoders"]),
    "SETXY": ("command", ["number", "number"], ["ai", "encoders"]),
    "AREA": ("command", ["number"], ["ai"]),
    "SEE?": ("reporter", ["thing"], ["ai"]),
    "HOWFAR": ("reporter", ["thing"], ["ai"]),
}


def test_ai_words_are_level_2() -> None:
    s = spec()
    for name, (kind, types, needs) in AI_WORDS.items():
        w = s.word(name)
        assert (w.level, w.kind) == (2, kind), name
        assert [i.type for i in w.inputs] == types, name
        assert sorted(w.needs) == needs, name
        assert w.help, name
        assert name in w.example.split(), name  # the example uses the word itself
    ranges = {
        n: [(i.min_milli, i.max_milli) for i in s.word(n).inputs]
        for n in ("WANDER", "SETXY", "AREA")
    }
    assert ranges == {
        "WANDER": [(1000, 600000)],
        "SETXY": [(-1000000, 1000000)] * 2,
        "AREA": [(0, 10000)],
    }
    assert all(s.word(n).group == "move" for n in ("FIND", "WANDER", "EXPLORE", "SETXY", "AREA"))
    assert all(s.word(n).group == "sense" for n in ("SEE?", "HOWFAR"))
    assert s.word("HOWMANY").level == 3
    assert s.word("DISTANCE").level == 2


def test_new_errors_verbatim() -> None:
    e = spec().errors
    assert e[7020] == "{word} needs the AI helper (it runs on the laptop)."
    assert e[7050] == "I couldn't find the {thing}."
    assert e[7051] == "I lost sight of the {thing}."
    assert e[7052] == "The AI helper stopped answering."
    assert e[7053] == "I don't know what a {thing} is."
    assert e[7054] == "I saw the {thing}, but it's outside the play area."
    assert e[7055] == "I can't find a way there."


def test_thing_input_type_is_emitted() -> None:
    text = emit.render_words_h(spec())
    assert "kThing" in text.split("enum class WordKind")[0]
    assert "InType::kThing" in text


def test_tank_things_key() -> None:
    s = spec()
    case = next(c for c in s.cases if c.things)
    assert case.ai is True
    assert case.things == "toy=car|racing car;ball=ball;"
    text = emit.render_cases_h(s)
    assert '"toy=car|racing car;ball=ball;"' in text
    assert "const char* things" in text and "bool ai" in text
    plain = next(c for c in s.cases if c.name == "missing input")
    assert plain.ai is False and plain.things == ""


def test_error_7056_verbatim() -> None:
    assert spec().errors[7056] == "I'm learning a new word - try again in a minute."


def test_tank_learning_key() -> None:
    s = spec()
    case = next(c for c in s.cases if c.learning)
    assert case.ai is True
    text = emit.render_cases_h(s)
    assert "bool learning" in text
    plain = next(c for c in s.cases if c.name == "missing input")
    assert plain.learning is False


def test_skill_end_learning_allowed() -> None:
    run = next(r for r in spec().run_cases if "learning" in r.skill_ends)
    assert run.name == "FIND while the helper learns a word"


@pytest.mark.parametrize(
    "things",
    [
        {"to=y": ["car"]},
        {"toy": ["a|b"]},
        {"toy": ["a;b"]},
        {"to;y": ["car"]},
        {"toy": "car"},
        {"toy": [1]},
        {"toy": None},
        ["toy"],
    ],
)
def test_bad_things_are_refused(things: object) -> None:
    with pytest.raises((TypeError, ValueError), match="things"):
        model._things(things)  # pyright: ignore[reportPrivateUsage]


def test_good_things_still_encode() -> None:
    encoded = model._things({"toy": ["car", "racing car"], "ball": []})  # pyright: ignore[reportPrivateUsage]
    assert encoded == "toy=car|racing car;ball=;"


def test_moving_words_are_flagged_for_launch() -> None:
    """Tank Logo LLD §26.3: the move and turn groups and LOOK move the tank (7057 inside LAUNCH)."""
    text = emit.render_words_h(spec())
    row = {
        line.split(",")[0].strip(' {"'): line
        for line in text.splitlines()
        if line.startswith('    {"')
    }

    def moves(
        name: str,
    ) -> str:  # the field before library / library_only / needs_library (Plan S2)
        return row[name].rstrip("},\n ").rsplit(", ", 3)[0]

    for name in ("FORWARD", "RIGHT", "LOOK", "WANDER", "AREA", "GO"):
        assert moves(name).endswith("true"), name
    for name in ("BEEP", "SAY", "HOWFAR", "WAIT", "LAUNCH"):
        assert moves(name).endswith("false"), name


# ---- Plan G3: the game words (Tank Logo LLD §27)
def test_the_game_words_are_level_2_with_a_person_input() -> None:
    s = spec()
    face, escape, follow = s.word("FACE"), s.word("ESCAPE"), s.word("FOLLOW")
    assert [w.level for w in (face, escape, follow)] == [2, 2, 2]
    assert [i.type for i in face.inputs] == ["person"]
    assert [i.type for i in escape.inputs] == ["person", "number"]
    assert [i.type for i in follow.inputs] == ["person", "number"]
    assert (escape.inputs[1].min_milli, escape.inputs[1].max_milli) == (20000, 100000)
    assert (follow.inputs[1].min_milli, follow.inputs[1].max_milli) == (1000, 60000)
    assert all(sorted(w.needs) == ["ai", "encoders"] for w in (face, escape, follow))
    assert all(w.group == "move" and w.help and w.example for w in (face, escape, follow))


def test_the_person_words_and_7062() -> None:
    s = spec()
    assert s.person_words == [
        "baby",
        "person",
        "kid",
    ]  # the engine's PERSON_WORDS (AI engine LLD §28.9)
    assert s.errors[7062] == "FACE, ESCAPE and FOLLOW are for a person in a game."
    text = emit.render_words_h(s)
    assert "InType::kPerson" in text
    assert 'kPersonWords[] = {"baby", "person", "kid"}' in text and "kPersonWordCount = 3" in text


def test_a_skill_may_end_caught() -> None:
    assert "caught" in {r.end for r in spec().skill_ends}


def test_words_h_carries_the_list_pool_size() -> (
    None
):  # Plan N10: one place for list_cells (words.yaml)
    assert "kListCells = 50000" in emit.render_words_h(spec())


# Review S-B4 (Tank Logo LLD §29.10): one generated descriptor per engine word
def test_engine_words_keep_their_order_and_the_game_words_last() -> None:
    s = spec()
    skills = [w.name for _, w in emit.engine_words(s, "skill")]
    assert skills[:4] == ["FIND", "WANDER", "EXPLORE", "SETXY"]
    assert skills[-3:] == ["FACE", "ESCAPE", "FOLLOW"]
    asks = [w.name for _, w in emit.engine_words(s, "ask")]
    assert asks[:3] == ["SEE?", "HOWFAR", "POS"] and asks[-1] == "MISSED"


def test_engine_table_rows() -> None:
    h = emit.render_words_h(spec())
    assert (
        "enum class SkillKind : uint8_t { kFind, kWander, kExplore, kSetxy, kGoto, kGotoNear" in h
    )
    assert "kLookStill" in h  # the cpp: override
    assert (
        '"lookstill", true, true, false, false, true, 2, {WireKey::kPan, WireKey::kMs}},  // LOOKSTILL'
        in h
    )
    assert '"see?", false, false, true, false, true, 1, {WireKey::kThing}},  // SEE?' in h
    assert '"face", false, false, false, true, false, 1, {WireKey::kThing}},  // FACE' in h


# Tank Logo LLD §34: the wire's game question is not WordSpec.game (a game word)
def test_the_wire_game_question_has_its_own_name() -> None:
    s = spec()
    h = emit.render_words_h(s)
    assert "bool run; bool look_for; bool asks_game; bool person;" in h
    asks_game = [w.name for w in s.words if w.wire is not None and w.wire.asks_game]
    assert asks_game == ["SEE?", "HOWFAR"]


def test_words_json_carries_the_errors_the_page_says_itself() -> None:  # Tank Logo LLD §34 (7046)
    s = spec()
    assert json.loads(emit.render_words_json(s))["errors"] == {"7046": s.errors[7046]}


def test_words_json_has_no_wire() -> None:  # the pages stay as they are
    assert "wire" not in json.loads(emit.render_words_json(spec()))["words"][0]
    assert "goto_near" not in emit.render_words_json(spec())


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ({"send": ["thing"]}, "exactly one of skill"),
        ({"skill": "x", "ask": "y"}, "exactly one of skill"),
        ({"skill": "x", "send": ["thing"], "colour": 1}, "unknown fields"),
        ({"skill": "x", "send": ["bogus"]}, "unknown wire key"),
        ({"skill": "x", "send": ["at"]}, "does not match"),
        ({"skill": "x", "send": []}, "sends 0 of its 1"),
        ({"skill": "x", "send": ["thing", "s", "cm"]}, "more than 2"),
    ],
)
def test_a_bad_wire_block_is_refused(raw: dict[str, object], why: str) -> None:
    thing = [model.Input(name="thing", type="thing")]
    with pytest.raises(ValueError, match=why):
        model._load_wire("W", raw, thing)  # pyright: ignore[reportPrivateUsage]


def test_setxy_to_takes_two_numbers() -> None:
    nums = [model.Input(name="x", type="number"), model.Input(name="y", type="number")]
    w = model._load_wire("SETXY", {"skill": "setxy", "send": ["to"]}, nums)  # pyright: ignore[reportPrivateUsage]
    assert w is not None and w.send == ["to"]


# Review U10: one write / check loop for logogen and protogen (tools/gencheck)
def test_write_then_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from gencheck import write_or_check

    out = {"a/b.h": "x — y\n"}
    assert write_or_check(tmp_path, out, write=True, wrote="w {n}", stale="s {path}") == 0
    assert (tmp_path / "a" / "b.h").read_bytes() == "x — y\n".encode()
    assert write_or_check(tmp_path, out, write=False, wrote="w {n}", stale="s {path}") == 0
    (tmp_path / "a" / "b.h").write_text("old", encoding="utf-8")
    assert (
        write_or_check(tmp_path, {**out, "c.h": ""}, write=False, wrote="", stale="s {path}") == 1
    )
    assert capsys.readouterr().out == "w 1\ns a/b.h\ns c.h\n"


# Review 2026-12-25 F1 (Tank Logo LLD §27.10): the game flag is data, never a hand list in C++
def _person_word(**extra: object) -> dict[str, object]:
    person = [{"name": "person", "type": "person"}]
    return {
        "name": "HIDE",
        "kind": "command",
        "level": 2,
        "group": "move",
        "moves": False,
        "inputs": person,
        **extra,
    }


def test_a_person_input_makes_a_game_word() -> None:
    (hide,) = model._load_words([_person_word()])  # pyright: ignore[reportPrivateUsage]
    assert hide.game


def test_a_person_word_marked_not_game_is_refused() -> None:
    with pytest.raises(ValueError, match="HIDE: a person input makes it a game word"):
        model._load_words([_person_word(game=False)])  # pyright: ignore[reportPrivateUsage]


def test_the_game_words_are_exactly_caught_face_escape_follow() -> None:
    """SEE? / HOWFAR's wire.asks_game (they say "game" in a game run) is not the word's game flag."""
    s = spec()
    assert [w.name for w in s.words if w.game] == ["FACE", "ESCAPE", "FOLLOW", "CAUGHT?"]
    assert not s.word("SEE?").game and not s.word("HOWFAR").game


def test_words_h_carries_the_game_flag() -> None:
    h = emit.render_words_h(spec())
    assert "const char* missing; bool game; bool moves;" in h
    row = next(line for line in h.splitlines() if line.startswith('    {"CAUGHT?"'))
    assert '"", true, false, false, false, false},' in row


# Review 2026-12-25 A2 (Tank Logo LLD §26.3): whether a word moves is a field in words.yaml, never its colour group
MOVING = [
    "FORWARD", "BACK", "RIGHT", "LEFT", "SPEED", "LOOK", "HOME", "GO", "HOLD", "ARC", "PIVOT",
    "FIND", "FIND?", "WANDER", "EXPLORE", "SETXY", "AREA", "FACE", "ESCAPE", "FOLLOW", "LOOKFOR",
    "GOTO", "GOTO.NEAR", "GOTO.FOR", "APPROACH", "SPIN", "LOOKSTILL", "CHECK", "RULEOUT", "MISSED",
]  # fmt: skip


def test_the_moving_words_are_exactly_these() -> None:
    assert [w.name for w in spec().words if w.moves] == MOVING


def test_a_skill_word_that_does_not_say_it_moves_is_refused() -> None:
    word = {
        "name": "ROAM",
        "kind": "command",
        "level": 2,
        "group": "sense",
        "inputs": [{"name": "s", "type": "number"}],
        "wire": {"skill": "roam", "send": ["s"]},
    }
    with pytest.raises(ValueError, match="ROAM: a skill word must say moves: true"):
        model._load_words([word])  # pyright: ignore[reportPrivateUsage]
    (roam,) = model._load_words([{**word, "moves": True}])  # pyright: ignore[reportPrivateUsage]
    assert roam.moves


def test_an_encoder_word_that_does_not_say_it_moves_is_refused() -> None:
    word = {"name": "CREEP", "kind": "command", "level": 1, "group": "show", "needs": ["encoders"]}
    with pytest.raises(
        ValueError, match="CREEP: a word that needs the encoders must say moves: true"
    ):
        model._load_words([word])  # pyright: ignore[reportPrivateUsage]


def test_the_colour_group_no_longer_decides_moves() -> None:
    word = {"name": "WIGGLE", "kind": "command", "level": 1, "group": "move", "moves": False}
    (wiggle,) = model._load_words([word])  # pyright: ignore[reportPrivateUsage]
    assert not wiggle.moves


def test_a_command_that_does_not_say_moves_is_refused() -> None:  # design-notes §316 minor, LLD §34
    word = {"name": "BLINK", "kind": "command", "level": 1, "group": "show"}
    with pytest.raises(ValueError, match="BLINK: a command must say moves: true or false"):
        model._load_words([word])  # pyright: ignore[reportPrivateUsage]
    (blink,) = model._load_words([{**word, "moves": False}])  # pyright: ignore[reportPrivateUsage]
    assert not blink.moves


def test_a_reporter_needs_no_moves() -> None:
    word = {"name": "TILT", "kind": "reporter", "level": 1, "group": "sense"}
    (tilt,) = model._load_words([word])  # pyright: ignore[reportPrivateUsage]
    assert not tilt.moves


# Tank Logo LLD §34: how an engine word ends (SkillEnd), its skill_failed reason and its code - one table
ENDS = [
    "kDone", "kNotFound", "kLost", "kOutsideArea", "kNoWay", "kBlocked", "kUnknownThing", "kStale", "kLearning",
    "kRefused", "kCaught", "kNoFrame", "kNoPlace",
]  # fmt: skip
CODES = [0, 7050, 7051, 7054, 7055, 7024, 7053, 7052, 7056, 7064, 0, 7052, 7068]


def test_words_h_carries_the_skill_ends_their_reasons_and_codes() -> None:
    h = emit.render_words_h(spec())
    assert "enum class SkillEnd : uint8_t { " + ", ".join(ENDS) + " };" in h
    assert "inline constexpr uint16_t kSkillEndCodes[] = {" + ", ".join(map(str, CODES)) + "};" in h
    assert (
        '{"stale", SkillEnd::kRefused}' in h
    )  # the engine's stale is 7064; the tank's own is kStale (7052)
    assert '{"no_place", SkillEnd::kNoPlace}' in h
    assert "SkillEnd::kStale}" not in h and "SkillEnd::kDone}" not in h


def test_the_engines_wire_module() -> None:
    py = emit_wire.render_logo_wire_py(spec())
    assert py.startswith('"""GENERATED by logogen')
    assert '    "stale": 7064,\n' in py
    assert '    "stale": "The AI helper couldn\'t do that just then.",\n' in py
    assert '    "blocked": "Something is in the way.",\n' in py  # 7024 without " on line {line}"
    assert '    "no_route",\n' in py and '    "wanderspot",\n' in py


@pytest.mark.parametrize(
    ("rows", "why"),
    [
        ([{"end": "done", "code": 0}, {"end": "done", "code": 0}], "twice"),
        ([{"end": "lost", "reason": "lost", "code": 7999}], "no error 7999"),
        (
            [{"end": "a", "reason": "x", "code": 7050}, {"end": "b", "reason": "x", "code": 7051}],
            "twice",
        ),
        ([{"end": "bad", "reason": "bad", "code": 7002}], "placeholder"),
        ([{"end": "odd", "colour": 1, "code": 0}], "unknown fields"),
    ],
)
def test_a_bad_skill_ends_table_is_refused(rows: list[dict[str, object]], why: str) -> None:
    errors = {7002: "{word} needs {what}.", 7050: "a", 7051: "b"}
    with pytest.raises(ValueError, match=why):
        skill_ends.load_skill_ends(rows, errors)
