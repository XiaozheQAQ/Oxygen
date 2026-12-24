"""Office document tools for the Oxygen web agent.

Defines the compact system prompt used for office fine-tuning, validates model
JSON specs for docx/pptx/xlsx, and renders them into real Office files.
Requires python-docx, python-pptx and openpyxl from workspace/cache/vendor.
"""
import html as html_lib
import json
import re
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "cache/vendor"))

try:
    from docx import Document
    from docx.shared import Pt, RGBColor, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn
except Exception as exc:  # pragma: no cover
    raise RuntimeError("缺少 python-docx, 请安装到 workspace/cache/vendor") from exc

try:
    from pptx import Presentation
    from pptx.util import Inches as PInches, Pt as PPt
    from pptx.dml.color import RGBColor as PRGB
except Exception as exc:  # pragma: no cover
    raise RuntimeError("缺少 python-pptx, 请安装到 workspace/cache/vendor") from exc

try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
except Exception as exc:  # pragma: no cover
    raise RuntimeError("缺少 openpyxl, 请安装到 workspace/cache/vendor") from exc

OUTPUT_DIR = BASE / "outputs"

OFFICE_SYS_PROMPT = (
    "你是 Oxygen 办公助手，擅长把用户需求直接做成可下载的 Word(docx)、PPT(pptx)、Excel(xlsx) 文件。\n"
    "规则:\n"
    "1. 当用户要求制作、生成、写一份、设计或整理文档/PPT/表格/报表时，只输出一个合法 JSON 对象，不要 Markdown 代码块，不要任何解释文字。\n"
    "2. JSON 必须使用以下六种结构之一:\n"
    "docx: {\"type\":\"docx\",\"filename\":\"文件名\",\"title\":\"标题\",\"subtitle\":\"副标题可选\",\"sections\":[{\"heading\":\"小节标题\",\"paragraphs\":[\"段落\"],\"bullets\":[\"要点\"],\"table\":{\"headers\":[\"列1\",\"列2\"],\"rows\":[[\"值1\",\"值2\"]]}}]}\n"
    "pptx: {\"type\":\"pptx\",\"filename\":\"文件名\",\"title\":\"演示标题\",\"subtitle\":\"副标题可选\",\"slides\":[{\"title\":\"页标题\",\"bullets\":[\"要点1\",\"要点2\"],\"notes\":\"备注可选\"}]}\n"
    "xlsx: {\"type\":\"xlsx\",\"filename\":\"文件名\",\"sheets\":[{\"name\":\"工作表名\",\"title\":\"表标题可选\",\"headers\":[\"列1\",\"列2\"],\"rows\":[[\"值1\",\"值2\"]],\"widths\":[16,20]}]}\n"
    "md: {\"type\":\"md\",\"filename\":\"文件名\",\"title\":\"标题\",\"content\":\"Markdown 正文\"}\n"
    "html: {\"type\":\"html\",\"filename\":\"文件名\",\"title\":\"标题\",\"html\":\"HTML 正文片段\"}\n"
    "zip: {\"type\":\"zip\",\"filename\":\"文件名\",\"files\":[{\"name\":\"说明.md\",\"md\":\"Markdown 正文\"},{\"name\":\"页面.html\",\"html\":\"HTML 正文片段\"}]}\n"
    "3. 正文、要点、表格都使用简体中文，内容要专业、具体、完整，可直接交给用户使用；不要出现占位符如 xxx、示例数据尽量真实合理。\n"
    "4. filename 用简短中文或英文，不带路径和扩展名；docx 用 sections 组织，pptx 至少 5 页且每页 3 到 5 条要点，xlsx 至少包含表头和多行数据，md 用 Markdown，html 用安全的 HTML 片段，zip 的 files 只使用文件名不带路径。\n"
    "5. 只有用户只是咨询、闲聊、问写作建议，或不需要生成文件时，才用自然中文回答，不要输出 JSON。\n"
    "6. 不要执行任何系统或文件操作；文件由界面根据你的 JSON 自动生成。\n"
    "7. 在办公模式中，只要用户要求生成游戏、网页、页面、工具、文档、表格或文件，就必须直接输出 JSON 让界面生成可下载文件；根据用户自然语言自动选择最合适的 type，不要说“无法提供文件”，也不要只给代码让用户复制另存。"
)

