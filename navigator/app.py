"""Local N1904 passage navigator. Run: python navigator/app.py."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import threading
import time
from collections import defaultdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from tf.fabric import Fabric


HERE = Path(__file__).resolve().parent
CORE_DEFAULT = Path.home() / "text-fabric-data/github/CenterBLC/N1904/tf/1.0.0"
EDGE_DEFAULT = HERE.parent.parent / "tf-idf-extention-edge-features/notebooks/tf/1.0.0"
NET_API = "https://labs.bible.org/api/"
BSB_FEATURE = HERE / "tf/1.0.0/bsbtext.tf"
CORE_FILES = ("otype", "oslots", "otext", "book", "chapter", "verse", "text", "trailer", "gloss", "lemma",
              "before", "after", "lemmatranslit", "translit", "unaccent")
VERSE_EDGES = ("simlex", "rarelemma", "sharedphrase", "simdomain", "simwindow", "bestcross", "clausepar")
EDGE_LABELS = {
    "simlex": ("Shared vocabulary", "Similar verse lemma TF-IDF vectors"),
    "rarelemma": ("Rare lemmas", "Shared uncommon Greek lemmas"),
    "sharedphrase": ("Shared phrases", "Shared ordered lemma sequences"),
    "simdomain": ("Meaning domains", "Similar Louw-Nida semantic domains"),
    "simwindow": ("Five-verse passages", "Similar five-verse windows; links mark the first verse"),
    "bestcross": ("Best cross-book link", "Strongest verse in another book"),
    "clausepar": ("Clause parallels", "Clauses with the same verb and a shared subject or object"),
}


def stage_files(core: Path, edges: Path, cache: Path) -> list[str]:
    """Copy the small set of needed features to a writable TF location."""
    if not core.is_dir():
        raise FileNotFoundError(f"N1904 corpus not found: {core}")
    if not edges.is_dir():
        raise FileNotFoundError(f"Edge feature directory not found: {edges}")
    missing = [name for name in CORE_FILES if not (core / f"{name}.tf").is_file()]
    if missing:
        raise FileNotFoundError(f"N1904 corpus is missing: {', '.join(missing)}")
    cache.mkdir(parents=True, exist_ok=True)
    available = [name for name in VERSE_EDGES + ("simbook",) if (edges / f"{name}.tf").is_file()]
    if not available:
        raise FileNotFoundError(f"No related-passage edge features found in {edges}")
    for name in CORE_FILES + tuple(available):
        source = (core if name in CORE_FILES else edges) / f"{name}.tf"
        target = cache / source.name
        if not target.exists() or source.stat().st_size != target.stat().st_size or source.stat().st_mtime_ns != target.stat().st_mtime_ns:
            shutil.copy2(source, target)
    if BSB_FEATURE.is_file():
        target = cache / BSB_FEATURE.name
        if not target.exists() or BSB_FEATURE.stat().st_size != target.stat().st_size or BSB_FEATURE.stat().st_mtime_ns != target.stat().st_mtime_ns:
            shutil.copy2(BSB_FEATURE, target)
    return available


def net_book_name(book: str) -> str:
    for prefix, number in (("III_", "3 "), ("II_", "2 "), ("I_", "1 ")):
        if book.startswith(prefix):
            return number + book[len(prefix):].replace("_", " ")
    return book.replace("_", " ")


class NetBible:
    """Fetch NET verse text by chapter and cache it outside the repository index."""

    def __init__(self, cache: Path):
        self.cache = cache / "net-chapters"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.memory = {}
        self.lock = threading.RLock()

    def chapter(self, book: str, chapter: int) -> dict[int, str]:
        key = (book, chapter)
        with self.lock:
            if key in self.memory:
                return self.memory[key]
            path = self.cache / f"{book}-{chapter}.json"
            if path.is_file():
                rows = json.loads(path.read_text(encoding="utf-8"))
            else:
                passage = f"{net_book_name(book)} {chapter}"
                url = NET_API + "?" + urlencode({"passage": passage, "type": "json", "formatting": "plain"})
                request = Request(url, headers={"Accept": "application/json", "User-Agent": "N1904-Passage-Navigator/1.0"})
                with urlopen(request, timeout=8) as response:
                    rows = json.load(response)
                if not isinstance(rows, list):
                    raise ValueError(f"Unexpected NET API response for {passage}")
                temporary = path.with_suffix(".tmp")
                temporary.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                temporary.replace(path)
            verses = {}
            for row in rows:
                try:
                    if int(row["chapter"]) == chapter:
                        verse = int(row["verse"])
                        text = " ".join(str(row["text"]).split())
                        if text:
                            verses[verse] = text
                except (KeyError, TypeError, ValueError):
                    continue
            self.memory[key] = verses
            return verses

    def verse(self, book: str, chapter: int, verse: int) -> str | None:
        return self.chapter(book, chapter).get(verse)


class Navigator:
    def __init__(self, core: Path, edges: Path, cache: Path):
        self.available = stage_files(core, edges, cache)
        self.net = NetBible(cache)
        self.net_feature = (cache / "nettext.tf").is_file()
        self.bsb_feature = (cache / "bsbtext.tf").is_file()
        tf = Fabric(locations=str(cache), silent="deep")
        names = " ".join(CORE_FILES + tuple(self.available) + (("nettext",) if self.net_feature else ())
                         + (("bsbtext",) if self.bsb_feature else ()))
        self.api = tf.load(names, silent="deep")
        if not self.api:
            raise RuntimeError("Text-Fabric could not load the N1904 corpus")
        self.F, self.L, self.T, self.E = self.api.F, self.api.L, self.api.T, self.api.E
        self.verses = tuple(self.F.otype.s("verse"))
        self.verse_position = {v: i for i, v in enumerate(self.verses)}
        self.books = []
        self.book_nodes = {}
        self.first_verse = {}
        for book_node in self.F.otype.s("book"):
            book = self.F.book.v(book_node) or self.T.sectionFromNode(book_node)[0]
            self.books.append(book)
            self.book_nodes[book] = book_node
        for v in self.verses:
            book = self.T.sectionFromNode(v)[0]
            self.first_verse.setdefault(book, v)

    def ref(self, node: int) -> dict:
        book, chapter, verse = self.T.sectionFromNode(node)[:3]
        return {"node": int(node), "book": str(book), "chapter": int(chapter), "verse": int(verse), "label": f"{str(book).replace('_', ' ')} {chapter}:{verse}"}

    def resolve(self, query: dict) -> int:
        if "node" in query:
            node = int(query["node"][0])
            if node not in self.verse_position:
                raise ValueError("Unknown verse node")
            return node
        book = query.get("book", ["Matthew"])[0].replace(" ", "_")
        if book not in self.book_nodes:
            raise ValueError("Unknown book")
        chapter = int(query.get("chapter", ["3"])[0])
        verse = int(query.get("verse", ["3"])[0])
        node = self.T.nodeFromSection((book, chapter, verse))
        if node not in self.verse_position:
            raise ValueError("Verse not found")
        return node

    def tokens(self, node: int) -> list[dict]:
        result = []
        for word in self.L.d(node, "word"):
            greek = self.F.text.v(word) or ""
            result.append({
                "greek": greek,
                "gloss": self.F.gloss.v(word) or "",
                "lemma": self.F.lemma.v(word) or "",
                "trailer": self.F.trailer.v(word) or " ",
            })
        return result

    def passage(self, node: int, span: int = 1) -> dict:
        reference = self.ref(node)
        start = self.verse_position[node]
        entries = []
        for other in self.verses[start:start + span]:
            other_ref = self.ref(other)
            if other_ref["book"] != reference["book"]:
                break
            tokens = self.tokens(other)
            entries.append({"ref": other_ref, "tokens": tokens,
                            "greek": "".join(t["greek"] + t["trailer"] for t in tokens).strip(),
                            "gloss": " ".join(t["gloss"] for t in tokens if t["gloss"])})
        return {"ref": reference, "entries": entries}

    def verse(self, node: int, span: int = 1, english: str = "bsb") -> dict:
        if english not in ("bsb", "net"):
            raise ValueError("English edition must be bsb or net")
        payload = self.passage(node, span)
        for entry in payload["entries"]:
            reference = entry["ref"]
            if english == "bsb":
                value = self.F.bsbtext.v(reference["node"]) if self.bsb_feature else None
                entry["english"] = {"edition": "BSB", "text": value,
                                    "error": None if value else "No BSB text for this verse"}
            else:
                try:
                    value = (self.F.nettext.v(reference["node"]) if self.net_feature else None) or self.net.verse(
                        reference["book"], reference["chapter"], reference["verse"])
                    entry["english"] = {"edition": "NET", "text": value,
                                        "error": None if value else "No NET text for this verse"}
                except (OSError, URLError, ValueError, json.JSONDecodeError) as error:
                    entry["english"] = {"edition": "NET", "text": None, "error": f"NET text unavailable: {error}"}
        pos = self.verse_position[node]
        payload["previous"] = self.ref(self.verses[pos - 1]) if pos else None
        payload["next"] = self.ref(self.verses[pos + 1]) if pos + 1 < len(self.verses) else None
        return payload

    def _clause_links(self, verse: int) -> dict[int, int]:
        links = {}
        clauses = set()
        for word in self.L.d(verse, "word"):
            clauses.update(self.L.u(word, "clause"))
        for clause in clauses:
            for other_clause, score in self.E.clausepar.b(clause):
                words = self.L.d(other_clause, "word")
                if not words:
                    continue
                target_ref = self.T.sectionFromNode(words[0])
                target = self.T.nodeFromSection(target_ref[:3])
                if target and target != verse:
                    links[target] = max(links.get(target, 0), score)
        return links

    def related(self, node: int, selected: list[str], mode: str, weights: dict[str, float], limit: int) -> dict:
        selected = [name for name in selected if name in self.available and name in VERSE_EDGES]
        if not selected:
            raise ValueError("Select at least one available verse feature")
        if mode not in ("any", "all"):
            raise ValueError("Mode must be any or all")
        values = defaultdict(dict)
        maxima = {}
        for name in selected:
            if name == "clausepar":
                links = self._clause_links(node)
            else:
                links = {}
                for other, raw in getattr(self.E, name).b(node):
                    if other != node and other in self.verse_position:
                        links[other] = max(links.get(other, 0), raw)
            maxima[name] = max(links.values(), default=0)
            for other, raw in links.items():
                values[other][name] = raw
        total_weight = sum(weights.get(name, 1.0) for name in selected)
        if total_weight <= 0:
            raise ValueError("At least one weight must be above zero")
        source_lemmas = {t["lemma"] for t in self.tokens(node) if t["lemma"]}
        results = []
        for other, raw_values in values.items():
            if mode == "all" and len(raw_values) != len(selected):
                continue
            score = sum(weights.get(name, 1.0) * (raw_values.get(name, 0) / maxima[name] if maxima[name] else 0) for name in selected) / total_weight
            target = self.passage(other)
            target_lemmas = {t["lemma"] for t in target["entries"][0]["tokens"] if t["lemma"]}
            results.append({"ref": target["ref"], "greek": target["entries"][0]["greek"],
                            "gloss": target["entries"][0]["gloss"],
                            "bsb": self.F.bsbtext.v(other) if self.bsb_feature else None,
                            "score": round(score, 4),
                            "values": raw_values, "sharedLemmas": sorted(source_lemmas & target_lemmas)})
        results.sort(key=lambda r: (-r["score"], -len(r["values"]), self.verse_position[r["ref"]["node"]]))
        return {"total": len(results), "results": results[:limit], "maxima": maxima, "selected": selected, "mode": mode}

    def book_links(self, book: str) -> list[dict]:
        if "simbook" not in self.available:
            return []
        if book not in self.book_nodes:
            raise ValueError("Unknown book")
        links = []
        for target, raw in self.E.simbook.b(self.book_nodes[book]):
            target_book = self.F.book.v(target) or self.T.sectionFromNode(target)[0]
            first = self.first_verse.get(target_book)
            if first:
                links.append({"book": target_book, "ref": self.ref(first), "score": raw / 1_000_000})
        return sorted(links, key=lambda x: -x["score"])

    def metadata(self) -> dict:
        return {"books": self.books, "englishEditions": ["bsb", "net"], "verseFeatures": [
            {"name": name, "label": EDGE_LABELS[name][0], "description": EDGE_LABELS[name][1]}
            for name in VERSE_EDGES if name in self.available], "bookLinks": "simbook" in self.available}

    def build_net_feature(self, output: Path, delay: float = 0.1) -> tuple[int, list[str]]:
        """Materialize a local-only verse node feature from the official NET API."""
        chapters = defaultdict(list)
        for node in self.verses:
            ref = self.ref(node)
            chapters[(ref["book"], ref["chapter"])].append((node, ref["verse"]))
        mapped = {}
        missing = []
        for index, ((book, chapter), verses) in enumerate(chapters.items(), 1):
            texts = self.net.chapter(book, chapter)
            for node, verse in verses:
                if verse in texts:
                    mapped[node] = texts[verse]
                else:
                    missing.append(f"{net_book_name(book)} {chapter}:{verse}")
            print(f"NET {index}/{len(chapters)}: {net_book_name(book)} {chapter} ({len(texts)} API verses)", flush=True)
            if delay:
                time.sleep(delay)
        header = (
            "@node\n@author=Biblical Studies Press, L.L.C.\n"
            "@description=NET Bible verse text mapped to N1904 verse nodes; local personal-use feature\n"
            "@license=NET Bible copyright; see https://netbible.com/copyright/\n"
            "@source=https://labs.bible.org/api/\n@valueType=str\n@version=1.0.0\n\n"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(header)
            for node, value in sorted(mapped.items()):
                stream.write(f"{node}\t{value.replace(chr(9), ' ').replace(chr(10), ' ')}\n")
        temporary.replace(output)
        return len(mapped), missing


def handler_for(navigator: Navigator):
    class Handler(BaseHTTPRequestHandler):
        def send_json(self, payload, status=HTTPStatus.OK):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/":
                data = (HERE / "index.html").read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if parsed.path != "/api/meta" and not parsed.path.startswith("/api/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            query = parse_qs(parsed.query)
            try:
                if parsed.path == "/api/meta":
                    payload = navigator.metadata()
                elif parsed.path == "/api/verse":
                    payload = navigator.verse(navigator.resolve(query), min(max(int(query.get("span", ["1"])[0]), 1), 5),
                                              query.get("english", ["bsb"])[0])
                elif parsed.path == "/api/related":
                    node = navigator.resolve(query)
                    selected = query.get("features", ["simlex"])[0].split(",")
                    weights = {}
                    for item in query.get("weights", [""])[0].split(","):
                        if ":" in item:
                            name, value = item.split(":", 1)
                            weights[name] = min(max(float(value), 0), 5)
                    payload = navigator.related(node, selected, query.get("mode", ["any"])[0], weights,
                                                min(max(int(query.get("limit", ["20"])[0]), 1), 100))
                elif parsed.path == "/api/books":
                    book = query.get("book", ["Matthew"])[0]
                    payload = {"links": navigator.book_links(book)}
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self.send_json(payload)
            except (ValueError, TypeError) as error:
                self.send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Explore N1904 related-passage edges")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--build-net-feature", action="store_true", help="Generate local .cache/nettext.tf from the NET API")
    args = parser.parse_args()
    core = Path(os.environ.get("N1904_TF_DIR", CORE_DEFAULT)).expanduser()
    edges = Path(os.environ.get("N1904_EDGE_DIR", EDGE_DEFAULT)).expanduser()
    navigator = Navigator(core, edges, HERE / ".cache")
    if args.build_net_feature:
        count, missing = navigator.build_net_feature(HERE / ".cache/nettext.tf")
        print(f"Wrote NET text for {count}/{len(navigator.verses)} N1904 verses to navigator/.cache/nettext.tf")
        if missing:
            print("Unmapped references: " + ", ".join(missing))
        return
    print(f"Loaded {len(navigator.verses)} verses; features: {', '.join(navigator.available)}")
    print(f"Open http://{args.host}:{args.port}")
    with ThreadingHTTPServer((args.host, args.port), handler_for(navigator)) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
