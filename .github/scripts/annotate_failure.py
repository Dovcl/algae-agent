"""Print the end of a failed CI log as GitHub error annotations.

Job logs need a signed-in GitHub account, while annotations of this public
repository are readable without one, so the cause of a failure stays visible
to maintainers who only have the public API.
Usage: annotate_failure.py LOG TITLE
"""
from pathlib import Path
import sys

MAX_LINES = 240
CHUNK = 3800
MAX_ANNOTATIONS = 9  # GitHub keeps 10 error annotations per step; leave one for the exit code.


def read(path: str) -> str:
    data = Path(path).read_bytes()
    for bom, encoding in ((b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"), (b"\xef\xbb\xbf", "utf-8-sig")):
        if data.startswith(bom):
            return data.decode(encoding, errors="replace")
    return data.decode("utf-8", errors="replace")


def escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    return escape_data(text).replace(":", "%3A").replace(",", "%2C")


def main() -> int:
    # Windows runners pipe stdout in the ANSI code page; logs hold Korean text.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    path, title = sys.argv[1], sys.argv[2]
    try:
        lines = read(path).splitlines()[-MAX_LINES:]
    except OSError as exc:
        lines = [f"Could not read {path}: {exc}"]
    chunks, current = [], ""
    for line in lines:
        line = line[:500]
        if current and len(current) + len(line) + 1 > CHUNK:
            chunks.append(current)
            current = ""
        current += line + "\n"
    chunks.append(current)
    chunks = chunks[-MAX_ANNOTATIONS:]
    for number, chunk in enumerate(chunks, 1):
        name = escape_property(f"{title} ({number}/{len(chunks)})")
        print(f"::error title={name}::{escape_data(chunk)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
