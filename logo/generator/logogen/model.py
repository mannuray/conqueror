"""Load and validate logo/spec/words.yaml and the conformance tests (grammar.md, tests/README.md)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml

from logogen.skill_ends import SkillEndRow, load_skill_ends

KINDS = {"command", "reporter", "control", "operator", "constant"}
# The VM carries a command's or reporter's inputs in an effect of this many slots (vm.h `Effect::args`).
MAX_EFFECT_ARGS = 3
EFFECT_KINDS = {"command", "reporter"}
# the editor's colour per word (LLD §21.3)
GROUPS = {"move", "turn", "flow", "show", "sense", "maths"}
TYPES = {
    "number",
    "condition",
    "any",
    "side",
    "colour",
    "look",
    "sound",
    "notes",
    "text",
    "thing",
    "person",
    "list",
    "block",
    "template",
    "template-block",
    "spot",  # [x y] in cm, two numbers -1000..1000 (Tank Logo LLD §29.2, 7067)
    "place",  # a spot, or a word naming a place on the map (GOTO)
}
WHAT = {  # how a missing input is named in messages ("FORWARD needs a distance, like FORWARD 50.")
    "times": "how many times",
    "steps": "its steps in [ ]",
    "yes": "steps in [ ]",
    "no": "steps in [ ]",
    "where": "where to look",
    "how": "a template in [ ]",
    "test": "a test",
}


@dataclass
class Input:
    name: str
    type: str
    unit: str = ""
    min_milli: int | None = None
    max_milli: int | None = None

    @property
    def what(self) -> str:
        if self.name in WHAT:
            return WHAT[self.name]
        article = "an" if self.name[0] in "aeiou" else "a"
        return f"{article} {self.name}"


# The engine words' wire keys (Tank Logo LLD §29.10): what input types each key takes. `to` / `at` take one spot
# (or GOTO's place), or two numbers (SETXY); the number keys one number each.
WIRE_KEYS = {
    "thing": ("thing", "person"),
    "to": ("spot", "place", "number"),
    "at": ("spot",),
    "s": ("number",),
    "cm": ("number",),
    "deg": ("number",),
    "pan": ("number",),
    "ms": ("number",),
}
WIRE_MAX_KEYS = 2


@dataclass
class Wire:
    """How an engine word travels to the AI engine (Tank Logo LLD §29.10)."""

    msg: str  # "skill" (skill_start) or "ask" (skill_ask)
    name: str  # its wire name
    send: list[str] = field(default_factory=list[str])
    run: bool = False
    look_for: bool = False
    # an ask that says "game":true in a game run (SEE? / HOWFAR) - not a game word (WordSpec.game)
    asks_game: bool = False
    cpp: str = ""  # the C++ enumerator's name without k ("" = from the word's name)


@dataclass
class Word:
    name: str
    kind: str
    level: int
    group: str = ""
    aliases: list[str] = field(default_factory=list[str])
    inputs: list[Input] = field(default_factory=list[Input])
    needs: list[str] = field(default_factory=list[str])
    example: str = ""
    help: str = ""
    missing: str = ""
    wire: Wire | None = None
    library: bool = False  # the built-in library defines it (Tank Logo LLD §31.7)
    library_only: bool = False  # only the library may use it (FAIL: 7069)
    needs_library: bool = False  # only with the developer switch on (FIND?: 7070)
    # a game word: the program is a game run - the child-play envelope and the keep-out (Tank Logo LLD §27.10)
    game: bool = False
    # moves the tank, its camera or where it may go: never inside LAUNCH (Tank Logo LLD §26.3, 7057)
    moves: bool = False

    @property
    def cpp(self) -> str:
        """The word's SkillKind / AskQ enumerator without k: GOTO.NEAR -> GotoNear, FREE? -> Free."""
        if self.wire is not None and self.wire.cpp:
            return self.wire.cpp
        return "".join(p.capitalize() for p in self.name.replace("?", "").split("."))