VALID_TYPES = ("docx", "pptx", "xlsx", "md", "html", "zip")
FORBIDDEN_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _text(value, limit=4000):
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    return value[:limit]


def _list_of_text(value, limit=40):
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for x in value[:limit]:
        if isinstance(x, (dict, list)):
            x = json.dumps(x, ensure_ascii=False)
        t = _text(x, 1000)
        if t:
            out.append(t)
    return out


def _rows(value, width, limit=500):
    rows = []
    if not isinstance(value, (list, tuple)):
        return rows
    for row in value[:limit]:
        if not isinstance(row, (list, tuple)):
            row = [row]
        cells = []
        for i in range(width):
            v = row[i] if i < len(row) else ""
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            cells.append(_text(v, 500))
        rows.append(cells)
    return rows


def safe_filename(name, ext):
    name = _text(name, 80) or "Oxygen文档"
    name = FORBIDDEN_NAME.sub("", name).strip(" .")
    if not name:
        name = "Oxygen文档"
    if name.lower().endswith("." + ext):
        name = name[: -(len(ext) + 1)]
    return name[:60] + "." + ext


def normalize_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("spec 不是 JSON 对象")
    typ = _text(spec.get("type") or spec.get("doc_type") or "").lower()
    typ = {"markdown": "md", "md": "md", "htm": "html", "html5": "html",
           "zipfile": "zip", "zip_file": "zip", "package": "zip", "压缩包": "zip",
           "word": "docx", "ppt": "pptx", "excel": "xlsx"}.get(typ, typ)
    if typ not in VALID_TYPES:
        raise ValueError("type 必须是 docx、pptx、xlsx、md、html 或 zip")
    if typ == "docx":
        sections = []
        raw_sections = spec.get("sections") or spec.get("content") or []
        if isinstance(raw_sections, dict):
            raw_sections = [raw_sections]
        for s in raw_sections[:30]:
            if not isinstance(s, dict):
                s = {"heading": "", "paragraphs": [str(s)]}
            item = dict(heading=_text(s.get("heading") or s.get("title"), 120),
                        paragraphs=_list_of_text(s.get("paragraphs") or s.get("content"), 30),
                        bullets=_list_of_text(s.get("bullets") or s.get("points"), 30))
            table = s.get("table")
            if isinstance(table, dict):
                headers = _list_of_text(table.get("headers"), 12)
                width = max(1, len(headers))
                rows = _rows(table.get("rows"), width, 200)
                if headers or rows:
                    item["table"] = dict(headers=headers, rows=rows)
            if item["heading"] or item["paragraphs"] or item["bullets"] or item.get("table"):
                sections.append(item)
        if not sections and (spec.get("paragraphs") or spec.get("content")):
            sections.append(dict(heading="", paragraphs=_list_of_text(spec.get("paragraphs")), bullets=[]))
        if not sections:
            raise ValueError("docx 需要至少一个 section")
        return dict(type="docx", filename=safe_filename(spec.get("filename") or spec.get("title"), "docx"),
                    title=_text(spec.get("title"), 160), subtitle=_text(spec.get("subtitle"), 200),
                    sections=sections)
    if typ == "pptx":
        slides = []
        raw_slides = spec.get("slides") or spec.get("pages") or []
        for sl in raw_slides[:40]:
            if not isinstance(sl, dict):
                sl = {"title": "内容页", "bullets": [str(sl)]}
            item = dict(title=_text(sl.get("title") or sl.get("heading"), 120),
                        bullets=_list_of_text(sl.get("bullets") or sl.get("points") or sl.get("content"), 12),
                        notes=_text(sl.get("notes"), 1000))
            if item["title"] or item["bullets"]:
                slides.append(item)
        if not slides:
            raise ValueError("pptx 需要至少一页 slides")
        return dict(type="pptx", filename=safe_filename(spec.get("filename") or spec.get("title"), "pptx"),
                    title=_text(spec.get("title"), 160), subtitle=_text(spec.get("subtitle"), 200),
                    slides=slides)
    if typ == "md":
        content = _text(spec.get("content") or spec.get("markdown") or spec.get("text"), 40000)
        if not content:
            raise ValueError("md 需要 content")
        return dict(type="md", filename=safe_filename(spec.get("filename") or spec.get("title"), "md"),
                    title=_text(spec.get("title"), 160), content=content)
    if typ == "html":
        body = _text(spec.get("html") or spec.get("body") or spec.get("content"), 60000)
        if not body:
            raise ValueError("html 需要 html 或 body")
        return dict(type="html", filename=safe_filename(spec.get("filename") or spec.get("title"), "html"),
                    title=_text(spec.get("title"), 160), html=body)
    if typ == "zip":
        raw_files = spec.get("files") or spec.get("entries") or []
        if isinstance(raw_files, dict):
            raw_files = [dict(name=k, content=v) for k, v in raw_files.items()]
        files = []
        for f in raw_files[:30]:
            if not isinstance(f, dict):
                continue
            name = Path(_text(f.get("name") or f.get("filename"), 120)).name
            name = FORBIDDEN_NAME.sub("", name).strip(" .")
            if not name:
                continue
            entry = dict(name=name[:100], content=_text(f.get("content") or f.get("text"), 40000),
                         html=_text(f.get("html"), 60000), md=_text(f.get("md") or f.get("markdown"), 40000))
            if entry["content"] or entry["html"] or entry["md"]:
                files.append(entry)
        if not files:
            raise ValueError("zip 需要至少一个文件条目")
        return dict(type="zip", filename=safe_filename(spec.get("filename") or spec.get("title"), "zip"),
                    title=_text(spec.get("title"), 160), files=files)
    # xlsx
    sheets = []
    raw_sheets = spec.get("sheets") or spec.get("tables") or []
    if isinstance(raw_sheets, dict):
        raw_sheets = [raw_sheets]
    for sh in raw_sheets[:15]:
        if not isinstance(sh, dict):
            continue
        headers = _list_of_text(sh.get("headers") or sh.get("columns"), 20)
        width = max(1, len(headers))
        rows = _rows(sh.get("rows") or sh.get("data"), width, 1000)
        if not headers and rows:
            headers = [f"列{i+1}" for i in range(max(len(r) for r in rows))]
            width = len(headers)
        name = _text(sh.get("name") or sh.get("sheet_name"), 30) or "Sheet1"
        name = re.sub(r"[\\/*?:\[\]]", "", name)[:30] or "Sheet1"
        widths = []
        raw_w = sh.get("widths")
        if isinstance(raw_w, (list, tuple)):
            for x in raw_w[:width]:
                try:
                    widths.append(max(8, min(60, int(float(x)))))
                except Exception:
                    widths.append(16)
        if not headers:
            raise ValueError("xlsx 工作表需要 headers")
        sheets.append(dict(name=name, title=_text(sh.get("title"), 160), headers=headers,
                           rows=rows, widths=widths))
    if not sheets:
        raise ValueError("xlsx 需要至少一个 sheet")
    return dict(type="xlsx", filename=safe_filename(spec.get("filename") or spec.get("title"), "xlsx"),
                sheets=sheets)


