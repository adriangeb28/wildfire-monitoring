"""Build an editable .pptx from the authored SVG pages, without any third-party library.

Why this exists
---------------
The decks were authored as SVG pages and compiled to PDF. The native `.pptx` writer in
this environment is a mismatched binding, so this tool emits the Open XML package
directly from the same SVG sources: one slide per page, each `<rect>`, `<text>`,
`<line>` and `<image>` becoming a real, selectable, editable shape rather than a
rendering inside a picture. That keeps the deck editable in PowerPoint, which a
picture-per-slide export would not.

What it supports
----------------
The subset of SVG these pages actually use: ``rect`` (with ``rx``), ``text`` (with
``font-family``, ``font-size``, ``font-weight``, ``fill``, ``text-anchor``), ``line``
and ``image`` with a workspace-relative ``href``. Text is emitted with ``wrap="none"``
and zero insets, so PowerPoint lays the line out from the box origin exactly as the
browser did instead of re-wrapping it inside an estimated width.

Usage
-----
    python tools/build_pptx.py --svg final/build/page-*.svg --out final/slides/slides.pptx
    python tools/build_pptx.py --svg final/build/poster.svg --out final/poster/poster.pptx \\
        --scale 0.5

``--scale 0.5`` halves the geometry: a 150 cm poster exceeds PowerPoint's 56-inch
slide limit, so the editable deck is authored at 50 x 75 cm and printed at 200 %.
"""

from __future__ import annotations

import argparse
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

SVG = "{http://www.w3.org/2000/svg}"

#: English Metric Units per SVG pixel at 96 dpi.
EMU_PER_PX = 9525


# ---------------------------------------------------------------------------
# Minimal package parts
# ---------------------------------------------------------------------------
CONTENT_TYPES_HEAD = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Default Extension="jpeg" ContentType="image/jpeg"/>
<Default Extension="jpg" ContentType="image/jpeg"/>
<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>
<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>
<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>
"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>
"""

NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')

EMPTY_TREE = """<p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
</p:spTree>"""

CLR_MAP = ('<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" '
           'accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
           'accent6="accent6" hlink="hlink" folHlink="folHlink"/>')

THEME = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Wildfire">
<a:themeElements>
<a:clrScheme name="Wildfire">
<a:dk1><a:srgbClr val="1F2937"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>
<a:dk2><a:srgbClr val="6C757D"/></a:dk2><a:lt2><a:srgbClr val="F4F6F9"/></a:lt2>
<a:accent1><a:srgbClr val="0072B2"/></a:accent1><a:accent2><a:srgbClr val="E69F00"/></a:accent2>
<a:accent3><a:srgbClr val="009E73"/></a:accent3><a:accent4><a:srgbClr val="D55E00"/></a:accent4>
<a:accent5><a:srgbClr val="56B4E9"/></a:accent5><a:accent6><a:srgbClr val="CC79A7"/></a:accent6>
<a:hlink><a:srgbClr val="0072B2"/></a:hlink><a:folHlink><a:srgbClr val="CC79A7"/></a:folHlink>
</a:clrScheme>
<a:fontScheme name="Wildfire">
<a:majorFont><a:latin typeface="Segoe UI"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>
<a:minorFont><a:latin typeface="Segoe UI"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>
</a:fontScheme>
<a:fmtScheme name="Wildfire">
<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>
<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>
<a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>
<a:ln w="28575"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>
<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>
<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>
</a:fmtScheme>
</a:themeElements>
</a:theme>
"""


def slide_master() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster {NS}>
<p:cSld>{EMPTY_TREE}</p:cSld>
{CLR_MAP}
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles>
</p:sldMaster>
"""


MASTER_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>
</Relationships>
"""


def slide_layout() -> str:
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout {NS} type="blank" preserve="1">
<p:cSld name="Blank">{EMPTY_TREE}</p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>
"""


LAYOUT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>
</Relationships>
"""