@dataclass
class Case:
    name: str
    src: str
    expect_ok: bool
    reads: str = ""
    code: int = 0
    line: int = 0
    col: int = 0
    message_has: str = ""
    encoders: bool = True
    check: bool = True
    handles_obstacles: int = -1
    your_words: str = ""
    tail_calls: str = "-"  # "-" = not checked; "" = no tail calls expected
    ai: bool = False  # the tank has the AI helper (skill server)
    things: str = ""  # its things: "word=name|name;..." (empty = none)
    learning: bool = False  # the AI helper is learning a word (7056, Tank Logo LLD §24.4)
    library: bool = (
        False  # the developer switch is on: the built-in library is compiled in (LLD §31)
    )


@dataclass
class RunCase:
    """A run test (tests/README.md "Run tests"): what the program asks for, in order, and how it ends."""

    name: str
    src: str
    does: str  # the actions joined by " | "
    end_code: int = 0  # 0 = finished
    end_line: int = 0
    message_has: str = ""
    distance_cm: int = 0  # 0 = nothing seen
    cut_short: int = 0  # bit n-1: the n-th motion is cut short by the obstacle brake
    stuck: int = 0  # bit n-1: the n-th motion ends with a stuck track
    # the laptop's answers to SEE? / HOWFAR in order: "1 0 N 120" (N = no answer in time)
    answers: str = ""
    # how each FIND / WANDER / EXPLORE / SETXY ends in order: "done not_found stop"
    skill_ends: str = ""
    # Plan G1: the tank is caught (game mode's CAUGHT?) for the whole run
    caught: bool = False
    # Plan S2: the developer switch is on - the built-in library is compiled in (Tank Logo LLD §31)
    library: bool = False


@dataclass
class Spec:
    words: list[Word]
    presets: dict[str, list[str]]
    reserved: list[str]
    errors: dict[int, str]
    limits: dict[str, int]
    cases: list[Case]
    colour_rgb: dict[str, tuple[int, int, int]] = field(
        default_factory=dict[str, tuple[int, int, int]]
    )
    look_deg: dict[str, tuple[int, int]] = field(default_factory=dict[str, tuple[int, int]])
    run_cases: list[RunCase] = field(default_factory=list[RunCase])
    person_words: list[str] = field(
        default_factory=list[str]
    )  # the game's person (Tank Logo LLD §27.1)
    end_words: list[str] = field(default_factory=list[str])  # ENDED's words (Tank Logo LLD §29.3)
    # how an engine word ends: SkillEnd, its skill_failed reason and its code (Tank Logo LLD §34)
    skill_ends: list[SkillEndRow] = field(default_factory=list[SkillEndRow])
    fail_codes: list[int] = field(default_factory=list[int])  # what FAIL may end with (LLD §31.2)
    page_errors: list[int] = field(
        default_factory=list[int]
    )  # the page says these itself (LLD §34)
    library_limits: dict[str, int] = field(
        default_factory=dict[str, int]
    )  # the image's own (§31.3)
    library_src: str = ""  # logo/library/library.logo

    def word(self, name: str) -> Word:
        return next(w for w in self.words if w.name == name)

    def alias_target(self, alias: str) -> str:
        return next(w.name for w in self.words if alias in w.aliases)


def _milli(v: Any) -> int:
    return round(float(v) * 1000)