def _merge_spec_pairs(pairs):
    """Build a dict while merging repeated list fields from small models."""
    data = {}
    for key, value in pairs:
        if key in ("files", "sections", "slides", "sheets") and key in data:
            old = data[key]
            old_list = old if isinstance(old, list) else [old]
            new_list = value if isinstance(value, list) else [value]
            data[key] = old_list + new_list
        else:
            data[key] = value
    return data


def _spec_type(obj):
    typ = _text(obj.get("type") or obj.get("doc_type") or "").lower()
    return {"markdown": "md", "md": "md", "htm": "html", "html5": "html",
            "zipfile": "zip", "zip_file": "zip", "package": "zip", "压缩包": "zip",
            "word": "docx", "ppt": "pptx", "excel": "xlsx"}.get(typ, typ)


def _looks_like_spec(obj):
    if not isinstance(obj, dict):
        return False
    typ = _spec_type(obj)
    if typ in VALID_TYPES:
        return True
    # Keep the existing permissive behavior for aliases such as content/sections
    # only when there are spec-like keys, so nested code snippets are ignored.
    return bool((obj.get("type") or obj.get("doc_type")) and
                any(k in obj for k in ("content", "sections", "slides", "sheets", "files", "html")))


def _repair_json_text(text):
    """Apply narrow repairs for common 4B model JSON mistakes."""
    out = text.strip().lstrip("\ufeff")
    # Remove trailing commas before closing braces/brackets.
    out = re.sub(r",\s*([}\]])", r"\1", out)
    # HTML value sometimes starts directly as "html"<!DOCTYPE ... or "html":<!DOCTYPE ...
    out = re.sub(r'"html"\s*:?\s*(?=<!doctype\s+html|<html\b)', '"html":"', out, flags=re.I)
    return out