def presentation_xml(width: int, height: int, slide_count: int) -> str:
    ids = "\n".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 2}"/>' for i in range(slide_count))
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation {NS} saveSubsetFonts="1">
<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>
<p:sldIdLst>{ids}</p:sldIdLst>
<p:sldSz cx="{width}" cy="{height}"/>
<p:notesSz cx="6858000" cy="9144000"/>
</p:presentation>
"""


def presentation_rels(slide_count: int) -> str:
    rels = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>']
    for i in range(slide_count):
        rels.append(f'<Relationship Id="rId{i + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i + 1}.xml"/>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(rels) + "</Relationships>")


# ---------------------------------------------------------------------------
# SVG -> DrawingML
# ---------------------------------------------------------------------------
def esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;"))


def hex_color(value: str | None, default: str = "1F2937") -> str:
    if not value or value == "none":
        return default
    value = value.strip().lstrip("#")
    return value[:6].upper() if re.fullmatch(r"[0-9a-fA-F]{6}", value[:6]) else default


def font_point(size_px: float) -> int:
    """DrawingML wants hundredths of a point; SVG px at 96 dpi is 0.75 pt."""
    return max(100, int(round(size_px * 0.75 * 100)))


def estimate_width(text: str, size_px: float, bold: bool) -> float:
    """Rough advance estimate, used only to place right-aligned boxes and safe widths."""
    factor = 0.56 if bold else 0.52
    return len(text) * size_px * factor


class SlideBuilder:
    def __init__(self, scale: float) -> None:
        self.scale = scale
        self.shapes: list[str] = []
        self.images: list[tuple[str, bytes]] = []
        self.next_id = 2

    def _shape_id(self) -> int:
        value = self.next_id
        self.next_id += 1
        return value

    def _emu(self, value: float) -> int:
        return int(round(value * self.scale * EMU_PER_PX))

    def add_rect(self, x: float, y: float, w: float, h: float, fill: str, rx: float) -> None:
        geom = "roundRect" if rx and rx > 0 else "rect"
        self.shapes.append(f"""<p:sp>
<p:nvSpPr><p:cNvPr id="{self._shape_id()}" name="rect"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="{self._emu(x)}" y="{self._emu(y)}"/><a:ext cx="{self._emu(w)}" cy="{self._emu(h)}"/></a:xfrm>
<a:prstGeom prst="{geom}"><a:avLst/></a:prstGeom>
<a:solidFill><a:srgbClr val="{hex_color(fill, 'FFFFFF')}"/></a:solidFill><a:ln><a:noFill/></a:ln>
</p:spPr></p:sp>""")

    def add_line(self, x1: float, y1: float, x2: float, y2: float, color: str, width: float) -> None:
        thickness = max(width, 1.0)
        self.add_rect(min(x1, x2), min(y1, y2) - thickness / 2,
                      max(abs(x2 - x1), thickness), thickness, color, 0)

    def add_text(self, text: str, x: float, y: float, size: float, bold: bool,
                 color: str, family: str, anchor: str) -> None:
        if not text.strip():
            return
        width = estimate_width(text, size, bold)
        left = x - width if anchor == "end" else (x - width / 2 if anchor == "middle" else x)
        top = y - size * 0.78
        # A generous box with wrap="none": PowerPoint lays the line out from the
        # origin, so the estimate never changes where the text starts.
        box_w = max(width * 1.35, size * 2)
        box_h = size * 1.45
        weight = ' b="1"' if bold else ""
        self.shapes.append(f"""<p:sp>
<p:nvSpPr><p:cNvPr id="{self._shape_id()}" name="text"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>
<p:spPr><a:xfrm><a:off x="{self._emu(left)}" y="{self._emu(top)}"/><a:ext cx="{self._emu(box_w)}" cy="{self._emu(box_h)}"/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></p:spPr>
<p:txBody><a:bodyPr wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" anchor="t"><a:noAutofit/></a:bodyPr>
<a:lstStyle/><a:p><a:pPr algn="l"/><a:r><a:rPr lang="en-US" sz="{font_point(size)}"{weight} dirty="0">
<a:solidFill><a:srgbClr val="{hex_color(color)}"/></a:solidFill>
<a:latin typeface="{esc(family)}"/></a:rPr><a:t>{esc(text)}</a:t></a:r></a:p></p:txBody>
</p:sp>""")

    def add_image(self, data: bytes, name: str, x: float, y: float, w: float, h: float) -> None:
        """`name` identifies the media part; identical bytes reuse one relationship."""
        for existing_name, existing in self.images:
            if existing_name == name:
                break
        else:
            self.images.append((name, data))
        rel = f"rId{100 + [n for n, _ in self.images].index(name)}"
        self.shapes.append(f"""<p:pic>
