"""Build the public-domain BSB verse feature from the publisher's plain text file."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from urllib.request import Request, urlopen

from app import CORE_DEFAULT, EDGE_DEFAULT, HERE, Navigator, reference_book_name


SOURCE_URL = "https://bereanbible.com/bsb.txt"
SOURCE_CACHE = HERE / ".cache/bsb-source.txt"
FEATURE_PATH = HERE / "tf/1.0.0/bsbtext.tf"
REFERENCE = re.compile(r"^(.+?) (\d+):(\d+)$")


def source_text(path: Path, refresh: bool) -> str:
    if refresh or not path.is_file():
        request = Request(SOURCE_URL, headers={"User-Agent": "N1904-Passage-Navigator/1.0"})
        with urlopen(request, timeout=30) as response:
            data = response.read()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path.read_text(encoding="utf-8-sig")


def parse_verses(raw: str) -> dict[tuple[str, int, int], str]:
    verses = {}
    for line in raw.splitlines():
        reference, separator, text = line.partition("\t")
        match = REFERENCE.fullmatch(reference)
        if not separator or not match:
            continue
        book, chapter, verse = match.groups()
        value = " ".join(text.split())
        if value:
            key = (book, int(chapter), int(verse))
            if key in verses:
                raise ValueError(f"Duplicate BSB reference: {reference}")
            verses[key] = value
    if len(verses) < 30_000:
        raise ValueError(f"Only {len(verses)} BSB verses found; source file may be incomplete")
    return verses


def build_feature(navigator: Navigator, verses: dict, output: Path) -> list[str]:
    missing = []
    rows = []
    for node in navigator.verses:
        ref = navigator.ref(node)
        key = (reference_book_name(ref["book"]), ref["chapter"], ref["verse"])
        value = verses.get(key)
        if value:
            rows.append((node, value))
        else:
            missing.append(ref["label"])
    if len(rows) < 7_900:
        raise ValueError(f"Only {len(rows)} N1904 verses mapped to BSB; check reference conversion")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(
            "@node\n"
            "@author=Berean Bible Translation Committee\n"
            "@description=Berean Standard Bible verse text mapped to N1904 verse nodes\n"
            "@license=Public Domain\n"
            "@licenseUrl=https://berean.bible/terms.htm\n"
            "@source=https://bereanbible.com/bsb.txt\n"
            "@valueType=str\n"
            "@version=1.0.0\n\n"
        )
        for node, value in rows:
            stream.write(f"{node}\t{value}\n")
    return missing


def main():
    parser = argparse.ArgumentParser(description="Build public-domain BSB Text-Fabric verse feature")
    parser.add_argument("--refresh", action="store_true", help="Download the current official BSB text again")
    parser.add_argument("--core-dir", type=Path, default=CORE_DEFAULT)
    parser.add_argument("--edge-dir", type=Path, default=EDGE_DEFAULT)
    args = parser.parse_args()
    verses = parse_verses(source_text(SOURCE_CACHE, args.refresh))
    navigator = Navigator(args.core_dir, args.edge_dir, HERE / ".cache")
    missing = build_feature(navigator, verses, FEATURE_PATH)
    print(f"Wrote {FEATURE_PATH}: {len(navigator.verses) - len(missing)}/{len(navigator.verses)} N1904 verses")
    if missing:
        print("Unmapped references: " + ", ".join(missing))


if __name__ == "__main__":
    main()
