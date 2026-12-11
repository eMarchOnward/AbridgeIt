"""A summary as sections of blocks, whatever its kind: what the window draws, the voice reads and Export writes."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import recap
from .summary import author


@dataclass
class Block:
    kind: str               # "h" (the section's heading), "h3", "p", "li", "x" (an excerpt), "small" (not spoken)
    text: str = ""
    lead: str = ""          # bold words before the text
    href: str = ""          # where the lead links to
    x: dict | None = None
    say: str = ""           # spoken instead of the text
    links: list = field(default_factory=list)       # (label, where) after the text
    silent: bool = False    # not read aloud

    def spoken(self) -> str:
        return self.say or (f"{self.lead}. {self.text}" if self.lead else self.text)


@dataclass
class Section:
    title: str              # in the contents list
    anchor: str
    blocks: list[Block] = field(default_factory=list)
    level: int = 0          # indent in the contents list


def paragraphs(text: str) -> list[str]:
    import re
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]


def _body(parts: list[dict]) -> list[Block]:
    return [Block("p", p["p"]) if "p" in p else Block("x", p["x"]["text"], x=p["x"]) for p in parts]


def _terms(terms: list[dict] | None, concepts: list[dict], brief: bool = False, full: bool = True,
           text: str = "") -> list[Section]:
    """Key terms, and (in a glossary) People and places. In a brief, only those it mentions (an older list of
    terms: its core ones)."""
    from . import glossary
    if glossary.is_glossary(terms):
        rows = list(enumerate(terms))
        if brief:
            shown = {id(t) for t in glossary.for_text(terms, text)}
            rows = [(i, t) for i, t in rows if id(t) in shown]
    else:
        rows = [(i, t) for i, t in enumerate(terms or []) if t["core"] or not brief]
    words = [(i, t) for i, t in rows if t.get("kind", "term") == "term"]
    names = [(i, t) for i, t in rows if t.get("kind", "term") != "term"]
    out = []
    for title, anchor, group in (("Key terms", "terms", words), (glossary.NAMES_TITLE, "names", names)):
        if not group:
            continue
        sec = Section(title, anchor, [Block("h", title, silent=True)])
        for i, t in group:
            links = []
            n = t.get("concept")
            if n and n <= len(concepts):
                links.append((f"{n}. {concepts[n - 1]['title']}", f"#c{n}" if not brief else f"full:c{n}" if full else "full:"))
            if t.get("at") and not brief:
                links.append(("In the book", f"term:{i}"))
            what = t["def"] + (" (Not from the book.)" if t.get("outside") else "")
            sec.blocks.append(Block("p", what, lead=t["name"], links=links, silent=True))
        out.append(sec)
    return out


def ideas(s: dict, terms: list[dict] | None = None) -> list[Section]:
    """A nonfiction summary."""
    over = Section("Overview", "top", [Block("h", "Overview"), *(Block("p", p) for p in paragraphs(s["thesis"])),
                                       Block("h3", "Main takeaways"), *(Block("li", t) for t in s["takeaways"]),
                                       Block("h3", "Key concepts")])
    over.blocks += [Block("p", c["line"], lead=f"{n}. {c['title']}", href=f"#c{n}")
                    for n, c in enumerate(s["concepts"], 1)]
    out = [over]
    for n, c in enumerate(s["concepts"], 1):
        head = f"{n}. {c['title']}"
        out.append(Section(head, f"c{n}", [Block("h", head, say=f"Concept {head}"), *_body(c["body"]),
                                           Block("small", "From: " + "; ".join(c.get("chapters", [])))]))
    out.append(Section("How the ideas fit together", "fit", [
        Block("h", "How the ideas fit together"), *(Block("p", p) for p in paragraphs(s["connections"]))]))
    out += _terms(terms, s["concepts"])
    out.append(Section("Chapter by chapter", "chapters", [
        Block("h", "Chapter by chapter"), *(Block("p", c["gist"], lead=c["title"]) for c in s["chapters"])]))
    return out


def brief(b: dict, full: bool, terms: list[dict] | None = None) -> list[Section]:
    """The brief version of a nonfiction summary; its concepts link to the full one's, if there is one."""
    out = [Section("In brief", "top", [Block("h", "In brief"), *(Block("p", p) for p in paragraphs(b["thesis"]))])]
    if b["x"]:
        out[0].blocks.append(Block("x", b["x"]["text"], x=b["x"]))
    out.append(Section("Main takeaways", "takeaways", [Block("h", "Main takeaways"),
                                                       *(Block("li", t) for t in b["takeaways"])]))
    sec = Section("Key concepts", "concepts", [Block("h", "Key concepts")])
    for n, c in enumerate(b["concepts"], 1):
        sec.blocks.append(Block("p", c["p"], lead=f"{n}. {c['title']}", href=f"full:c{n}" if full else "full:"))
    out.append(sec)
    said = " ".join([b["thesis"], *b["takeaways"], *(c["p"] for c in b["concepts"]), *b["do"]])
    out += _terms(terms, b["concepts"], True, full, said)
    if b["do"]:
        out.append(Section("What to do", "do", [Block("h", "What to do"), *(Block("li", t) for t in b["do"])]))
    return out


