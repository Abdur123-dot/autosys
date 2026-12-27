"""Build AutoSys_test_cases.docx from the saved test results.

Usage (from the project folder):
    .venv/bin/python docs/test_cases/build_document.py --created-by "Name" --tester "Name"

Reads:
    results.json          written by run_test_cases.py (TC01 to TC20)
    browser_results.json  checks done in a real browser (TC21 to TC23) and the defects found
    ../requirements.md    the requirement numbers and names
A .docx file is a ZIP of XML files, so this script writes it with Python's own
libraries and no extra package. Colours and font follow the tables in the report.
"""
import argparse
import json
import re
import struct
import zipfile
from datetime import date
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "AutoSys_test_cases.docx"
NAVY, STRIPE, GREEN, RED, LINE = "1F3864", "EEF2FF", "1B6B3A", "B3261E", "AAAAAA"
WIDTH = 12960  # printable width of a landscape Letter page, in twentieths of a point
NOT_SET = "To be completed"
NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')


# --- WordprocessingML building blocks --------------------------------------
def run(text, bold=False, color=None, size=None):
    props = ("<w:b/>" if bold else "") + (f'<w:color w:val="{color}"/>' if color else "") + (
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>' if size else "")
    return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{escape(str(text), quote=False)}</w:t></w:r>'


def para(content, style=None, align=None, keep=False, after=None):
    """A paragraph. `content` is plain text or ready-made runs."""
    content = content if content.startswith("<w:") else run(content)
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + ("<w:keepNext/>" if keep else "") + (
        f'<w:spacing w:before="0" w:after="{after}"/>' if after is not None else "") + (
        f'<w:jc w:val="{align}"/>' if align else "")
    return f"<w:p><w:pPr>{props}</w:pPr>{content}</w:p>"


def cell(text, width, bold=False, color=None, fill=None, align=None, keep=False):
    shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ""
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>'
            f'{para(run(text, bold, color, 18), align=align, keep=keep, after=0)}</w:tc>')


def table(widths, rows, header=None, centred=(), colour=None, label_column=False):
    """A bordered table with a navy header row that repeats on each page."""
    assert sum(widths) == WIDTH
    edges = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="{LINE}"/>'
                    for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    xml = (f'<w:tbl><w:tblPr><w:tblW w:w="{WIDTH}" w:type="dxa"/><w:tblBorders>{edges}</w:tblBorders><w:tblLayout w:type="fixed"/>'
           '<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/>'
           '<w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr><w:tblGrid>'
           + "".join(f'<w:gridCol w:w="{w}"/>' for w in widths) + "</w:tblGrid>")
    if header:
        xml += ('<w:tr><w:trPr><w:cantSplit/><w:tblHeader/></w:trPr>'
                + "".join(cell(h, w, True, "FFFFFF", NAVY, "center", keep=True) for h, w in zip(header, widths)) + "</w:tr>")
    for number, row in enumerate(rows):
        fill = STRIPE if header and number % 2 == 0 else None
        xml += "<w:tr><w:trPr><w:cantSplit/></w:trPr>"
        for i, (text, width) in enumerate(zip(row, widths)):
            shown = colour(i, text) if colour else None
            label = label_column and i % 2 == 0
            xml += cell(text, width, bool(shown) or label, shown, STRIPE if label else fill,
                        "center" if i in centred else None, keep=label_column)
        xml += "</w:tr>"
    # Keep the case details on the same page as the first of its steps.
    return xml + "</w:tbl>" + para("", after=120, keep=label_column)


def jpeg_size(path):
    """(width, height) of a JPEG, read from its header."""
    data, i = path.read_bytes(), 2
    while True:
        marker, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length


def picture(number, path, height_cm, alt):
    width, height = jpeg_size(path)
    cy = int(height_cm * 360000)
    cx = int(cy * width / height)
    return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{number}" name="Picture {number}" descr="{escape(alt)}"/><a:graphic>'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr>'
            f'<pic:cNvPr id="{number}" name="{path.name}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill>'
            f'<a:blip r:embed="img{number}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm>'
            f'<a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
            "</pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>")


# --- The document ----------------------------------------------------------
def read_requirements():
    """[(number, name)] from docs/requirements.md."""
    text = (HERE.parent / "requirements.md").read_text(encoding="utf-8")
    return re.findall(r"^\| (N?FR\d+) \| ([^|]+?) \|", text, re.M)


def when(iso):
    return date.fromisoformat(iso).strftime("%d %b %Y").lstrip("0")