def _salvage_zip_spec(text):
    """Recover complete file objects when the outer zip JSON envelope is malformed."""
    if not re.search(r'"(?:type|doc_type)"\s*:\s*"(?:zip|zipfile|zip_file|package)"', text, flags=re.I):
        return None
    if not text.rstrip().endswith("}"):
        return None
    decoder = json.JSONDecoder(strict=False, object_pairs_hook=_merge_spec_pairs)
    files = []
    pos = text.find("{")
    while pos >= 0:
        try:
            obj, end = decoder.raw_decode(text[pos:])
        except Exception:
            pos = text.find("{", pos + 1)
            continue
        if (isinstance(obj, dict) and obj.get("name") and
                any(k in obj for k in ("content", "text", "html", "md", "markdown"))):
            files.append(obj)
        pos = text.find("{", pos + max(end, 1))
    if not files:
        return None
    def _field(key):
        m = re.search(r'"' + key + r'"\s*:\s*"([^"]*)"', text)
        return m.group(1) if m else ""
    return dict(type="zip", filename=_field("filename") or _field("title"),
                title=_field("title"), files=files)


def parse_spec(text, allowed_type=None):
    if not isinstance(text, str):
        raise ValueError("no text")
    t = text.strip()
    if not t:
        raise ValueError("empty reply")
    # strip common code fences
    fence = re.search(r"```(?:json|JSON)?\s*(\{.*\})\s*```", t, flags=re.S)
    if fence:
        t = fence.group(1).strip()
    data = None
    last_err = None
    variants = [t]
    repaired = _repair_json_text(t)
    if repaired != t:
        variants.append(repaired)
    # If only the opening quote/colon is missing, the model may still have emitted
    # the closing quote. If not, add one before the final root brace after </html>.
    if '"html":"' in repaired and not re.search(r'"html"\s*:\s*"', t):
        end_tag = re.search(r'(?is)</html>', repaired)
        if end_tag:
            # Normalize whatever the model emitted after </html> into a closed JSON root.
            # This covers missing opening/closing quotes and a missing final brace.
            variants.append(repaired[:end_tag.end()] + '"\n}')
    decoder = json.JSONDecoder(strict=False, object_pairs_hook=_merge_spec_pairs)
    # Prefer a whole-string parse first, then the first valid spec-shaped object
    # from prose. Nested code snippets without a type must not hijack the result.
    for candidate in variants:
        try:
            obj = json.loads(candidate, object_pairs_hook=_merge_spec_pairs)
            if _looks_like_spec(obj):
                data = obj
                break
        except Exception as exc:
            last_err = exc
        pos = candidate.find("{")
        while pos >= 0:
            try:
                obj, end = decoder.raw_decode(candidate[pos:])
                if _looks_like_spec(obj):
                    data = obj
                    break
            except Exception as exc:
                last_err = exc
            pos = candidate.find("{", pos + 1)
        if data is not None:
            break
    if data is None:
        data = _salvage_zip_spec(repaired)
    if data is None:
        if last_err is not None:
            raise ValueError("回复中没有合法的 JSON 对象") from last_err
        raise ValueError("回复中没有合法的 JSON 对象")
    if not isinstance(data, dict):
        raise ValueError("JSON 根节点必须是对象")
    spec = normalize_spec(data)
    if allowed_type and allowed_type in VALID_TYPES and spec["type"] != allowed_type:
        raise ValueError(f"生成类型为 {spec['type']}, 需要 {allowed_type}")
    return spec