def _main_people(people: list[dict], n: int = 8) -> list[Block]:
    return [Block("p", c["who"], lead=c["name"]) for c in people[:n]]


def story_brief(s: dict, n: int) -> list[Section]:
    """The story up to the end of part n, in short: made of what the recap already has."""
    if n <= 0:
        return story(s, n)
    parts, st = s["parts"][:n], recap.state(s["parts"], n)
    out = [Section("Where things stand", "top", [Block("h", "Where things stand"),
                                                 *(Block("p", p) for p in parts[-1]["so_far"])]),
           Section("What happened", "happened", [Block("h", "What happened"),
                                                 *(Block("p", p["line"], lead=part_title(p)) for p in parts)])]
    people = sorted(st["characters"].values(), key=lambda e: (-e["times"], e["since"]))
    out.append(Section("Main people", "people", [Block("h", "Main people"), *_main_people(people)]))
    live = [t for t in st["threads"].values() if t["status"] == "open"]
    live = sorted(live, key=lambda t: -t["at"])[:10]                    # the ones most lately in play
    if live:
        out.append(Section("Open threads", "threads", [Block("h", "Open threads"), *(Block("li", t["text"]) for t in live)]))
    return out


def whole_brief(s: dict) -> list[Section]:
    w = s["whole"]
    out = [Section("How things stand at the end", "top", [Block("h", "How things stand at the end"),
                                                          *(Block("p", p) for p in w["stands"])]),
           Section("Main people", "people", [Block("h", "Main people"), *_main_people(
               [{"name": c["name"], "who": c["who"] + (f" *At the end:* {c['end']}" if c["end"] else "")}
                for c in w["characters"]])])]
    if w["open"]:
        out.append(Section("Left open", "threads", [Block("h", "Left open"), *(Block("li", t) for t in w["open"])]))
    return out


def part_title(p: dict) -> str:
    at = p["place"]
    return p["title"] + (f" · part {at['k']} of {at['of']}" if at["of"] > 1 else "")