# Requirements that these tests can only check in part, and what is still open.
PARTLY = {"NFR2": "Messages and layout checked. Still needs a trial with workshop staff.",
          "NFR7": "Checked in one desktop browser and at phone size. Still needs a real phone.",
          "FR17": "Counting checked here, retraining by the automated tests. No real workshop data yet.",
          "FR16": "Checked on every technician page. The wording still needs an Arabic reader."}

PICTURES = [
    (["arabic_diagnosis.jpg"], 11.5, "TC21: symptoms found from a note and a scan code, in Arabic."),
    (["forecast.jpg"], 11.5, "TC23: the forecast line on top of its 95% interval, after the fix."),
    (["dashboard_dark.jpg"], 11.5, "TC23: manager dashboard charts in the dark theme."),
    (["phone_diagnosis.jpg", "phone_parts.jpg"], 13, "TC22: the new diagnosis form and the parts list at phone size."),
]


def body(created_by, tester):
    script = json.loads((HERE / "results.json").read_text(encoding="utf-8"))
    browser = json.loads((HERE / "browser_results.json").read_text(encoding="utf-8"))
    cases = [{**c, "date": when(run_["date"])} for run_ in (script, browser) for c in run_["cases"]]
    steps = [s for c in cases for s in c["steps"]]
    failed = sum(not s["passed"] for s in steps)
    requirements = read_requirements()

    out = [para("AutoSys test cases", "Title"),
           para("Web based Smart Vehicle Diagnostics and Inventory Management System for Auto Parts Businesses", "Subtitle"),
           para("1. Summary", "Heading1"),
           para(f"{len(cases)} test cases with {len(steps)} steps were run on {when(script['date'])}. "
                f"{len(steps) - failed} steps passed and {failed} failed. {len(browser['defects'])} steps failed on their first run "
                "in the browser. Those defects were fixed and the steps passed when they were tested again (section 2)."),
           para("TC01 to TC20 were run by a script that starts the app on a copy of the database, sends the real forms and records "
                "the answers. TC21 to TC23 were checked in a browser. The database holds demo workshop data, so the stock and "
                "diagnosis numbers below are demo numbers.")]
    rows = [[c["number"], c["title"], ", ".join(c["requirements"]), len(c["steps"]), sum(s["passed"] for s in c["steps"]),
             "Pass" if all(s["passed"] for s in c["steps"]) else "Fail"] for c in cases]
    result = lambda column: lambda i, t: (GREEN if str(t).startswith("Pass") else RED) if i == column else None  # noqa: E731
    out.append(table([1000, 5260, 3300, 1100, 1200, 1100], rows, ["No.", "Test case", "Requirements", "Steps", "Passed", "Result"],
                     centred=(0, 3, 4, 5), colour=result(5)))

    out += [para("2. Defects found and fixed", "Heading1"),
            table([1500, 4460, 3500, 3500], [[d["case"], d["problem"], d["cause"], d["fix"]] for d in browser["defects"]],
                  ["Found in", "Problem", "Cause", "Fix"]),
            para("3. Requirements covered", "Heading1"),
            para("The requirement numbers are those of tables 3.4 and 3.5 in the report.", keep=True)]
    rows = []
    for number, name in requirements:
        covering = [c["number"] for c in cases if number in c["requirements"]]
        rows.append([number, name, ", ".join(covering) or "None", PARTLY.get(number, "Covered") if covering else "Not tested"])
    out.append(table([1000, 3860, 3000, 5100], rows, ["No.", "Requirement", "Test cases", "Coverage"], centred=(0,)))
    out += [para("4. What these tests do not cover", "Heading1"),
            para("No workshop technician or manager has used the system in these tests, so ease of use is not proven."),
            para("The Arabic wording has not been read by a native speaker, and the fault group of each scan code has not been checked by a mechanic."),
            para("The app was tested by one user at a time on one computer. Many users at once, and a real phone, were not tested."),
            para("These tests check that the diagnosis model works in the app. How often it is right is measured separately on 3,822 "
                 "complaints it was not trained on: 63.4% for the first choice and 85.5% for the top three."),
            para("5. Test cases", "Heading1")]

    for c in cases:
        out.append(para(f"{c['number']}: {c['title']}", "Heading2"))
        out.append(table([2200, 4280, 2200, 4280], [
            ["Test Case Number", c["number"], "Date Created", c["date"]],
            ["Created By", created_by, "Requirements", ", ".join(c["requirements"])],
            ["Description", c["description"], "Before the test", c["before"]]], label_column=True))
        out.append(table([650, 3100, 2900, 3110, 1100, 950, 1150],
                         [[n, s["description"], s["expected"], s["actual"],
                           ("Pass (retest)" if s.get("retest") else "Pass") if s["passed"] else "Fail", c["date"], tester]
                          for n, s in enumerate(c["steps"], 1)],
                         ["S.No", "Description", "Expected Output", "Actual Output", "Pass/Fail", "Date", "Tester"],
                         centred=(0, 4, 5, 6), colour=result(4)))

    out.append(para("6. Screens from the browser checks", "Heading1"))
    images, number = [], 0
    for files, height, caption in PICTURES:
        runs = ""
        for name in files:
            number += 1
            images.append(HERE / "images" / name)
            runs += picture(number, images[-1], height, caption) + run("   ")
        out += [para(runs, align="center", keep=True, after=60), para(caption, "Caption")]
    section = ('<w:sectPr><w:footerReference w:type="default" r:id="footer"/><w:pgSz w:w="15840" w:h="12240" w:orient="landscape"/>'
               '<w:pgMar w:top="1200" w:right="1440" w:bottom="1100" w:left="1440" w:header="600" w:footer="500" w:gutter="0"/></w:sectPr>')
    return f"<w:document {NS}><w:body>{''.join(out)}{section}</w:body></w:document>", images