<p:nvPicPr><p:cNvPr id="{self._shape_id()}" name="pic"/><p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>
<p:blipFill><a:blip r:embed="{rel}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>
<p:spPr><a:xfrm><a:off x="{self._emu(x)}" y="{self._emu(y)}"/><a:ext cx="{self._emu(w)}" cy="{self._emu(h)}"/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>""")


def walk(node: ET.Element, builder: SlideBuilder, base: Path) -> None:
    for child in node:
        tag = child.tag.replace(SVG, "")
        if tag == "rect":
            fill = child.get("fill", "#FFFFFF")
            if fill == "none":
                continue
            builder.add_rect(float(child.get("x", 0)), float(child.get("y", 0)),
                             float(child.get("width", 0)), float(child.get("height", 0)),
                             fill, float(child.get("rx", 0) or 0))
        elif tag == "line":
            builder.add_line(float(child.get("x1", 0)), float(child.get("y1", 0)),
                             float(child.get("x2", 0)), float(child.get("y2", 0)),
                             child.get("stroke", "#D8DEE6"),
                             float(child.get("stroke-width", 1) or 1))
        elif tag == "text":
            content = "".join(child.itertext()).strip()
            family = (child.get("font-family") or "Segoe UI").split(",")[0].strip()
            builder.add_text(content, float(child.get("x", 0)), float(child.get("y", 0)),
                             float(child.get("font-size", 16)),
                             (child.get("font-weight") or "400") in {"700", "bold", "600"},
                             child.get("fill", "#1F2937"), family,
                             child.get("text-anchor", "start"))
        elif tag == "image":
            href = child.get("href")
            if not href:
                continue
            path = (base / href).resolve()
            if not path.exists():
                print(f"  missing asset, skipped: {href}")
                continue
            builder.add_image(path.read_bytes(), path.name,
                              float(child.get("x", 0)), float(child.get("y", 0)),
                              float(child.get("width", 0)), float(child.get("height", 0)))
        elif tag in {"g", "svg"}:
            walk(child, builder, base)


def build(svgs: list[Path], out: Path, scale: float) -> None:
    slides: list[tuple[int, int, SlideBuilder]] = []
    for svg in svgs:
        tree = ET.parse(svg)
        root = tree.getroot()
        width = int(float(root.get("width", 960)))
        height = int(float(root.get("height", 540)))
        builder = SlideBuilder(scale)
        walk(root, builder, svg.parent)
        slides.append((width, height, builder))
        print(f"  {svg.name}: {len(builder.shapes)} shapes, {len(builder.images)} images")

    first_w, first_h, _ = slides[0]
    slide_w = int(round(first_w * scale * EMU_PER_PX))
    slide_h = int(round(first_h * scale * EMU_PER_PX))

    content_types = CONTENT_TYPES_HEAD + "".join(
        f'<Override PartName="/ppt/slides/slide{i + 1}.xml" '
        f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>\n'
        for i in range(len(slides))
    ) + "</Types>\n"

    out.parent.mkdir(parents=True, exist_ok=True)
    media_written: set[str] = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as pkg:
        pkg.writestr("[Content_Types].xml", content_types)
        pkg.writestr("_rels/.rels", ROOT_RELS)
        pkg.writestr("ppt/presentation.xml", presentation_xml(slide_w, slide_h, len(slides)))
        pkg.writestr("ppt/_rels/presentation.xml.rels", presentation_rels(len(slides)))
        pkg.writestr("ppt/slideMasters/slideMaster1.xml", slide_master())
        pkg.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", MASTER_RELS)
        pkg.writestr("ppt/slideLayouts/slideLayout1.xml", slide_layout())
        pkg.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", LAYOUT_RELS)
        pkg.writestr("ppt/theme/theme1.xml", THEME)

        for index, (_, _, builder) in enumerate(slides, start=1):
            body = "\n".join(builder.shapes)
            slide_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld {NS}>
<p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
{body}
</p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sld>
"""
            pkg.writestr(f"ppt/slides/slide{index}.xml", slide_xml)
            rels = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>']
            for offset, (name, data) in enumerate(builder.images):
                rels.append(f'<Relationship Id="rId{100 + offset}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/{name}"/>')
                if name not in media_written:
                    pkg.writestr(f"ppt/media/{name}", data)
                    media_written.add(name)
            pkg.writestr(f"ppt/slides/_rels/slide{index}.xml.rels",
                         '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         + "".join(rels) + "</Relationships>")

    size_kb = out.stat().st_size / 1024
    print(f"wrote {out} · {len(slides)} slides · {slide_w / 914400:.2f} x {slide_h / 914400:.2f} in · {size_kb:,.0f} KB")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build an editable .pptx from SVG pages")
    parser.add_argument("--svg", nargs="+", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--scale", type=float, default=1.0,
                        help="geometry scale; use 0.5 for the 150 cm poster")
    args = parser.parse_args(argv)

    build(args.svg, args.out, args.scale)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
