"""Check slide order, native text and embedded vector SVGs in a PowerPoint package."""

import argparse
import json
import posixpath
import sys
from xml.etree import ElementTree as ET
from zipfile import ZipFile

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "svg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
}
VECTOR_TAGS = {"path", "circle", "ellipse", "rect", "polygon", "polyline", "line", "text"}


def relationship_attr(name):
    return f"{{{NS['r']}}}{name}"


def resolve(owner, target):
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(owner), target))


def relationships(package, owner):
    base, name = posixpath.split(owner)
    part = posixpath.join(base, "_rels", name + ".rels")
    if part not in package.namelist():
        return {}
    return {item.attrib["Id"]: item.attrib for item in ET.fromstring(package.read(part))}


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def inspect(path, expected, selected, min_svg, allow_no_text, require_text_fit=False, require_font=None):
    report = {"slides": [], "errors": []}
    with ZipFile(path) as package:
        if require_font:
            allowed = {require_font.casefold()}
            if allowed & {"microsoft yahei", "微软雅黑"}:
                allowed.update({"microsoft yahei", "微软雅黑"})
            for part in package.namelist():
                if not part.startswith("ppt/") or not part.endswith(".xml"):
                    continue
                xml = ET.fromstring(package.read(part))
                wrong_fonts = set()
                for item in xml.iter():
                    family = item.get("typeface")
                    if family is None or family.casefold() in allowed:
                        continue
                    inherited = family in {"+mj-lt", "+mj-ea", "+mj-cs", "+mn-lt", "+mn-ea", "+mn-cs"}
                    if not inherited or part.startswith("ppt/theme/"):
                        wrong_fonts.add(family or "(empty)")
                if wrong_fonts:
                    names = ", ".join(sorted(wrong_fonts))
                    report["errors"].append(f"{part}: expected {require_font}, found {names}")
        owner = "ppt/presentation.xml"
        presentation = ET.fromstring(package.read(owner))
        links = relationships(package, owner)
        slide_refs = presentation.findall("p:sldIdLst/p:sldId", NS)
        report["slide_count"] = count = len(slide_refs)
        if expected is not None and count != expected:
            report["errors"].append(f"Expected {expected} slides, found {count}")
        pages = selected if selected is not None else set(range(1, count + 1))
        if any(number < 1 or number > count for number in pages):
            report["errors"].append("Selected page outside slide range")
        checked_svg = {}
        for number, slide_ref in enumerate(slide_refs, 1):
            if number not in pages:
                continue
            part = resolve(owner, links[slide_ref.attrib[relationship_attr("id")]]["Target"])
            slide = ET.fromstring(package.read(part))
            links_for_slide = relationships(package, part)
            text_shapes = [
                shape
                for shape in slide.findall(".//p:sp", NS)
                if any((text.text or "").strip() for text in shape.findall("p:txBody//a:t", NS))
            ]
            refs = slide.findall(".//svg:svgBlip", NS)
            errors = []
            if not allow_no_text and not text_shapes:
                errors.append("No native text shapes")
            if require_text_fit:
                for shape in text_shapes:
                    body = shape.find("p:txBody/a:bodyPr", NS)
                    if (
                        body is not None
                        and body.get("wrap") == "square"
                        and body.get("horzOverflow") == "clip"
                        and body.get("vertOverflow") == "clip"
                        and body.find("a:noAutofit", NS) is not None
                        and body.find("a:normAutofit", NS) is None
                        and body.find("a:spAutoFit", NS) is None
                    ):
                        continue
                    props = shape.find("p:nvSpPr/p:cNvPr", NS)
                    name = props.get("name", "") if props is not None else ""
                    errors.append(f"Text object {name!r} must wrap, clip overflow and explicitly disable autofit")
            if len(refs) < min_svg:
                errors.append(f"Expected at least {min_svg} embedded SVG references")
            for ref in refs:
                link = links_for_slide.get(ref.get(relationship_attr("embed")), {})
                target = link.get("Target", "")
                if link.get("TargetMode") == "External" or not target.lower().endswith(".svg"):
                    errors.append(f"SVG reference has no embedded SVG target: {target!r}")
                    continue
                asset = resolve(part, target)
                if asset not in checked_svg:
                    try:
                        root = ET.fromstring(package.read(asset))
                        tags = {local_name(item.tag) for item in root.iter()}
                        if local_name(root.tag) != "svg" or not tags & VECTOR_TAGS:
                            checked_svg[asset] = "Missing SVG vector elements"
                        elif tags & {"image", "feImage", "foreignObject"}:
                            checked_svg[asset] = "SVG contains an image or foreign object"
                        else:
                            checked_svg[asset] = None
                    except (KeyError, ET.ParseError) as exc:
                        checked_svg[asset] = str(exc)
                if checked_svg[asset]:
                    errors.append(f"{asset}: {checked_svg[asset]}")
            report["slides"].append({"page": number, "native_text_shapes": len(text_shapes), "embedded_svg_refs": len(refs)})
            report["errors"].extend(f"Slide {number}: {error}" for error in errors)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--slides", type=int, help="Expected total slide count")
    parser.add_argument("--pages", type=lambda value: {int(n) for n in value.split(",")})
    parser.add_argument("--min-svg", type=int, default=1)
    parser.add_argument("--allow-no-text", action="store_true")
    parser.add_argument("--require-text-fit", action="store_true", help="Require wrapping, overflow clipping and disabled autofit for native text shapes")
    parser.add_argument("--require-font", help="Require one font family across explicit PPTX text and theme declarations")
    args = parser.parse_args()
    report = inspect(args.file, args.slides, args.pages, args.min_svg, args.allow_no_text, args.require_text_fit, args.require_font)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return bool(report["errors"])


if __name__ == "__main__":
    sys.exit(main())
