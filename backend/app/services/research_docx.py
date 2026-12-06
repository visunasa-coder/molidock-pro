"""Dependency-free, bounded DOCX export for immutable research report revisions."""

from __future__ import annotations

from io import BytesIO
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile


MAX_REPORT_CHARS = 30_000
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ET.register_namespace("w", W)
ET.register_namespace("r", R)


def _xml_safe(value: str) -> str:
    return "".join(
        char for char in value
        if char in "\t\n\r" or 0x20 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD or 0x10000 <= ord(char) <= 0x10FFFF
    )


def _paragraph(parent: ET.Element, text: str, style: str | None = None) -> None:
    paragraph = ET.SubElement(parent, f"{{{W}}}p")
    if style:
        properties = ET.SubElement(paragraph, f"{{{W}}}pPr")
        ET.SubElement(properties, f"{{{W}}}pStyle", {f"{{{W}}}val": style})
    run = ET.SubElement(paragraph, f"{{{W}}}r")
    ET.SubElement(run, f"{{{W}}}t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = text


def build_research_report_docx(*, title: str, markdown: str, revision: int, status: str) -> bytes:
    """Render bounded Markdown text and immutable revision metadata into a minimal DOCX package."""
    if not isinstance(title, str) or not isinstance(markdown, str) or len(markdown) > MAX_REPORT_CHARS:
        raise ValueError("Research report content is invalid or too large for export.")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise ValueError("Research report revision is invalid.")
    if not isinstance(status, str) or len(status) > 32:
        raise ValueError("Research report status is invalid.")

    root = ET.Element(f"{{{W}}}document")
    body = ET.SubElement(root, f"{{{W}}}body")
    _paragraph(body, _xml_safe(title[:200]), "Title")
    _paragraph(body, f"MoliDock Pro | revision {revision} | {status}", "Subtitle")
    _paragraph(body, "Computational findings and AI interpretations require scientific review; this export records the selected immutable report revision.")

    for line in _xml_safe(markdown).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        heading = re.match(r"^(#{1,3})\s+(.+)$", line)
        bullet = re.match(r"^\s*[-*]\s+(.+)$", line)
        numbered = re.match(r"^\s*\d+[.)]\s+(.+)$", line)
        if heading:
            _paragraph(body, heading.group(2), f"Heading{len(heading.group(1))}")
        elif bullet:
            _paragraph(body, "• " + bullet.group(1), "ListParagraph")
        elif numbered:
            number = re.match(r"^\s*(\d+)[.)]", line).group(1)
            _paragraph(body, f"{number}. {numbered.group(1)}", "ListParagraph")
        elif line.strip() in {"---", "***"}:
            _paragraph(body, "────────────────────────────────")
        elif line:
            _paragraph(body, line)
        else:
            _paragraph(body, "")
    ET.SubElement(body, f"{{{W}}}sectPr")
    document_xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)

    content_types = ET.Element("{http://schemas.openxmlformats.org/package/2006/content-types}Types")
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    ET.SubElement(content_types, f"{{{ct_ns}}}Default", {"Extension": "rels", "ContentType": "application/vnd.openxmlformats-package.relationships+xml"})
    ET.SubElement(content_types, f"{{{ct_ns}}}Default", {"Extension": "xml", "ContentType": "application/xml"})
    ET.SubElement(content_types, f"{{{ct_ns}}}Override", {"PartName": "/word/document.xml", "ContentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"})
    ET.SubElement(content_types, f"{{{ct_ns}}}Override", {"PartName": "/word/styles.xml", "ContentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"})

    styles = ET.Element(f"{{{W}}}styles")
    for style_id, name, based_on, size, bold in (
        ("Normal", "Normal", None, "22", False),
        ("Title", "Title", "Normal", "36", True),
        ("Subtitle", "Subtitle", "Normal", "20", False),
        ("Heading1", "heading 1", "Normal", "30", True),
        ("Heading2", "heading 2", "Normal", "26", True),
        ("Heading3", "heading 3", "Normal", "23", True),
        ("ListParagraph", "List Paragraph", "Normal", "22", False),
    ):
        style_attributes = {f"{{{W}}}type": "paragraph", f"{{{W}}}styleId": style_id}
        if style_id == "Normal":
            style_attributes[f"{{{W}}}default"] = "1"
        style = ET.SubElement(styles, f"{{{W}}}style", style_attributes)
        if based_on:
            ET.SubElement(style, f"{{{W}}}basedOn", {f"{{{W}}}val": based_on})
        ET.SubElement(style, f"{{{W}}}name", {f"{{{W}}}val": name})
        run_properties = ET.SubElement(style, f"{{{W}}}rPr")
        ET.SubElement(run_properties, f"{{{W}}}sz", {f"{{{W}}}val": size})
        if bold:
            ET.SubElement(run_properties, f"{{{W}}}b")

    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    package_rels = ET.Element(f"{{{rel_ns}}}Relationships")
    ET.SubElement(package_rels, f"{{{rel_ns}}}Relationship", {
        "Id": "rId1", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument", "Target": "word/document.xml",
    })
    document_rels = ET.Element(f"{{{rel_ns}}}Relationships")
    ET.SubElement(document_rels, f"{{{rel_ns}}}Relationship", {
        "Id": "rIdStyles", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles", "Target": "styles.xml",
    })

    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", ET.tostring(content_types, encoding="utf-8", xml_declaration=True))
        archive.writestr("_rels/.rels", ET.tostring(package_rels, encoding="utf-8", xml_declaration=True))
        archive.writestr("word/document.xml", document_xml)
        archive.writestr("word/_rels/document.xml.rels", ET.tostring(document_rels, encoding="utf-8", xml_declaration=True))
        archive.writestr("word/styles.xml", ET.tostring(styles, encoding="utf-8", xml_declaration=True))
    return output.getvalue()
