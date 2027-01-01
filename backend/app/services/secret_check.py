"""Finds text that looks like a password, key or token, to ask about it before it is kept.

It looks for a secret next to a word that announces one, and for keys whose shape
gives them away. It reads "the password is in the password manager" as what it
is: where something is kept, not the thing itself.
"""

import hashlib
import re
from dataclasses import dataclass

_WORD = (
    r"(?:pass(?:word|wd|phrase|code)?|pwd|secret|token|credentials?|psk|pin(?:[ _-]?code)?|"
    r"(?:api|access|private|preshared|pre-shared|shared|encryption|auth|secret|signing|license|recovery)[ _-]?key)s?"
)
# `DB_PASSWORD=…`, `password: …`, `| Password | … |`, `--token …`, `"apiKey": "…"`.
_NAMED = re.compile(
    rf"(?P<name>(?:[\w.-]*[_.-]|[a-z]+(?=[A-Z])|\b(?:[a-z'’]+ ){{0,3}})?(?<![a-z]){_WORD}(?:[_-][\w-]*)?)"
    r"[\"'`*_\])]*\s*(?P<sep>:=|=>|[:=|]|\bis\b|\bwas\b)\s*(?P<value>.+)",
    re.IGNORECASE,
)
_FLAG = re.compile(rf"(?:^|\s)--?[\w-]*{_WORD}(?:=|\s+)(?P<value>\S+)", re.IGNORECASE)
_SHAPES = (
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "key or token",
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|sk-[\w-]{16,}|xox[abprs]-[\w-]{10,}"
            r"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{30,}|hf_[A-Za-z0-9]{20,}|tskey-[\w-]{10,}"
            r"|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,})"
        ),
    ),
    ("password hash", re.compile(r"\$(?:2[aby]|5|6|y|argon2id?)\$[\w./$=,+-]{20,}")),
    ("password in a web address", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]*:(?P<value>[^\s/@]+)@", re.IGNORECASE)),
    ("password in a command", re.compile(r"\bcurl\b.*?\s(?:-u|--user)[ =]?[\"']?[^\s:\"']+:(?P<value>[^\s\"']+)")),
    ("token", re.compile(r"\bBearer\s+(?P<value>[\w.~+/=-]{12,})")),
)
# What people write where a secret would go.
_NOT_ONE = re.compile(
    r"(?:str(?:ing)?|int|bool|none|null|nil|true|false|yes|no|empty|blank|unknown|unset|required|optional|default|"
    r"n/?a|tbd|todo|same|hidden|redacted|removed|example|placeholder|password|passwd|secret|token|key|auto|random|"
    r"generated|prompt|file|env|here|below|above|needed|changeme|change-me|your[\w-]*|my[\w-]*|see|kept|stored|saved|"
    r"in|on|at|ask|from|use|the|a|an|not|only|set|found|with|and|or|to|for|it|this|that|what|when)[.,;:!?]*",
    re.IGNORECASE,
)
_STAND_IN = re.compile(
    r"^(?:[<{\[$%(&]|\*+$|x{3,}$|\.{2,}|…|_…_|-+$|[~/]|\./|env[.(]|os\.|process\.|config\.|settings\.)", re.IGNORECASE
)


@dataclass(frozen=True)
class Finding:
    """One suspect. ``hint`` is enough to recognise it by, never the whole."""

    line: int
    what: str
    hint: str
    digest: str
    # The words before it, to find it by on a page without line numbers.
    near: str = ""


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _hint(value: str) -> str:
    return f"{value[:2]}{'•' * min(max(len(value) - 2, 3), 10)}"


def _value(raw: str, *, prose: bool, numbers: bool) -> str | None:
    """The secret at the start of what follows the word, or None when it is something else."""
    raw = raw.strip().lstrip("*_ ")
    quoted = re.match(r"([\"'`])(?P<v>[^\"'`]+)\1", raw)
    if quoted:
        value = quoted["v"].strip()
    else:
        # A table cell ends at its bar; a sentence is about the secret, a single word may be it.
        words = raw.split("|")[0].split()
        value = words[0].rstrip(",;") if words else ""
        value = re.sub(r"[*_`\"')\]]+$", "", value)
        if len(words) > 1 and not re.match(r"[#(/;,&-]|//", words[1]) and not _mixed(value):
            return None
        if prose and not _mixed(value):
            return None
    if len(value) < 4 or _STAND_IN.match(value) or _NOT_ONE.fullmatch(value):
        return None
    if re.match(r"[\w.]+\(", value) or re.match(r"https?://[^@]*$", value):
        return None
    if value.isdigit() and not numbers:
        return None
    return value


def _mixed(value: str) -> bool:
    """Letters with digits or symbols: the look of a secret rather than a word."""
    return bool(re.search(r"\d", value) or re.search(r"\w[!@#$%^&*+=?~]|[!@#$%^&*+=?~]\w", value))


def find_secrets(text: str) -> list[Finding]:
    text = text or ""
    found: dict[str, Finding] = {}

    def add(line: int, what: str, value: str) -> None:
        before = text.split("\n")[line - 1].split(value.split("\n")[0])[0]
        near = " ".join(re.sub(r"[*_`#|>\"']+|^\s*[-+]\s", " ", before).split())[-50:]
        found.setdefault(_digest(value), Finding(line, what, _hint(value), _digest(value), near))

    for number, line in enumerate(text.split("\n"), 1):
        taken = False
        for what, shape in _SHAPES:
            for match in shape.finditer(line):
                value = match.groupdict().get("value") or match.group(0)
                if not _STAND_IN.match(value) and not _NOT_ONE.fullmatch(value):
                    if value.startswith("-----"):
                        value = "\n".join(text.split("\n")[number - 1 : number + 2])
                    add(number, what, value)
                    taken = True
        if taken:
            continue
        named = _NAMED.search(line)
        if named:
            word = named["name"].strip().lower()
            value = _value(
                named["value"],
                prose=named["sep"].lower() in ("is", "was"),
                numbers=bool(re.search(r"pass|pwd|pin|psk", word)),
            )
            if value:
                add(number, _kind(word), value)
                continue
        flag = _FLAG.search(line)
        value = _value(flag["value"], prose=False, numbers=False) if flag else None
        if value:
            add(number, "password or key in a command", value)
    return list(found.values())


def _kind(word: str) -> str:
    if re.search(r"key", word):
        return "key"
    if re.search(r"token|secret|credential", word):
        return "token"
    return "PIN" if re.search(r"\bpin", word) else "password"


def unsettled(text: str, *, settled: list[str] | None = None, before: str = "") -> list[Finding]:
    """What to ask about: not what was already said to be harmless, nor what the page already held."""
    known = set(settled or []) | {finding.digest for finding in find_secrets(before)}
    return [finding for finding in find_secrets(text) if finding.digest not in known]
