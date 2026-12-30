"""Files attached to chat messages: images, PDFs, Office documents and plain text.

An upload is checked from its bytes (never its name or the browser's type), stored in the attachments table,
and referenced from the message by id. The stored message keeps only that reference; the file goes to the
model when the history is built for a call, in the form that provider accepts:

  images        every provider, as an image block (models without vision will refuse them)
  PDFs          the PDF itself to the Anthropic API, which reads text and pages visually; everyone else gets the
                text extracted from it (Hatz refuses PDF document blocks, and OpenAI-style models ignore them),
                plus an image of each page that has little or no text (a scan), rendered at upload
  Office/text   the extracted text, wrapped in a <file> element with the file's name
"""
from __future__ import annotations

import base64
import html
import io
import re
import secrets
import struct
import zipfile
import zlib

from . import db

MAX_FILES = 10  # per message
MAX_IMAGE = int(3.75 * 1024 * 1024)  # Anthropic refuses images over 5 MB once base64-encoded
MAX_DOC = 20 * 1024 * 1024  # PDFs and Office files
MAX_TEXT_FILE = 2 * 1024 * 1024  # plain-text files
MAX_UPLOAD = MAX_DOC
MAX_PDF_PAGES = 100
MAX_CHARS = 400_000  # extracted text kept per file (~100k tokens)
MAX_MESSAGE_BYTES = 24 * 1024 * 1024  # files sent with one model call, before base64; providers cap requests near 32 MB
UNSENT_TTL = 24 * 3600  # uploads never sent with a message are removed after a day
SCAN_TEXT = 40  # a PDF page with an image and fewer characters of text than this is a scan: it is rendered
MAX_RENDERED_PAGES = 20
MAX_RENDERED_BYTES = 12 * 1024 * 1024
RENDER_EDGE = 1568  # longest side in pixels: what Anthropic models read without downscaling

IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpeg", "image/gif": "gif", "image/webp": "webp"}
IMAGE_COST = 1600 * 3  # history budget is counted in characters (~3 per token); an image is ~1.6k tokens
PAGE_COST = 2500 * 3  # a PDF page read visually


class AttachmentError(ValueError):
    pass


# ---------------------------------------------------------------- detection ----
def _image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _decode_text(data: bytes) -> str | None:
    """The file as text, or None if it is binary."""
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):  # regedit exports and some PowerShell output are UTF-16 with a BOM
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                return None
    if b"\x00" in data[:8192]:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    sample = text[:8192]
    control = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\t\r\n\f")
    return None if sample and control / len(sample) > 0.02 else text


_OFFICE = {"word/document.xml": "docx", "xl/workbook.xml": "xlsx", "ppt/presentation.xml": "pptx"}
_OLD_OFFICE = (".doc", ".xls", ".ppt")


def _xml_text(xml: str, para: str, text_tag: str) -> str:
    """Text runs from Office XML without an XML parser: no entity expansion, nothing fetched."""
    xml = re.sub(rf"</{para}>", "\n", xml)
    xml = re.sub(r"<w:tab/>|<a:tab/>", "\t", xml)
    xml = re.sub(r"<w:br/>|<a:br/>", "\n", xml)
    runs = re.findall(rf"<{text_tag}(?:\s[^>]*)?>([^<]*)</{text_tag}>|(\n|\t)", xml)
    return html.unescape("".join(a or b for a, b in runs))


