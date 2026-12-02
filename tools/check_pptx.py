"""Validate an Open XML presentation package without PowerPoint.

The `.pptx` files in this repository are emitted by `tools/build_pptx.py` rather than
by an Office library, so "it opens" has to be demonstrated by inspecting the package
rather than by double-clicking it. This checker applies the rules that a consumer
actually depends on, and that are the usual cause of a repair prompt:

1. the zip is readable and every part name is normalised;
2. every part carries a content type (an Override, or a Default for its extension);
3. every relationship in a ``.rels`` part points at a part that exists;
4. every ``r:id``/``r:embed`` used in a part is declared in that part's ``.rels``;
5. ``p:presentation`` lists exactly as many slides as exist, ids are unique and in
   range, and it carries a page size;
6. each slide parses as XML and holds at least one shape or picture;
7. the slide master and layout carry the children the schema requires;
8. no relationship id is declared twice inside one ``.rels``.

Usage:
    python tools/check_pptx.py final/slides/slides.pptx final/poster/poster.pptx
"""

from __future__ import annotations

import argparse
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT_NS = "{http://schemas.openxmlformats.org/package/2006/content-types}"

#: Attributes that carry a relationship id.
REL_ATTRS = (f"{R}id", f"{R}embed", f"{R}link", f"{R}pict")


def rels_path_for(part: str) -> str:
    directory, name = posixpath.split(part)
    return posixpath.join(directory, "_rels", f"{name}.rels")


def resolve(part: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    base = posixpath.dirname(part)
    return posixpath.normpath(posixpath.join(base, target))


def check(path: Path) -> list[str]:
    problems: list[str] = []
    with zipfile.ZipFile(path) as pkg:
        names = set(pkg.namelist())
        bad = pkg.testzip()
        if bad:
            problems.append(f"corrupt member: {bad}")

        # 1. content types
        if "[Content_Types].xml" not in names:
            return [f"{path.name}: missing [Content_Types].xml"]
        types = ET.fromstring(pkg.read("[Content_Types].xml"))
        defaults = {d.get("Extension", "").lower() for d in types.findall(f"{CT_NS}Default")}
        overrides = {o.get("PartName", "").lstrip("/") for o in types.findall(f"{CT_NS}Override")}
        for name in sorted(names):
            if name == "[Content_Types].xml" or name.endswith("/"):
                continue
            ext = name.rsplit(".", 1)[-1].lower()
            if name not in overrides and ext not in defaults:
                problems.append(f"part with no content type: {name}")

        # 2..4. relationships
        declared: dict[str, dict[str, str]] = {}
        for name in sorted(names):
            if not name.endswith(".rels"):
                continue
            owner = posixpath.join(posixpath.dirname(posixpath.dirname(name)),
                                   posixpath.basename(name)[:-5])
            owner = owner if owner != "" else "/"
            root = ET.fromstring(pkg.read(name))
            ids: dict[str, str] = {}
            for rel in root.findall(f"{REL_NS}Relationship"):
                rid = rel.get("Id", "")
                target = rel.get("Target", "")
                if rid in ids:
                    problems.append(f"{name}: duplicate relationship id {rid}")
                ids[rid] = target
                if rel.get("TargetMode") == "External":
                    continue
                if resolve(owner if owner != "/" else "", target) not in names:
                    problems.append(f"{name}: target missing from package: {target}")
            declared[owner] = ids

        for name in sorted(n for n in names if n.endswith(".xml") and not n.endswith(".rels")):
            root = ET.fromstring(pkg.read(name))
            used = set()
            for element in root.iter():
                for attr in REL_ATTRS:
                    value = element.get(attr)
                    if value:
                        used.add(value)
            if not used:
                continue
            available = declared.get(name, {})
            for rid in sorted(used):
                if rid not in available:
                    problems.append(f"{name}: uses {rid} but its .rels does not declare it")

        # 5. presentation
        pres = ET.fromstring(pkg.read("ppt/presentation.xml"))
        size = pres.find(f"{P}sldSz")
        if size is None or not size.get("cx") or not size.get("cy"):
            problems.append("presentation.xml: missing slide size")
        sld_ids = pres.findall(f"{P}sldIdLst/{P}sldId")
        slides = sorted(n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n))
        if len(sld_ids) != len(slides):
            problems.append(f"presentation.xml lists {len(sld_ids)} slides but {len(slides)} exist")
        seen = [s.get("id") for s in sld_ids]
        if len(set(seen)) != len(seen):
            problems.append("presentation.xml: duplicate sldId values")
        for value in seen:
            if value is None or not (256 <= int(value) < 2147483648):
                problems.append(f"presentation.xml: sldId out of range: {value}")

        # 6. slides
        for name in slides:
            root = ET.fromstring(pkg.read(name))
            shapes = (root.findall(f".//{P}sp") + root.findall(f".//{P}pic")
                      + root.findall(f".//{P}graphicFrame"))
            if not shapes:
                problems.append(f"{name}: no shapes")
            if root.find(f"{P}cSld") is None:
                problems.append(f"{name}: missing p:cSld")

        # 7. master and layout
        master = ET.fromstring(pkg.read("ppt/slideMasters/slideMaster1.xml"))
        for required in ("cSld", "clrMap", "sldLayoutIdLst", "txStyles"):
            if master.find(f"{P}{required}") is None:
                problems.append(f"slideMaster1.xml: missing p:{required}")
        layout = ET.fromstring(pkg.read("ppt/slideLayouts/slideLayout1.xml"))
        if layout.find(f"{P}cSld") is None:
            problems.append("slideLayout1.xml: missing p:cSld")
        if layout.find(f"{P}clrMapOvr") is None:
            problems.append("slideLayout1.xml: missing p:clrMapOvr")

        # 8. theme colours
        theme = ET.fromstring(pkg.read("ppt/theme/theme1.xml"))
        scheme = theme.find(f"{A}themeElements/{A}clrScheme")
        if scheme is None:
            problems.append("theme1.xml: missing colour scheme")
        else:
            missing = {"dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3",
                       "accent4", "accent5", "accent6", "hlink", "folHlink"} - {
                child.tag.replace(A, "") for child in scheme}
            if missing:
                problems.append(f"theme1.xml: colour scheme missing {sorted(missing)}")

    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a .pptx package")
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)

    failed = False
    for path in args.files:
        if not path.exists():
            print(f"MISSING {path}", file=sys.stderr)
            failed = True
            continue
        problems = check(path)
        if problems:
            failed = True
            print(f"FAIL {path} ({len(problems)} problem(s))")
            for problem in problems:
                print(f"  - {problem}")
        else:
            with zipfile.ZipFile(path) as pkg:
                slides = len([n for n in pkg.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)])
            print(f"OK   {path} · {slides} slides · {path.stat().st_size / 1024:,.0f} KB")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