def story(s: dict, n: int) -> list[Section]:
    """A novel's story up to the end of part n, and nothing after it."""
    if n <= 0:
        return [Section("Story so far", "top", [
            Block("h", "Story so far"), Block("p", "Nothing to recap yet. When you've read further, set your place with "
                                                  "the button above.")])]
    parts, st = s["parts"][:n], recap.state(s["parts"], n)
    out = [Section("Where things stand", "top", [Block("h", "Where things stand"),
                                                 *(Block("p", p) for p in parts[-1]["so_far"])])]
    people = sorted(st["characters"].values(), key=lambda e: (-e["times"], e["since"]))
    sec = Section("People", "people", [Block("h", "People")])
    for e in people:
        also = f" (also {', '.join(e['aliases'])})" if e.get("aliases") else ""
        bits = [e["who"]]
        if e.get("knows"):
            bits.append(f"*Knows or plans:* {e['knows']}")
        if e.get("last"):
            bits.append(f"*Last seen* ({part_title(parts[e['at'] - 1])}): {e['last']}")
        for m in st["same"]:
            if e["id"] in (m["a"], m["b"]):
                other = st["characters"].get(m["b"] if m["a"] == e["id"] else m["a"])
                if other:
                    bits.append(f"*The same as {other['name']}:* {m['how']}")
        sec.blocks.append(Block("p", " ".join(b if b.endswith((".", "!", "?")) else b + "." for b in bits),
                                lead=e["name"] + also))
    out.append(sec)
    threads = list(st["threads"].values())
    live, over = ([t for t in threads if t["status"] == k] for k in ("open", "settled"))
    if threads:
        sec = Section("Open threads", "threads", [Block("h", "Open threads"), *(Block("li", t["text"]) for t in live)])
        if over:
            sec.blocks += [Block("h3", "Settled"),
                           *(Block("li", t["text"] + (f" *{t['note']}*" if t.get("note") else "")) for t in over)]
        out.append(sec)
    if st["terms"]:
        out.append(Section("Places and terms", "terms", [
            Block("h", "Places and terms"),
            *(Block("p", t["what"], lead=t["name"]) for t in sorted(st["terms"].values(), key=lambda t: t["name"].lower()))]))
    for i, p in enumerate(parts):
        head = part_title(p)
        sec = Section(head, f"p{p['n']}", [Block("h", head), *(Block("p", x) for x in p["recap"])])
        if p["x"]:
            sec.blocks.append(Block("x", p["x"]["text"], x=p["x"]))
        out.append(sec)
    return out


def whole(s: dict) -> list[Section]:
    """A novel's whole-book recap, with the ending."""
    w = s["whole"]
    out = [Section("How things stand at the end", "top", [Block("h", "How things stand at the end"),
                                                          *(Block("p", p) for p in w["stands"])])]
    for n, a in enumerate(w["arcs"], 1):
        out.append(Section(a["title"], f"a{n}", [Block("h", a["title"]), *_body(a["body"])]))
    out.append(Section("People", "people", [Block("h", "People"), *(
        Block("p", c["who"] + (f" *At the end:* {c['end']}" if c["end"] else ""), lead=c["name"]) for c in w["characters"])]))
    if w["world"]:
        out.append(Section("Places and terms", "terms", [
            Block("h", "Places and terms"), *(Block("p", c["what"], lead=c["name"]) for c in w["world"])]))
    if w["open"] or w["settled"]:
        sec = Section("Loose threads", "threads", [Block("h", "Loose threads"), *(Block("li", t) for t in w["open"])])
        if w["settled"]:
            sec.blocks += [Block("h3", "Settled"), *(Block("li", t) for t in w["settled"])]
        out.append(sec)
    return out


def markdown(book, doc: list[Section], title: str) -> str:
    out = [f"# {book.display_title}: {title}", f"*{author(book)}*" if author(book) else ""]
    for sec in doc:
        for b in sec.blocks:
            if b.kind in ("h", "h3"):
                out.append(f"{'##' if b.kind == 'h' else '###'} {b.text}")
            elif b.kind == "x":
                quote = "\n>\n".join("> " + x for x in b.text.split("\n\n"))
                out.append(f"{quote}\n>\n> — *{b.x['title']}*")
            elif b.kind != "small":
                out.append(("- " if b.kind == "li" else "") + (f"**{b.lead}.** " if b.lead else "") + b.text)
    return "\n\n".join(x for x in out if x) + "\n"