def _load_wire(name: str, raw: dict[str, Any] | None, inputs: list[Input]) -> Wire | None:
    """A word's wire: block, checked against its inputs (Tank Logo LLD §29.10)."""
    if raw is None:
        return None
    msgs = [m for m in ("skill", "ask") if m in raw]
    if len(msgs) != 1:
        raise ValueError(f"{name}: wire needs exactly one of skill: or ask:")
    known = {"skill", "ask", "send", "run", "look_for", "asks_game", "cpp"}
    if set(raw) - known:
        raise ValueError(f"{name}: wire has unknown fields {sorted(set(raw) - known)}")
    send = [str(k) for k in raw.get("send", [])]
    if len(send) > WIRE_MAX_KEYS:
        raise ValueError(f"{name}: wire sends more than {WIRE_MAX_KEYS} keys")
    i = 0
    for key in send:
        if key not in WIRE_KEYS:
            raise ValueError(f"{name}: unknown wire key {key}")
        if i >= len(inputs) or inputs[i].type not in WIRE_KEYS[key]:
            raise ValueError(f"{name}: wire key {key} does not match its inputs")
        two = key == "to" and inputs[i].type == "number"  # SETXY: x then y
        if two and (i + 1 >= len(inputs) or inputs[i + 1].type != "number"):
            raise ValueError(f"{name}: wire key to needs a spot, a place or two numbers")
        i += 2 if two else 1
    if i != len(inputs):
        raise ValueError(f"{name}: wire sends {i} of its {len(inputs)} inputs")
    return Wire(
        msg=msgs[0],
        name=str(raw[msgs[0]]),
        send=send,
        run=bool(raw.get("run", False)),
        look_for=bool(raw.get("look_for", False)),
        asks_game=bool(raw.get("asks_game", False)),
        cpp=str(raw.get("cpp", "")),
    )


def _game(name: str, raw: dict[str, Any], inputs: list[Input]) -> bool:
    """A word is a game word when it has a person input or says `game: true` (Tank Logo LLD §27.10). A person word
    marked `game: false` is refused: a word driving relative to a person never runs without the game's safety."""
    person = any(i.type == "person" for i in inputs)
    if person and raw.get("game", True) is not True:
        raise ValueError(f"{name}: a person input makes it a game word - it cannot be game: false")
    return person or bool(raw.get("game", False))


def _moves(name: str, raw: dict[str, Any], wire: Wire | None, needs: list[str]) -> bool:
    """`moves:` in words.yaml (Tank Logo LLD §26.3, §34): true is required of every skill word and every word that
    needs the encoders, so a new moving word is never allowed inside LAUNCH by mistake; every command says true or
    false (a forgotten field fails here, design-notes §316). Not guessed from the colour group."""
    said = raw.get("moves")
    moves = False if said is None else said
    if not isinstance(moves, bool):
        raise TypeError(f"{name}: moves must be true or false")
    if wire is not None and wire.msg == "skill" and not moves:
        raise ValueError(f"{name}: a skill word must say moves: true")
    if "encoders" in needs and not moves:
        raise ValueError(f"{name}: a word that needs the encoders must say moves: true")
    if said is None and raw.get("kind") == "command":
        raise ValueError(f"{name}: a command must say moves: true or false")
    return moves


def _load_words(raw: list[dict[str, Any]]) -> list[Word]:
    words: list[Word] = []
    for w in raw:
        name = str(w["name"])
        if w["kind"] not in KINDS:
            raise ValueError(f"{name}: unknown kind {w['kind']}")
        if w.get("group") not in GROUPS:
            raise ValueError(f"{name}: unknown group {w.get('group')}")
        inputs: list[Input] = []
        for i in w.get("inputs", []):
            if i["type"] not in TYPES:
                raise ValueError(f"{name}: unknown input type {i['type']}")
            rng = i.get("range")
            inputs.append(
                Input(
                    name=str(i["name"]),
                    type=str(i["type"]),
                    unit=str(i.get("unit", "")),
                    min_milli=_milli(rng[0]) if rng else None,
                    max_milli=_milli(rng[1]) if rng else None,
                )
            )
        if w["kind"] in EFFECT_KINDS and len(inputs) > MAX_EFFECT_ARGS:
            raise ValueError(
                f"{name}: more than {MAX_EFFECT_ARGS} inputs - the VM's effect holds {MAX_EFFECT_ARGS}"
            )
        needs = [str(n) for n in w.get("needs", [])]
        wire = _load_wire(name, w.get("wire"), inputs)
        words.append(
            Word(
                game=_game(name, w, inputs),
                moves=_moves(name, w, wire, needs),
                name=name,
                kind=str(w["kind"]),
                level=int(w["level"]),
                group=str(w["group"]),
                aliases=[str(a) for a in w.get("aliases", [])],
                inputs=inputs,
                needs=needs,
                example=str(w.get("example", "")),
                help=str(w.get("help", "")),
                missing=str(w.get("missing", "")),
                wire=wire,
                library=bool(w.get("library", False)),
                library_only=bool(w.get("library_only", False)),
                needs_library=bool(w.get("needs_library", False)),
            )
        )
    return words