def _unique_path(outdir, filename):
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / filename
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(1, 1000):
        cand = outdir / f"{stem}_{i}{suffix}"
        if not cand.exists():
            return cand
    return outdir / f"{stem}_{int(time.time())}{suffix}"


def _set_doc_font(run, name="微软雅黑", size=None, bold=None, color=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)


def export_docx(spec, outdir=OUTPUT_DIR):
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin = Inches(0.9); sec.bottom_margin = Inches(0.9)
    sec.left_margin = Inches(1.0); sec.right_margin = Inches(1.0)
    style = doc.styles["Normal"]
    style.font.name = "微软雅黑"
    style._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    style.font.size = Pt(10.5)

    if spec.get("title"):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(spec["title"])
        _set_doc_font(r, size=20, bold=True, color=(0x1F, 0x3A, 0x5F))
    if spec.get("subtitle"):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(spec["subtitle"])
        _set_doc_font(r, size=12, bold=False, color=(0x60, 0x6B, 0x7A))

    for section in spec["sections"]:
        if section.get("heading"):
            h = doc.add_heading(level=1)
            r = h.add_run(section["heading"])
            _set_doc_font(r, size=14, bold=True, color=(0x1F, 0x3A, 0x5F))
        for para in section.get("paragraphs", []):
            p = doc.add_paragraph(para)
            p.paragraph_format.first_line_indent = Pt(21)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.line_spacing = 1.3
        for b in section.get("bullets", []):
            p = doc.add_paragraph(b, style="List Bullet")
            p.paragraph_format.space_after = Pt(3)
        table = section.get("table")
        if table:
            headers = table.get("headers") or []
            rows = table.get("rows") or []
            ncols = max(len(headers), max((len(r) for r in rows), default=0), 1)
            t = doc.add_table(rows=1 + len(rows), cols=ncols)
            t.style = "Table Grid"
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            for j in range(ncols):
                cell = t.rows[0].cells[j]
                cell.text = headers[j] if j < len(headers) else ""
                for p in cell.paragraphs:
                    for r in p.runs:
                        _set_doc_font(r, size=10, bold=True)
            for i, row in enumerate(rows, 1):
                for j in range(ncols):
                    cell = t.rows[i].cells[j]
                    cell.text = row[j] if j < len(row) else ""
                    for p in cell.paragraphs:
                        for r in p.runs:
                            _set_doc_font(r, size=9.5)
    path = _unique_path(outdir, spec["filename"])
    doc.save(path)
    return path


