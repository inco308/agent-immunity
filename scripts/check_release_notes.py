"""Verify a release section and print the SHA-256 of its extracted UTF-8 notes."""
import argparse
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
import sys


def release_notes(changelog, version):
    """Extract one dated release up to the next section or trailing version link definitions."""
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?", version):
        raise ValueError("Invalid release version format")
    lines = changelog.splitlines()
    label = re.escape(f"[{version}]")
    indices = [i for i, line in enumerate(lines) if re.match(rf"^ {{0,3}}##[ \t]+{label}", line)]
    if len(indices) != 1:
        raise ValueError(f"CHANGELOG.md must contain exactly one ## [{version}] section")
    start = indices[0]
    title = re.fullmatch(rf"## {label} - ([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})\s*", lines[start])
    if not title:
        raise ValueError(f"Use ## [{version}] - YYYY-MM-DD with the actual release date")
    date.fromisoformat(title[1])

    body = []
    for line in lines[start + 1:]:
        if re.match(r"^ {0,3}(?:##?(?:[ \t]|$)|\[(?:Unreleased|[0-9][^\]]*)\]:)", line):
            break
        body.append(line)
    notes = "\n".join(body).strip()
    visible = re.sub(r"<!--.*?-->", "", notes, flags=re.S)
    # Legacy links add empty anchors to headings. Only visible prose counts as a release note.
    visible = re.sub(r"""(?im)^[ \t]*<a\s+(?:name|id)=(?:"[^"\n]*"|'[^'\n]*')\s*>\s*</a>[ \t]*$""",
                     "", visible)
    if not re.sub(r"(?m)^ {0,3}#{3,6}[ \t].*$", "", visible).strip():
        raise ValueError("The release notes have no body")
    unformatted = re.sub(r"[*_`~]", "", notes)
    if (re.search(r"待发布|尚未发布", re.sub(r"\s", "", unformatted))
            or re.search(r"\b(?:pending\s+release|release\s+pending|not\s+yet\s+(?:released|published))\b",
                         unformatted, re.I)
            or re.search(r"^[ \t]*(?:(?:#{1,6}|[-+>])[ \t]+)?"
                         r"(?:(?:release status|status|发布状态|状态)[ \t]*[:：][ \t]*)?"
                         r"(?:draft(?: release notes)?|pending|unreleased|to be released|tbd|草稿|未发布|待定)"
                         r"(?:[.!。]?[ \t]*$|[:：])",
                         unformatted, re.I | re.M)):
        raise ValueError("Draft release marker found. Finalize the notes before publishing.")
    return notes + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--output", type=Path, help="Create a new notes file. Omit to validate without writing.")
    args = parser.parse_args(argv)
    try:
        notes = release_notes(Path("CHANGELOG.md").read_text(encoding="utf-8-sig"), args.version).encode("utf-8")
        if args.output:
            with args.output.open("xb") as stream:
                stream.write(notes)
    except (ValueError, OSError) as exc:
        print(f"Release notes check failed: {exc}", file=sys.stderr)
        return 1
    print(sha256(notes).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