def _your_words(d: dict[str, Any] | None) -> str:
    if not d:
        return ""
    return "".join(
        f"{k.upper()}:{v['inputs']}:{1 if v['gives_value'] else 0};" for k, v in d.items()
    )


def _things(d: Any) -> str:
    if not d:
        return ""
    if not isinstance(d, dict):
        raise TypeError(f"things: expected a mapping of word to a list of names, got {d!r}")
    out = ""
    items: list[tuple[Any, Any]] = list(d.items())  # pyright: ignore[reportUnknownArgumentType]
    for word, names in items:
        if not isinstance(names, list):
            raise TypeError(f"things: {word!r} must be a list of names, got {names!r}")
        texts: list[Any] = [word, *names]  # pyright: ignore[reportUnknownVariableType]
        for text in texts:
            if not isinstance(text, str):
                raise TypeError(f"things: {text!r} must be a string")
            if any(ch in text for ch in "=|;"):
                raise ValueError(f"things: {text!r} must not contain '=', '|' or ';'")
        out += f"{word}={'|'.join(texts[1:])};"
    return out


RUNNER_VERSIONS = (
    "v1",
    "v1.1",
)  # the versions the tank's runner builds (Tank Logo LLD §28, Plan N10)


def _load_cases(path: Path) -> list[Case]:
    from logogen.emit import normalize_reads  # local import: emit imports model

    out: list[Case] = []
    for c in yaml.safe_load(path.read_text(encoding="utf-8")):
        if str(c.get("version", "v1")) not in RUNNER_VERSIONS:
            continue
        exp = c["expect"]
        tank = c.get("tank", {})
        case = Case(
            name=str(c["name"]),
            src=str(c["source"]).rstrip("\n"),
            expect_ok=exp == "ok",
            encoders=bool(tank.get("encoders", True)),
            ai=bool(tank.get("ai", False)),
            things=_things(tank.get("things")),
            learning=bool(tank.get("learning", False)),
            library=bool(
                c.get("library", False)
            ),  # `library: on` (YAML reads on / off as true / false)
            check=bool(c.get("check", True)),
            handles_obstacles=int(c["handles_obstacles"]) if "handles_obstacles" in c else -1,
            your_words=_your_words(c.get("your_words")),
            tail_calls=",".join(sorted(str(n).upper() for n in c["tail_calls"]))
            if "tail_calls" in c
            else "-",
            message_has=str(c.get("message_has", "")),
        )
        if case.expect_ok:
            case.reads = normalize_reads(str(c["reads"]))
        else:
            case.code, case.line, case.col = int(exp["error"]), int(exp["line"]), int(exp["col"])
        out.append(case)
    return out


def _bits(motions: list[Any]) -> int:
    bits = 0
    for n in motions:
        if not 1 <= int(n) <= 64:
            raise ValueError(f"world: motion {n} is not from 1 to 64")
        bits |= 1 << (int(n) - 1)
    return bits


# A run case's skill ends: every SkillEnd (words.yaml skill_ends) and "stop", the STOP key (a tank-side ending)
STOP_END = "stop"


def _wire_list(a: list[Any]) -> str:
    """A list answer as the engine sends it, without spaces: [[120,40],[-30,200]] (whole numbers, nested lists)."""
    parts: list[str] = []
    for x in a:
        if isinstance(x, list):
            parts.append(_wire_list(cast(list[Any], x)))
        elif isinstance(x, int) and not isinstance(x, bool):
            parts.append(str(x))
        else:
            raise TypeError(f"world: list answer item {x!r} is not a whole number or a list")
    return "[" + ",".join(parts) + "]"