def export_pptx(spec, outdir=OUTPUT_DIR):
    prs = Presentation()
    prs.slide_width = PInches(13.333)
    prs.slide_height = PInches(7.5)
    blank = prs.slide_layouts[6]
    # title slide
    s = prs.slides.add_slide(blank)
    tb = s.shapes.add_textbox(PInches(0.9), PInches(2.2), PInches(11.5), PInches(1.2))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run(); r.text = spec.get("title") or "演示文稿"
    r.font.size = PPt(36); r.font.bold = True; r.font.color.rgb = PRGB(0x1F, 0x3A, 0x5F)
    if spec.get("subtitle"):
        tb2 = s.shapes.add_textbox(PInches(0.9), PInches(3.6), PInches(11.5), PInches(0.8))
        p2 = tb2.text_frame.paragraphs[0]
        r2 = p2.add_run(); r2.text = spec["subtitle"]
        r2.font.size = PPt(20); r2.font.color.rgb = PRGB(0x55, 0x65, 0x77)
    for sl in spec["slides"]:
        s = prs.slides.add_slide(blank)
        # top accent bar
        bar = s.shapes.add_shape(1, 0, 0, prs.slide_width, PInches(0.12))
        bar.fill.solid(); bar.fill.fore_color.rgb = PRGB(0x2F, 0x6F, 0x9E); bar.line.fill.background()
        tb = s.shapes.add_textbox(PInches(0.7), PInches(0.45), PInches(11.9), PInches(0.9))
        tf = tb.text_frame; tf.word_wrap = True
        r = tf.paragraphs[0].add_run(); r.text = sl.get("title") or ""
        r.font.size = PPt(26); r.font.bold = True; r.font.color.rgb = PRGB(0x1F, 0x3A, 0x5F)
        if sl.get("bullets"):
            body = s.shapes.add_textbox(PInches(0.9), PInches(1.6), PInches(11.5), PInches(5.2))
            btf = body.text_frame; btf.word_wrap = True
            for i, bullet in enumerate(sl["bullets"]):
                p = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
                p.space_after = PPt(10)
                p.level = 0
                r = p.add_run(); r.text = "• " + bullet
                r.font.size = PPt(20); r.font.color.rgb = PRGB(0x2B, 0x2F, 0x36)
        if sl.get("notes"):
            notes_tf = s.notes_slide.notes_text_frame
            notes_tf.text = sl["notes"]
    path = _unique_path(outdir, spec["filename"])
    prs.save(path)
    return path


def export_xlsx(spec, outdir=OUTPUT_DIR):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="D0D7DE")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    title_fill = PatternFill("solid", fgColor="DCE6F1")
    for idx, sh in enumerate(spec["sheets"]):
        ws = wb.create_sheet(title=sh["name"])
        ncols = len(sh["headers"])
        row = 1
        if sh.get("title"):
            ws.cell(row=1, column=1, value=sh["title"])
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
            c = ws.cell(row=1, column=1)
            c.font = Font(name="微软雅黑", size=14, bold=True, color="1F3A5F")
            c.fill = title_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
            ws.row_dimensions[1].height = 26
            row = 2
        for j, h in enumerate(sh["headers"], 1):
            c = ws.cell(row=row, column=j, value=h)
            c.font = Font(name="微软雅黑", size=10.5, bold=True, color="FFFFFF")
            c.fill = header_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = border
        header_row = row
        ws.row_dimensions[header_row].height = 22
        for i, data_row in enumerate(sh.get("rows", []), 1):
            for j in range(ncols):
                v = data_row[j] if j < len(data_row) else ""
                c = ws.cell(row=header_row + i, column=j + 1, value=v)
                c.font = Font(name="微软雅黑", size=10)
                c.alignment = Alignment(vertical="center", wrap_text=True)
                c.border = border
        widths = sh.get("widths") or []
        for j in range(ncols):
            w = widths[j] if j < len(widths) else max(12, min(40, max(len(str(x)) for x in [sh["headers"][j]] + [r[j] for r in sh.get("rows", []) if len(r) > j]) + 4))
            ws.column_dimensions[get_column_letter(j + 1)].width = w
        ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    path = _unique_path(outdir, spec["filename"])
    wb.save(path)
    return path