def style(name, title, size, before, after, color=None, bold=True, level=None, italic=False, align=None):
    outline = f'<w:outlineLvl w:val="{level}"/>' if level is not None else ""
    keep = "<w:keepNext/><w:keepLines/>" if level is not None else ""
    jc = f'<w:jc w:val="{align}"/>' if align else ""
    return (f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{title}"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
            f'<w:qFormat/><w:pPr>{keep}<w:spacing w:before="{before}" w:after="{after}"/>{jc}{outline}</w:pPr><w:rPr>'
            + ("<w:b/>" if bold else "") + ("<w:i/>" if italic else "") + (f'<w:color w:val="{color}"/>' if color else "")
            + f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>')


STYLES = (f'<w:styles {NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="Arial" w:cs="Arial"/>'
          '<w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-GB"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
          '<w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
          '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>'
          + style("Title", "Title", 48, 0, 60, NAVY) + style("Subtitle", "Subtitle", 22, 0, 240, "555555", bold=False)
          + style("Heading1", "heading 1", 32, 320, 120, NAVY, level=0) + style("Heading2", "heading 2", 25, 280, 100, NAVY, level=1)
          + style("Caption", "caption", 18, 0, 240, "555555", bold=False, italic=True, align="center") + "</w:styles>")

FOOTER = (f'<w:ftr {NS}><w:p><w:pPr><w:jc w:val="center"/></w:pPr>{run("AutoSys test cases  |  Page ", color="555555", size=16)}'
          '<w:r><w:rPr><w:color w:val="555555"/><w:sz w:val="16"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r>'
          '<w:r><w:rPr><w:color w:val="555555"/><w:sz w:val="16"/></w:rPr><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
          '<w:r><w:rPr><w:color w:val="555555"/><w:sz w:val="16"/></w:rPr><w:fldChar w:fldCharType="separate"/></w:r>'
          f'{run("1", color="555555", size=16)}<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--created-by", default=NOT_SET, help="name for the Created By field")
    parser.add_argument("--tester", default="Automated run", help="name for the Tester column")
    names = parser.parse_args()
    document, images = body(names.created_by, names.tester)
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    package = "http://schemas.openxmlformats.org/package/2006"
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    links = "".join(f'<Relationship Id="img{n}" Type="{office}/image" Target="media/{p.name}"/>' for n, p in enumerate(images, 1))
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", head + f'<Types xmlns="{package}/content-types"><Default Extension="rels" '
                   'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   f'<Default Extension="jpg" ContentType="image/jpeg"/><Override PartName="/word/document.xml" ContentType="{kind}.document.main+xml"/>'
                   f'<Override PartName="/word/styles.xml" ContentType="{kind}.styles+xml"/>'
                   f'<Override PartName="/word/footer1.xml" ContentType="{kind}.footer+xml"/></Types>')
        z.writestr("_rels/.rels", head + f'<Relationships xmlns="{package}/relationships"><Relationship Id="doc" '
                   f'Type="{office}/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/_rels/document.xml.rels", head + f'<Relationships xmlns="{package}/relationships"><Relationship Id="styles" '
                   f'Type="{office}/styles" Target="styles.xml"/><Relationship Id="footer" Type="{office}/footer" Target="footer1.xml"/>{links}</Relationships>')
        z.writestr("word/document.xml", head + document)
        z.writestr("word/styles.xml", head + STYLES)
        z.writestr("word/footer1.xml", head + FOOTER)
        for path in images:
            z.write(path, f"word/media/{path.name}")
    print(f"Written: {OUTPUT.relative_to(HERE.parents[1])}")


if __name__ == "__main__":
    main()