def _answers(raw: list[Any]) -> str:
    """world.answers: true / false / a number of cm / a list (Tank Logo LLD §29.4) / null (no answer in time), one
    per question asked."""
    out: list[str] = []
    for a in raw:
        if a is None:
            out.append("N")
        elif isinstance(a, bool):
            out.append("1" if a else "0")
        elif isinstance(a, int):
            out.append(str(a))
        elif isinstance(a, list):
            out.append(_wire_list(cast(list[Any], a)))
        else:
            raise ValueError(f"world: answer {a!r} is not true, false, a number, a list or null")
    return " ".join(out)


def _skill_ends(raw: list[Any], end_words: list[str], names: set[str]) -> str:
    """world.skill_ends: a SkillEnd name, {ended: <end word>} (skill_done with "ended") or {value: true / false}
    (skill_done with "value", LOOKSTILL / CHECK) - Tank Logo LLD §29.3."""
    out: list[str] = []
    for e in raw:
        if isinstance(e, dict):
            d = cast(dict[str, Any], e)
            if "ended" in d and str(d["ended"]) in end_words:
                out.append(f"ended:{d['ended']}")
            elif "value" in d and isinstance(d["value"], bool):
                out.append(f"value:{1 if d['value'] else 0}")
            else:
                raise ValueError(
                    f"world: skill end {e!r} is not {{ended: <end word>}} or {{value: true / false}}"
                )
        elif str(e) in names:
            out.append(str(e))
        else:
            raise ValueError(f"world: skill end {e!r} is not one of {sorted(names)}")
    return " ".join(out)


def _load_run_cases(path: Path, end_words: list[str], names: set[str]) -> list[RunCase]:
    out: list[RunCase] = []
    for c in yaml.safe_load(path.read_text(encoding="utf-8")):
        if str(c.get("version", "v1")) not in RUNNER_VERSIONS:
            continue
        world: dict[str, Any] = c.get("world", {})
        ends = c["ends"]
        case = RunCase(
            name=str(c["name"]),
            src=str(c["source"]).rstrip("\n"),
            does=" | ".join(str(d) for d in c["does"]),
            message_has=str(c.get("message_has", "")),
            distance_cm=int(world.get("distance", 0)),
            cut_short=_bits(world.get("cut_short", [])),
            stuck=_bits(world.get("stuck", [])),
            answers=_answers(world.get("answers", [])),
            skill_ends=_skill_ends(world.get("skill_ends", []), end_words, names),
            caught=bool(world.get("caught", False)),
            library=bool(c.get("library", False)),
        )
        if ends != "finished":
            case.end_code, case.end_line = int(ends["error"]), int(ends["line"])
        out.append(case)
    return out


def _check_preset_data(spec: Spec) -> None:
    """Every colour has its r g b (0-255); every LOOK preset but HOME has its angles."""
    for name in spec.presets["colour"]:
        rgb = spec.colour_rgb.get(name)
        if rgb is None or not all(0 <= x <= 255 for x in rgb):
            raise ValueError(f"colour_rgb: {name} needs [r, g, b] from 0 to 255")
    for name in spec.presets["look"]:
        if name != "HOME" and name not in spec.look_deg:
            raise ValueError(f"look_deg: {name} needs [pan, tilt]")