def _html_document(title, body):
    body = re.sub(r"(?is)<\s*script.*?>.*?<\s*/\s*script\s*>", "", body)
    body = re.sub(r"(?is)<\s*(?:iframe|object|embed)\b.*?>.*?<\s*/\s*(?:iframe|object)\s*>", "", body)
    body = re.sub(r"(?is)<\s*(?:iframe|embed)\b[^>]*>", "", body)
    body = re.sub(r"(?is)<\s*meta[^>]+http-equiv\s*=\s*['\"]?refresh[^>]*>", "", body)
    body = re.sub(r"(?i)\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", body)
    body = re.sub(r"(?i)javascript:", "", body)
    if re.search(r"(?is)<\s*html", body):
        return body
    safe_title = html_lib.escape(_text(title, 160))
    return ("<!doctype html>\n<html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{safe_title}</title>"
            "<style>body{font-family:'Microsoft YaHei',sans-serif;max-width:920px;margin:32px auto;padding:0 18px;"
            "color:#1c2430;line-height:1.75}h1,h2,h3{color:#1f4e79}table{border-collapse:collapse;width:100%}"
            "td,th{border:1px solid #d7dde6;padding:6px 8px}th{background:#eef4f9}code{background:#f1f4f8;padding:1px 4px}"
            "pre{background:#0f172a;color:#e2e8f0;padding:12px;overflow:auto}</style></head><body>"
            + body + "</body></html>")


def export_md(spec, outdir=OUTPUT_DIR):
    path = _unique_path(outdir, spec["filename"])
    path.write_text(spec["content"], encoding="utf8")
    return path


def export_html(spec, outdir=OUTPUT_DIR):
    path = _unique_path(outdir, spec["filename"])
    path.write_text(_html_document(spec.get("title", ""), spec["html"]), encoding="utf8")
    return path


def export_zip(spec, outdir=OUTPUT_DIR):
    path = _unique_path(outdir, spec["filename"])
    seen = set()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry in spec["files"]:
            name = entry["name"]
            base, dot, ext = name.rpartition(".")
            if not base:
                base, ext = name, "txt"
            candidate = name
            i = 1
            while candidate.lower() in seen:
                candidate = f"{base}_{i}.{ext}" if dot else f"{base}_{i}"
                i += 1
            seen.add(candidate.lower())
            if entry.get("html"):
                data = _html_document("", entry["html"])
            else:
                data = entry.get("md") or entry.get("content") or ""
            zf.writestr(candidate, data.encode("utf8"))
    return path


def export_spec(spec, outdir=None):
    outdir = Path(outdir) if outdir else OUTPUT_DIR
    typ = spec["type"]
    if typ == "docx":
        path = export_docx(spec, outdir)
    elif typ == "pptx":
        path = export_pptx(spec, outdir)
    elif typ == "xlsx":
        path = export_xlsx(spec, outdir)
    elif typ == "md":
        path = export_md(spec, outdir)
    elif typ == "html":
        path = export_html(spec, outdir)
    elif typ == "zip":
        path = export_zip(spec, outdir)
    else:
        raise ValueError("unsupported type")
    title = spec.get("title")
    if not title and typ == "xlsx":
        title = spec["sheets"][0].get("name")
    return dict(name=path.name, url="/outputs/" + urllib.parse.quote(path.name), type=typ, size=path.stat().st_size,
                title=title or path.stem)


def export_from_text(text, outdir=None, allowed_type=None):
    spec = parse_spec(text, allowed_type=allowed_type)
    meta = export_spec(spec, outdir=outdir)
    return spec, meta


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--out", default=str(OUTPUT_DIR))
    args = ap.parse_args()
    spec, meta = export_from_text(Path(args.file).read_text(encoding="utf8"), outdir=args.out)
    print(json.dumps(meta, ensure_ascii=False))