def _office_text(z: zipfile.ZipFile, kind: str) -> str:
    total = sum(i.file_size for i in z.infolist())
    if total > 200 * 1024 * 1024:
        raise AttachmentError("This file expands to more than 200 MB; it can't be read.")

    def read(name: str) -> str:
        return z.read(name).decode("utf-8", errors="replace")

    names = z.namelist()
    if kind == "docx":
        return _xml_text(read("word/document.xml"), "w:p", "w:t")
    if kind == "pptx":
        slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                        key=lambda n: int(re.findall(r"\d+", n)[-1]))
        return "\n".join(f"--- Slide {i} ---\n{_xml_text(read(n), 'a:p', 'a:t').strip()}" for i, n in enumerate(slides, 1))
    # xlsx: each sheet as tab-separated rows; shared strings are looked up, formulas give their cached values
    shared: list[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in re.findall(r"<si>(.*?)</si>", read("xl/sharedStrings.xml"), re.S):
            shared.append(html.unescape("".join(re.findall(r"<t(?:\s[^>]*)?>([^<]*)</t>", si))))
    sheet_names = [html.unescape(n) for n in re.findall(r'<sheet\b[^>]*\bname="([^"]*)"', read("xl/workbook.xml"))]
    sheets = sorted((n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]))
    out = []
    for i, n in enumerate(sheets):
        rows = []
        for row in re.findall(r"<row\b[^>]*>(.*?)</row>", read(n), re.S):
            cells = []
            for attrs, body in re.findall(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", row, re.S):
                t = re.search(r'\bt="([^"]*)"', attrs)
                v = re.search(r"<v>([^<]*)</v>", body or "")
                if t and t.group(1) == "s" and v:
                    idx = int(v.group(1)) if v.group(1).isdigit() else -1
                    cells.append(shared[idx] if 0 <= idx < len(shared) else "")
                elif t and t.group(1) == "inlineStr":
                    cells.append(html.unescape("".join(re.findall(r"<t(?:\s[^>]*)?>([^<]*)</t>", body or ""))))
                else:
                    cells.append(html.unescape(v.group(1)) if v else "")
            rows.append("\t".join(cells).rstrip())
        title = sheet_names[i] if i < len(sheet_names) else f"Sheet {i + 1}"
        out.append(f"--- Sheet: {title} ---\n" + "\n".join(r for r in rows if r))
    return "\n".join(out)


def _png_gray(width: int, height: int, stride: int, buf: bytes) -> bytes:
    """An 8-bit grayscale PNG, encoded here so page rendering needs no imaging library."""
    rows = b"".join(b"\x00" + buf[y * stride: y * stride + width] for y in range(height))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def _render(data: bytes, pages: list[int]) -> list[tuple[int, bytes]]:
    """Images of the given pages (1-based), for models that read images. Best effort: a page that fails is skipped."""
    if not pages:
        return []
    try:
        import pypdfium2 as pdfium  # imported here: only needed for scanned PDFs
        doc = pdfium.PdfDocument(data)
    except Exception:
        return []
    out, total = [], 0
    try:
        for n in pages[:MAX_RENDERED_PAGES]:
            try:
                page = doc[n - 1]
                w, h = page.get_size()
                bm = page.render(scale=min(RENDER_EDGE / max(w, h, 1), 3.0), grayscale=True)
                png = _png_gray(bm.width, bm.height, bm.stride, bytes(bm.buffer))
            except Exception:
                continue
            if total + len(png) > MAX_RENDERED_BYTES or len(png) > MAX_IMAGE:
                break
            total += len(png)
            out.append((n, png))
    finally:
        doc.close()
    return out


def _has_image(obj, depth: int = 0) -> bool:
    """Whether a page (or a form it draws) places an image: what a scanned page is made of."""
    try:
        xobjects = (obj.get("/Resources") or {}).get_object().get("/XObject") or {}
        for ref in xobjects.get_object().values():
            x = ref.get_object()
            if x.get("/Subtype") == "/Image" or (x.get("/Subtype") == "/Form" and depth < 2 and _has_image(x, depth + 1)):
                return True
    except Exception:
        return False
    return False


def _pdf_text(data: bytes) -> tuple[str, int, list[int]]:
    """The text, page by page; the page count; and the pages with (almost) no text."""
    from pypdf import PdfReader  # imported here: only needed when a PDF arrives

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                reader.decrypt("")  # many "protected" PDFs only restrict editing and open without a password
            except Exception:
                raise AttachmentError("This PDF is password-protected. Remove the password and attach it again.")
        pages = len(reader.pages)
    except AttachmentError:
        raise
    except Exception:
        raise AttachmentError("This PDF couldn't be read. It may be damaged.")
    if pages > MAX_PDF_PAGES:
        raise AttachmentError(f"This PDF has {pages} pages; the limit is {MAX_PDF_PAGES}. Split it and attach the part you need.")
    parts, scanned = [], []
    for i, page in enumerate(reader.pages, 1):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        if len(t.strip()) < SCAN_TEXT and _has_image(page):
            scanned.append(i)
        parts.append(f"--- Page {i} ---\n{t.strip()}")
        if sum(len(p) for p in parts) > MAX_CHARS:
            break
    return "\n".join(parts), pages, scanned


def pdf_text(data: bytes) -> str:
    """The text of a PDF the agent opened from the web."""
    text, pages, scanned = _pdf_text(data)
    return _cap(text) + (f"\n[{len(scanned)} of {pages} pages are scans without readable text.]" if scanned else "")


def inspect(data: bytes, name: str) -> dict:
    """Work out what an upload is and what goes to the model. Raises AttachmentError with a message for the user."""
    if not data:
        raise AttachmentError("The file is empty.")
    mime = _image_type(data)
    if mime:
        if len(data) > MAX_IMAGE:
            raise AttachmentError(f"Images can be up to {MAX_IMAGE / 1024 / 1024:.2f} MB. Resize this one or send a screenshot of the part you need.")
        return {"kind": "image", "mime": mime, "text": None, "pages": None, "cost": IMAGE_COST}
    if len(data) > MAX_DOC:
        raise AttachmentError(f"Files can be up to {MAX_DOC // 1024 // 1024} MB.")
    if data[:1024].lstrip().startswith(b"%PDF-") or b"%PDF-" in data[:1024]:
        text, pages, scanned = _pdf_text(data)
        text = _cap(text)
        renders = _render(data, scanned)
        return {"kind": "pdf", "mime": "application/pdf", "text": text, "pages": pages, "renders": renders,
                "cost": max(len(text) + len(renders) * IMAGE_COST, pages * PAGE_COST)}
    if data.startswith(b"PK\x03\x04"):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            kind = next((k for f, k in _OFFICE.items() if f in z.namelist()), None)
            if not kind:
                raise AttachmentError("Zip archives can't be attached. Attach the files inside it instead.")
            text = _cap(_office_text(z, kind))
        except AttachmentError:
            raise
        except Exception:
            raise AttachmentError("This file couldn't be read. It may be damaged.")
        mime = {"docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}[kind]
        return {"kind": "document", "mime": mime, "text": text, "pages": None, "cost": len(text)}
    if name.lower().endswith(_OLD_OFFICE) or data.startswith(b"\xd0\xcf\x11\xe0"):
        raise AttachmentError("Older Office files (.doc, .xls, .ppt) can't be read. Save it as .docx, .xlsx or .pptx first.")
    text = _decode_text(data)
    if text is None:
        raise AttachmentError("This type of file can't be attached. Images, PDFs, Word, Excel, PowerPoint and text files can.")
    if len(data) > MAX_TEXT_FILE:
        raise AttachmentError(f"Text files can be up to {MAX_TEXT_FILE // 1024 // 1024} MB. Attach the part you need.")
    text = _cap(text.replace("\r\n", "\n"))
    return {"kind": "text", "mime": "text/plain", "text": text, "pages": None, "cost": len(text)}


def _cap(text: str) -> str:
    if len(text) <= MAX_CHARS:
        return text
    return text[:MAX_CHARS] + f"\n[... cut: the file has more text than the {MAX_CHARS:,} characters sent to the model]"


def clean_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", (name or "").strip())[-120:].strip(" .")
    return name or "file"


# ---------------------------------------------------------------- storage ----
def save(data: bytes, name: str, owner_id: int) -> dict:
    info = inspect(data, name)
    aid = secrets.token_urlsafe(18)
    name = clean_name(name)
    db.ex("DELETE FROM attachments WHERE conversation_id IS NULL AND created_at < ?", (db.now() - UNSENT_TTL,))
    db.ex("INSERT INTO attachments(id, owner_id, name, mime, kind, size, data, text, pages, cost, created_at) "
          "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
          (aid, owner_id, name, info["mime"], info["kind"], len(data), data, info["text"], info["pages"],
           info["cost"], db.now()))
    for page, png in info.get("renders") or []:
        db.ex("INSERT INTO attachment_pages(attachment_id, page, data) VALUES(?,?,?)", (aid, page, png))
    return ref(db.one("SELECT * FROM attachments WHERE id=?", (aid,)))


def ref(row: dict) -> dict:
    """The block stored in the message, and what the UI shows."""
    out = {"type": "attachment", "id": row["id"], "name": row["name"], "kind": row["kind"], "mime": row["mime"],
           "size": row["size"], "cost": row["cost"]}
    if row.get("pages"):
        out["pages"] = row["pages"]
        scanned = db.one("SELECT count(*) AS n FROM attachment_pages WHERE attachment_id=?", (row["id"],))["n"]
        if scanned:
            out["scanned_pages"] = scanned
    return out


def claim(ids: list, owner_id: int, conversation_id: int) -> list[dict]:
    """Bind uploads to the conversation they are sent in. Only the uploader's own files, sent once."""
    if not isinstance(ids, list) or len(ids) > MAX_FILES:
        raise AttachmentError(f"Up to {MAX_FILES} files can go with one message.")
    refs, total = [], 0
    for aid in dict.fromkeys(ids):
        row = db.one("SELECT * FROM attachments WHERE id=? AND owner_id=?", (aid, owner_id)) if isinstance(aid, str) else None
        if not row or row["conversation_id"] not in (None, conversation_id):
            raise AttachmentError("An attached file is no longer available. Attach it again.")
        total += row["size"]
        refs.append(ref(row))
    if total > MAX_MESSAGE_BYTES:
        raise AttachmentError(f"The files in one message can add up to {MAX_MESSAGE_BYTES // 1024 // 1024} MB.")
    for r in refs:
        db.ex("UPDATE attachments SET conversation_id=? WHERE id=?", (conversation_id, r["id"]))
    return refs


def release(refs: list, conversation_id: int, keep: bool) -> None:
    """The files of a message taken back before the agent read it: loose again so they can be sent (keep), or gone.
    A file that an earlier message in the chat also uses stays as it is."""
    for r in refs:
        if db.one("SELECT 1 AS x FROM messages WHERE conversation_id=? AND instr(content, ?) > 0 "
                  "UNION SELECT 1 FROM queued_messages WHERE conversation_id=? AND instr(files, ?) > 0",
                  (conversation_id, r["id"], conversation_id, r["id"])):
            continue
        if keep:
            db.ex("UPDATE attachments SET conversation_id=NULL, created_at=? WHERE id=?", (db.now(), r["id"]))
        else:
            db.ex("DELETE FROM attachments WHERE id=? AND conversation_id=?", (r["id"], conversation_id))


# ---------------------------------------------------------------- model input ----
def _file_text(row: dict, rendered: list[int] | None = None) -> str:
    label = {"pdf": "PDF", "document": "document", "text": "file"}.get(row["kind"], "file")
    body = row["text"] or ""
    if rendered:
        body += (f"\n[Page{'s' if len(rendered) > 1 else ''} {', '.join(map(str, rendered))} "
                 f"{'have' if len(rendered) > 1 else 'has'} little or no text (scanned); "
                 f"{'their images follow' if len(rendered) > 1 else 'its image follows'}, in order.]")
    elif row["kind"] == "pdf" and not re.sub(r"--- Page \d+ ---", "", body).strip():
        body = ("[This PDF has no text layer (it is probably scanned) and its pages couldn't be rendered. "
                "Attach screenshots of the pages instead.]")
    return f'<file name="{html.escape(row["name"])}" type="{label}">\n{body}\n</file>'


def expand(messages: list[dict], native_pdf: bool, vision: bool = True) -> list[dict]:
    """Replace attachment references with blocks the model can read (Anthropic block shapes; the other
    providers' converters translate image blocks). Older files beyond the per-call size cap are named, not sent."""
    ids = [b["id"] for m in messages if isinstance(m.get("content"), list)
           for b in m["content"] if isinstance(b, dict) and b.get("type") == "attachment"]
    if not ids:
        return messages
    marks = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in db.q(f"SELECT * FROM attachments WHERE id IN ({marks})", tuple(ids))}  # nosec B608: placeholders only
    pages: dict[str, list[dict]] = {}
    if vision and not native_pdf:
        for p in db.q(f"SELECT * FROM attachment_pages WHERE attachment_id IN ({marks}) ORDER BY page", tuple(ids)):  # nosec B608
            pages.setdefault(p["attachment_id"], []).append(p)
    budget, keep = MAX_MESSAGE_BYTES, set()
    for aid in reversed(ids):  # the newest files win
        r = rows.get(aid)
        size = r["size"] if r and (r["kind"] == "image" or (r["kind"] == "pdf" and native_pdf)) else 0
        size += sum(len(p["data"]) for p in pages.get(aid, []))
        if r and size <= budget:
            budget -= size
            keep.add(aid)
    out = []
    for m in messages:
        if not isinstance(m.get("content"), list) or not any(
                isinstance(b, dict) and b.get("type") == "attachment" for b in m["content"]):
            out.append(m)
            continue
        files, rest = [], []
        for b in m["content"]:
            if not (isinstance(b, dict) and b.get("type") == "attachment"):
                rest.append(b)
                continue
            r = rows.get(b["id"])
            if not r:
                files.append({"type": "text", "text": f"[{b.get('name', 'A file')} was attached here; it has since been deleted.]"})
            elif b["id"] not in keep:
                files.append({"type": "text", "text": f"[{r['name']} was attached earlier; it is left out of this request to stay within the size limit.]"})
            elif r["kind"] == "image":
                files.append({"type": "image", "source": {"type": "base64", "media_type": r["mime"],
                                                          "data": base64.b64encode(r["data"]).decode()}})
            elif r["kind"] == "pdf" and native_pdf:
                files.append({"type": "document", "title": r["name"],
                              "source": {"type": "base64", "media_type": "application/pdf",
                                         "data": base64.b64encode(r["data"]).decode()}})
            else:
                rendered = pages.get(b["id"], [])
                files.append({"type": "text", "text": _file_text(r, [p["page"] for p in rendered])})
                files += [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                       "data": base64.b64encode(p["data"]).decode()}} for p in rendered]
        # Tool results must lead a user message; then the files, then the question (as Anthropic recommends).
        results = [b for b in rest if isinstance(b, dict) and b.get("type") == "tool_result"]
        out.append({**m, "content": results + files + [b for b in rest if b not in results]})
    return out


def placeholder(b: dict) -> dict:
    """What an attachment becomes when older context is trimmed."""
    return {"type": "text", "text": f"[{b.get('name', 'A file')} was attached earlier; left out to save context.]"}