def load(root: Path) -> Spec:
    spec_dir = root / "logo" / "spec"
    raw = yaml.safe_load((spec_dir / "words.yaml").read_text(encoding="utf-8"))
    raw_presets: dict[str, Any] = raw["presets"]
    presets = {
        k: [str(x) for x in cast(list[Any], v)]
        for k, v in raw_presets.items()
        if isinstance(v, list)
    }
    cases = _load_cases(spec_dir / "tests" / "reading.yaml") + _load_cases(
        spec_dir / "tests" / "errors.yaml"
    )
    spec = Spec(
        words=_load_words(raw["words"]),
        presets=presets,
        reserved=[str(r) for r in raw["reserved"]],
        errors={int(k): str(v) for k, v in raw["errors"].items()},
        limits={str(k): int(v) for k, v in raw["limits"].items()},
        cases=cases,
        colour_rgb={
            str(k): (int(v[0]), int(v[1]), int(v[2])) for k, v in raw["colour_rgb"].items()
        },
        look_deg={str(k): (int(v[0]), int(v[1])) for k, v in raw["look_deg"].items()},
        person_words=[str(w).lower() for w in raw.get("person_words", [])],
        end_words=[str(w) for w in raw.get("end_words", [])],
        fail_codes=[int(c) for c in raw.get("fail_codes", [])],
        page_errors=[int(c) for c in raw.get("page_errors", [])],
        library_limits={str(k): int(v) for k, v in raw.get("library_limits", {}).items()},
        library_src=(root / "logo" / "library" / "library.logo").read_text(encoding="utf-8"),
    )
    errors = spec.errors
    spec.skill_ends = load_skill_ends(raw["skill_ends"], errors)
    names = {r.end for r in spec.skill_ends} | {STOP_END}
    spec.run_cases = _load_run_cases(spec_dir / "tests" / "running.yaml", spec.end_words, names)
    _check_preset_data(spec)
    check_library(spec.library_src, spec)
    for code in spec.page_errors:
        if code not in spec.errors:
            raise ValueError(f"page_errors: unknown error code {code}")
    for r in spec.run_cases:
        if r.end_code and r.end_code not in spec.errors:
            raise ValueError(f"run case {r.name}: unknown error code {r.end_code}")
    for c in spec.cases:
        if not c.expect_ok and c.code not in spec.errors:
            raise ValueError(f"case {c.name}: unknown error code {c.code}")
    return spec


LIB_LIMIT_KEYS = {"code", "consts", "items", "text", "procs"}


def _lib_lines(src: str) -> list[tuple[int, str]]:
    """The library's lines without comments (`;` to the end of a line) and blank lines: (line number, text)."""
    out: list[tuple[int, str]] = []
    for n, raw in enumerate(src.splitlines(), start=1):
        text = raw.split(";", 1)[0].strip()
        if text:
            out.append((n, text))
    return out


def check_library(src: str, spec: Spec) -> None:
    """What logogen can check of the library text (Tank Logo LLD §31.7) - the native image test compiles it: every
    `library: true` word defined once with its input count, a reporter's body has an OUTPUT, every `$` name defined
    once, only those two kinds of name defined, nothing outside `TO ... END`. Raises ValueError naming the line."""
    if set(spec.library_limits) != LIB_LIMIT_KEYS:
        raise ValueError(f"library_limits: needs exactly {sorted(LIB_LIMIT_KEYS)}")
    public = {w.name: w for w in spec.words if w.library}
    defined: dict[str, int] = {}
    head: tuple[int, str] | None = None
    body: list[str] = []
    for n, text in _lib_lines(src):
        first = text.split()[0].upper()
        if head is None:
            if first != "TO":
                raise ValueError(f"library line {n}: a statement outside TO ... END")
            parts = text.split()
            if len(parts) < 2:
                raise ValueError(f"library line {n}: TO needs a name")
            name = parts[1].upper()
            if name in defined:
                raise ValueError(f"library line {n}: {name} is defined twice")
            if not name.startswith("$") and name not in public:
                raise ValueError(
                    f"library line {n}: {name} - the library defines only its words and $ names"
                )
            w = public.get(name)
            if w is not None and len(parts) - 2 != len(w.inputs):
                raise ValueError(f"library line {n}: {name} takes {len(w.inputs)} input(s)")
            defined[name] = n
            head, body = (n, name), []
        elif first == "END" and text.upper() == "END":
            hn, name = head
            w = public.get(name)
            if (
                w is not None
                and w.kind == "reporter"
                and not any("OUTPUT" in b.upper().split() for b in body)
            ):
                raise ValueError(f"library line {hn}: {name} gives a value - it needs an OUTPUT")
            head = None
        elif first == "TO":
            raise ValueError(f"library line {n}: TO inside {head[1]} - it has no END")
        else:
            body.append(text)
    if head is not None:
        raise ValueError(f"library line {head[0]}: {head[1]} has no END")
    for name in public:
        if name not in defined:
            raise ValueError(f"library: {name} is not defined")
