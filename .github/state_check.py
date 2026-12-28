"""Check the STATE.md that a pull request changes.

    python3 state_check.py --base <commit> --head <commit> [--rulings-only]
    python3 state_check.py                    # only the rules for the file in this folder

STATE.md is read out of git as text. Nothing from the pull request is run.
Exit 0: fine, or STATE.md did not change. 1: a rule fails. 2: git could not answer.
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

SCHEMA = "cross-model-state/v1"
FIELDS = ["schema", "project", "status", "updated", "updated_by", "base_commit"]
SECTIONS = [
    "Now",
    "Next step",
    "Decided",
    "Rejected",
    "Open questions",
    "Proposed (not ratified)",
    "Invariants / don't-touch",
    "Non-goals",
    "Working context",
    "Read for depth",
    "Recent changes",
]
HOME = {"Open questions": "Q", "Proposed (not ratified)": "P"}
MAX_LINES = 150

RULING = re.compile(r"^-?\s*[DR]-\d+:")
NUMBER = re.compile(r"^-\s*\**([DRQP]-\d+)\b")
# A ruling closes a question or proposal when it names it like this. "Q-001 parked" does not.
CLOSES = re.compile(
    r"(?:^-\s*[DR]-\d+:\s*|\(was |\balso (?:settles|covers) )([QP]-\d+)\b"
    r"(?!(?:\.\.[QP]-\d+)? parked\b)"
)
DATED = re.compile(r"^-\s*\**(\d{4}-\d\d-\d\d)\b")


class Problem(Exception):
    """The top of the file cannot be read, so no other rule can be checked."""


def read(text):
    """The fields at the top, the line they end on, and each section's entries by line number."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise Problem(1, "missing frontmatter (file must start with '---')")
    fields = {}
    end = 0
    for n, line in enumerate(lines[1:], 2):
        s = line.strip()
        if s == "---":
            end = n
            break
        if not s:
            continue
        if ":" not in s:
            raise Problem(n, f"bad frontmatter line: {s!r}")
        key, value = s.split(":", 1)
        fields[key.strip()] = value.strip()
    if not end:
        raise Problem(1, "frontmatter not closed with '---'")
    sections = []  # (name, line of the heading, [(line, entry)])
    comment = False
    for n, line in enumerate(lines[end:], end + 1):
        s = line.strip()
        if line.startswith("## "):
            sections.append((line[3:].strip(), n, []))
            comment = False
        elif comment:
            comment = "-->" not in s
        elif s.startswith("<!--"):
            comment = "-->" not in s
        elif s and sections:
            sections[-1][2].append((n, s))
    return fields, end, sections


def check_text(text):
    """Every broken rule in the file, as (line, message)."""
    out = []
    count = len(text.splitlines())
    if count > MAX_LINES:
        out.append((MAX_LINES + 1, f"STATE.md is {count} lines (cap {MAX_LINES})"))
    try:
        fields, end, sections = read(text)
    except Problem as e:
        return [*out, e.args]

    for key in FIELDS:
        if not fields.get(key):
            out.append((1, f"frontmatter field '{key}' missing or empty"))
    schema = fields.get("schema")
    if schema and schema != SCHEMA:
        out.append((1, f"unknown schema '{schema}' (known: {SCHEMA})"))
    for name, line, _ in sections:
        if name not in SECTIONS:
            out.append((line, f"section '## {name}' is not in the template"))
    entries = {}
    for name, _, found in sections:
        entries.setdefault(name, found)
    for name in SECTIONS:
        if name not in entries:
            out.append((end, f"required section '## {name}' missing"))

    for name in ("Decided", "Rejected"):
        needs = ["by:", "ratified:"] + (["revisit-if:"] if name == "Rejected" else [])
        for line, entry in entries.get(name, []):
            if not RULING.match(entry):
                out.append((line, f"{name} entry does not start with an ID (D-###/R-###)"))
            out += [(line, f"{name} entry missing '{x}'") for x in needs if x not in entry]

    first = {}
    closed = {}
    for name in ("Decided", "Rejected", *HOME):
        for line, entry in entries.get(name, []):
            m = NUMBER.match(entry)
            if not m:
                continue
            number = m.group(1)
            if number in first:
                was = f"first on line {first[number]}"
                out.append((line, f"{number} is used twice ({was}); numbers are never reused"))
            first.setdefault(number, line)
            if name not in HOME:
                for done in CLOSES.findall(entry):
                    closed.setdefault(done, line)
                continue
            for home, letter in HOME.items():
                if number[0] == letter and home != name:
                    where = f"{letter}- lines go under '{home}'"
                    out.append((line, f"{number} is under '{name}'; {where}"))
            if number in closed:
                at = f"line {closed[number]} already rules on a {number}"
                out.append((line, f"{number} is still listed, but {at}"))

    dates = [m.group(1) for _, e in entries.get("Recent changes", []) if (m := DATED.match(e))]
    updated = fields.get("updated", "")
    if updated and dates and max(dates) > updated:
        out.append((1, f"'updated' is {updated}, but the newest recent change is {max(dates)}"))
    return out


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip("\n")


def commit(ref):
    return git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")


def check_base(text, fork):
    """base_commit has to be the commit that the pull request branched from."""
    for n, line in enumerate(text.splitlines(), 1):
        base = line.partition(":")[2].strip()
        if not line.startswith("base_commit:") or not base:
            continue
        try:
            if commit(base) == fork:
                return []
        except RuntimeError:
            pass
        now = f"base_commit is {base}, but this pull request branched from {fork[:7]}"
        return [
            (n, f"{now}. Check the state against {fork[:7]}, then set base_commit to it"),
        ]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--rulings-only", action="store_true", help="skip the base_commit rule")
    args = ap.parse_args()
    if bool(args.base) != bool(args.head):
        ap.error("give both --base and --head, or neither")
    if args.head:
        try:
            head = commit(args.head)
            fork = git("merge-base", commit(args.base), head)
            if not git("diff", "--name-only", "--diff-filter=d", fork, head, "--", "STATE.md"):
                print("state-check: STATE.md did not change, so there is nothing to check")
                return 0
            text = git("show", f"{head}:STATE.md")
        except RuntimeError as e:
            print(f"state-check: {e}", file=sys.stderr)
            return 2
        found = check_text(text) + ([] if args.rulings_only else check_base(text, fork))
    else:
        found = check_text(Path("STATE.md").read_text(encoding="utf-8"))
    for line, msg in found:
        print(f"STATE.md:{line}: {msg}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error file=STATE.md,line={line}::{msg.replace('%', '%25')}")
    print(f"state-check: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
