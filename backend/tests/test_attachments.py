"""Files attached to chat messages.  python -m tests.test_attachments   (from backend/)

Covers what each file type becomes, who may upload, read and send a file, the size limits (including a chunked
body with no Content-Length), and real turns through the Chat Completions and Hatz (Anthropic) adapters against
mock servers that record what the model would receive.
"""
import base64
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PORT = free_port()
os.environ.update(SECRET_KEY="a" * 40, ADMIN_PASSWORD="first-admin-pass-1", DATA_DIR=tempfile.mkdtemp(prefix="hz-att-"),
                  COOKIE_SECURE="false", REQUIRE_MFA="false", ADMIN_ALLOWED_CIDRS="", ALLOW_INSECURE_AGENT="true",
                  HATZ_API_KEY="", HATZ_BASE_URL=f"http://127.0.0.1:{PORT}/v1")

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import attachments, db, providers  # noqa: E402
from app.agent import runners  # noqa: E402
from app.main import app  # noqa: E402

ORIGIN = {"origin": "http://testserver"}
mock = FastAPI()
seen: dict[str, list] = {"chat": [], "hatz": []}


@mock.get("/v1/models")
def models():
    return {"data": [{"id": "gpt-mock", "object": "model"}]}


@mock.post("/v1/chat/completions")
async def chat(req: Request):
    seen["chat"].append(await req.json())

    async def gen():
        yield f"data: {json.dumps({'choices': [{'delta': {'content': 'Read them.'}, 'finish_reason': 'stop'}]})}\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@mock.post("/v1/anthropic/v1/messages")
async def hatz(req: Request):
    body = await req.json()
    if body.get("stream"):
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "no streaming"}}, 400)
    seen["hatz"].append(body)
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "mock", "stop_reason": "end_turn",
            "stop_sequence": None, "content": [{"type": "text", "text": "Seen."}],
            "usage": {"input_tokens": 10, "output_tokens": 2}}


# ---------------------------------------------------------------- sample files ----
def png(w=8, h=4):
    rows = b"".join(b"\x00" + b"\xff\x00\x00" * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def pdf(text, pages=1):
    stream = f"BT /F1 18 Tf 50 700 Td ({text}) Tj ET".encode()
    kids = " ".join(f"{3 + i} 0 R" for i in range(pages))
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode()]
    content, font = 3 + pages, 4 + pages
    objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
             f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()] * pages
    objs += [b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


def scanned_pdf(w=60, h=80):
    """A one-page PDF that is only an image (a gray box): what a scanner makes."""
    pixels = zlib.compress(bytes([200]) * (w * h))
    img = (f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceGray /BitsPerComponent 8 "
           f"/Filter /FlateDecode /Length {len(pixels)} >>\nstream\n").encode() + pixels + b"\nendstream"
    draw = b"q 300 400 0 0 100 100 cm /Im1 Do Q"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /XObject << /Im1 5 0 R >> >> >>",
            b"<< /Length " + str(len(draw)).encode() + b" >>\nstream\n" + draw + b"\nendstream", img]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()


def office(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


DOCX = office({"word/document.xml": '<w:document><w:body><w:p><w:r><w:t>Backup job</w:t></w:r><w:r><w:t xml:space="preserve"> failed &amp; retried</w:t></w:r></w:p>'
                                    "<w:p><w:r><w:t>Second line</w:t></w:r></w:p></w:body></w:document>"})
XLSX = office({"xl/workbook.xml": '<workbook><sheets><sheet name="Disks" sheetId="1"/></sheets></workbook>',
               "xl/sharedStrings.xml": "<sst><si><t>Volume</t></si><si><t>Free GB</t></si><si><t>C:</t></si></sst>",
               "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
                                           '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>12.5</v></c></row>'
                                           '<row r="3"><c r="A3" t="inlineStr"><is><t>D:</t></is></c><c r="B3"><f>1+1</f><v>2</v></c></row></sheetData></worksheet>'})
PPTX = office({"ppt/presentation.xml": "<p:presentation/>",
               "ppt/slides/slide2.xml": "<p:sld><a:p><a:r><a:t>Rollback plan</a:t></a:r></a:p></p:sld>",
               "ppt/slides/slide1.xml": "<p:sld><a:p><a:r><a:t>Patch window</a:t></a:r></a:p></p:sld>"})


def check_inspect():
    i = attachments.inspect(png(), "x.bin")  # the name doesn't matter, the bytes do
    assert i["kind"] == "image" and i["mime"] == "image/png", i
    i = attachments.inspect(pdf("The code word is HELIOTROPE."), "a.pdf")
    assert i["kind"] == "pdf" and i["pages"] == 1 and "HELIOTROPE" in i["text"], i
    assert attachments.inspect(pdf("x", pages=3), "b.pdf")["pages"] == 3
    assert not i["renders"]  # a page of text is not a scan, however short
    s = attachments.inspect(scanned_pdf(), "scan.pdf")
    assert [p for p, _ in s["renders"]] == [1] and s["renders"][0][1].startswith(b"\x89PNG"), s["renders"]
    assert attachments._image_type(s["renders"][0][1]) == "image/png" and s["cost"] >= attachments.IMAGE_COST
    try:
        attachments.inspect(pdf("x", pages=101), "big.pdf")
        raise AssertionError("101 pages accepted")
    except attachments.AttachmentError as e:
        assert "101 pages" in str(e)
    t = attachments.inspect(DOCX, "r.docx")
    assert t["kind"] == "document" and t["text"].splitlines() == ["Backup job failed & retried", "Second line"], t
    t = attachments.inspect(XLSX, "d.xlsx")["text"]
    assert t.splitlines() == ["--- Sheet: Disks ---", "Volume\tFree GB", "C:\t12.5", "D:\t2"], t
    t = attachments.inspect(PPTX, "p.pptx")["text"]
    assert t.index("Patch window") < t.index("Rollback plan") and "--- Slide 2 ---" in t, t  # slide order, not zip order
    assert attachments.inspect(b"Get-Service | Where Status -eq 'Stopped'\r\n", "q.ps1")["text"] == "Get-Service | Where Status -eq 'Stopped'\n"
    reg = "\ufeffWindows Registry Editor Version 5.00\r\n[HKEY_LOCAL_MACHINE\\SOFTWARE\\X]\r\n".encode("utf-16-le")
    assert attachments.inspect(reg, "x.reg")["text"].startswith("Windows Registry Editor")
    assert attachments.inspect("café".encode("cp1252"), "l.log")["text"] == "café"
    for data, name, words in [(bytes(range(256)) * 40, "a.exe", "can't be attached"),
                              (office({"readme.txt": "x"}), "a.zip", "Zip archives"),
                              (b"\xd0\xcf\x11\xe0" + b"\x00" * 600, "old.doc", "Older Office files"),
                              (png() + b"\x00" * attachments.MAX_IMAGE, "huge.png", "Images can be up to"),
                              (b"a" * (attachments.MAX_TEXT_FILE + 1), "big.txt", "Text files can be up to"),
                              (b"", "empty.txt", "empty"),
                              (b"%PDF-1.4\nnot really", "bad.pdf", "couldn't be read")]:
        try:
            attachments.inspect(data, name)
            raise AssertionError(f"{name} accepted")
        except attachments.AttachmentError as e:
            assert words in str(e), (name, str(e))
    long = attachments.inspect(b"x" * (attachments.MAX_CHARS + 10), "long.txt")["text"]
    assert len(long) < attachments.MAX_CHARS + 200 and long.endswith("characters sent to the model]")
    assert attachments.clean_name("../../etc/pass\x00wd") == "_.._etc_pass_wd" and attachments.clean_name("  ") == "file"


def check_converters():
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
    msgs = [{"role": "user", "content": [img, {"type": "text", "text": "what is this?"}]}]
    chat = providers._to_chat("sys", msgs)
    assert chat[1] == {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}},
                                                   {"type": "text", "text": "what is this?"}]}, chat
    assert providers._to_chat("sys", [{"role": "user", "content": [{"type": "text", "text": "hi"}]}])[1]["content"] == "hi"
    conv = providers._to_converse(msgs)
    assert conv[0]["content"][0] == {"image": {"format": "jpeg", "source": {"bytes": "QUJD"}}}, conv
    resp = providers._to_responses(msgs)
    assert resp[0]["content"] == [{"type": "input_image", "image_url": "data:image/jpeg;base64,QUJD"},
                                  {"type": "input_text", "text": "what is this?"}], resp


def login(c, user, pw):
    assert c.post("/api/login", json={"username": user, "password": pw}).status_code == 200
    return c


def new_user(admin, name, role="operator"):
    r = admin.post("/api/users", json={"username": name, "role": role})
    assert r.status_code == 200, r.text
    c = TestClient(app)
    c.__enter__()
    login(c, name, r.json()["temporary_password"])
    assert c.post("/api/password", json={"current": r.json()["temporary_password"], "new": f"{name}-real-pass-1"}).status_code == 200
    return c


def upload(c, data, name):
    return c.post(f"/api/attachments?name={name}", content=data, headers={**ORIGIN, "content-type": "application/octet-stream"})


def turn(c, cid, text, files=()):
    with c.websocket_connect(f"/ws/conversations/{cid}", headers=ORIGIN) as ws:
        ws.receive_json()
        ws.send_json({"type": "user_message", "text": text, "attachments": list(files)})
        events = []
        while True:
            ev = ws.receive_json()
            events.append(ev)
            if ev["type"] in ("turn_end",) or (ev["type"] == "error" and not any(e["type"] == "turn_start" for e in events)):
                return events


def main():
    check_inspect()
    check_converters()
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    with TestClient(app) as admin:
        login(admin, "admin", "first-admin-pass-1")
        alice, bob, vera = new_user(admin, "alice"), new_user(admin, "bob"), new_user(admin, "vera", "viewer")
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "openai", "label": "OpenAI",
                                                           "api_key": "sk", "base_url": f"http://127.0.0.1:{PORT}/v1"})
        openai_id = r.json()["id"]
        r = admin.post("/api/providers/connections", json={"scope": "shared", "kind": "hatz", "api_key": "hz"})
        assert r.status_code == 200, r.text
        hatz_id = r.json()["id"]

        # ---- uploading: operators only, same-site only, size capped with and without Content-Length
        assert upload(vera, png(), "v.png").status_code == 403
        assert alice.post("/api/attachments?name=x.png", content=png(), headers={"origin": "https://evil.example"}).status_code == 403
        r = upload(alice, b"\x00\x01binary" * 100, "tool.exe")
        assert r.status_code == 400 and "can't be attached" in r.json()["detail"], r.text
        big = b"a" * (attachments.MAX_UPLOAD + 10_000)
        assert upload(alice, big, "big.txt").status_code == 413

        def chunks():
            for _ in range(22):
                yield b"a" * (1024 * 1024)
        assert alice.post("/api/attachments?name=c.txt", content=chunks(), headers=ORIGIN).status_code == 413
        assert alice.post("/api/conversations", content=chunks(), headers={**ORIGIN, "content-type": "application/json"}).status_code == 413

        refs = {}
        for name, data in [("screen.png", png()), ("report.pdf", pdf("The code word is HELIOTROPE.")), ("notes.docx", DOCX),
                           ("errors.log", b"Event 7031: The Print Spooler service terminated unexpectedly.")]:
            r = upload(alice, data, name)
            assert r.status_code == 200, r.text
            refs[name] = r.json()
        assert refs["screen.png"]["kind"] == "image" and refs["report.pdf"]["pages"] == 1
        assert "data" not in refs["screen.png"] and "text" not in refs["report.pdf"]
        aid = refs["screen.png"]["id"]

        # ---- reading: the uploader, and once sent, whoever may read the chat
        assert bob.get(f"/api/attachments/{aid}").status_code == 404
        assert admin.get(f"/api/attachments/{aid}").status_code == 404  # not sent anywhere yet
        r = alice.get(f"/api/attachments/{aid}")
        assert r.status_code == 200 and r.content == png() and r.headers["content-type"] == "image/png"
        assert r.headers["content-disposition"] == "inline" and r.headers["x-content-type-options"] == "nosniff"
        r = alice.get(f"/api/attachments/{refs['report.pdf']['id']}")
        assert r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment;")
        assert alice.get(f"/api/attachments/{aid}?download=true").headers["content-type"] == "application/octet-stream"

        # ---- a turn through Chat Completions: the image as a part, the files as text, the question last
        conv = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": openai_id}).json()
        events = turn(alice, conv["id"], "What failed?", [r["id"] for r in refs.values()])
        assert not [e for e in events if e["type"] == "error"], events
        user = [m for m in seen["chat"][-1]["messages"] if m["role"] == "user"][-1]["content"]
        assert user[0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png()).decode()}}, user[0]
        text = user[1]["text"]
        assert '<file name="report.pdf" type="PDF">' in text and "HELIOTROPE" in text, text
        assert '<file name="notes.docx" type="document">' in text and "Backup job failed & retried" in text
        assert "Print Spooler" in text and text.endswith("What failed?"), text
        stored = alice.get(f"/api/conversations/{conv['id']}").json()["messages"][0]["content"]
        assert [b["type"] for b in stored] == ["attachment"] * 4 + ["text"] and "data" not in json.dumps(stored)
        assert len(json.dumps(stored)) < 2000  # references only; the files stay in their own table

        # sent: the admin and the chat's owner may read it; bob still may not
        assert admin.get(f"/api/attachments/{aid}").status_code == 200
        assert bob.get(f"/api/attachments/{aid}").status_code == 404
        assert alice.delete(f"/api/attachments/{aid}").status_code == 200 and alice.get(f"/api/attachments/{aid}").status_code == 200  # sent files stay

        # ---- sending: only your own unsent files (or files already in this chat), at most ten
        mine = upload(alice, png(), "again.png").json()["id"]
        ev = turn(bob, bob.post("/api/conversations", json={"model": "gpt-mock", "connection_id": openai_id}).json()["id"], "hi", [mine])
        assert ev[-1]["type"] == "error" and "no longer available" in ev[-1]["message"], ev
        other = alice.post("/api/conversations", json={"model": "gpt-mock", "connection_id": openai_id}).json()
        ev = turn(alice, other["id"], "reuse", [aid])
        assert ev[-1]["type"] == "error" and "no longer available" in ev[-1]["message"], ev
        ev = turn(alice, other["id"], "many", [mine] * 3 + [f"x{i}" for i in range(10)])
        assert ev[-1]["type"] == "error" and "Up to 10 files" in ev[-1]["message"], ev
        ev = turn(alice, other["id"], "", "not-a-list")
        assert ev[-1]["type"] == "error", ev
        n = len(seen["chat"])
        events = turn(alice, other["id"], "", [mine])  # a file alone, no text, is a message
        assert len(seen["chat"]) == n + 1 and alice.get(f"/api/conversations/{other['id']}").json()["title"] == "again.png"

        # unsent uploads can be withdrawn by their owner only
        spare = upload(alice, b"scratch", "s.txt").json()["id"]
        assert bob.delete(f"/api/attachments/{spare}").status_code == 200 and alice.get(f"/api/attachments/{spare}").status_code == 200
        assert alice.delete(f"/api/attachments/{spare}").status_code == 200 and alice.get(f"/api/attachments/{spare}").status_code == 404

        # ---- a turn through Hatz: the image as an Anthropic block, the PDF as text (Hatz refuses PDF documents)
        hconv = alice.post("/api/conversations", json={"model": "anthropic.claude-sonnet-mock", "connection_id": hatz_id}).json()
        img, doc = upload(alice, png(), "h.png").json()["id"], upload(alice, pdf("Hatz sees HELIOTROPE"), "h.pdf").json()["id"]
        events = turn(alice, hconv["id"], "Look", [img, doc])
        assert not [e for e in events if e["type"] == "error"], events
        content = seen["hatz"][-1]["messages"][-1]["content"]
        assert [b["type"] for b in content] == ["image", "text", "text"], content
        assert content[0]["source"] == {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png()).decode()}
        assert "Hatz sees HELIOTROPE" in content[1]["text"] and content[2]["text"].endswith(" UTC] Look")

        # a scanned PDF reaches Hatz as its (empty) text, a note, and an image of the page
        scan = upload(alice, scanned_pdf(), "scan.pdf").json()
        assert scan["scanned_pages"] == 1, scan
        turn(alice, hconv["id"], "And this scan", [scan["id"]])
        content = seen["hatz"][-1]["messages"][-1]["content"]
        assert [b["type"] for b in content] == ["text", "image", "text"], content
        assert "Page 1 has little or no text (scanned); its image follows" in content[0]["text"]
        assert content[1]["source"]["media_type"] == "image/png"

        # the Anthropic API itself gets the PDF as a document
        msgs = attachments.expand([{"role": "user", "content": [attachments.ref(db.one("SELECT * FROM attachments WHERE id=?", (doc,)))]}], True)
        assert msgs[0]["content"][0]["type"] == "document" and msgs[0]["content"][0]["title"] == "h.pdf"

        # ---- context trimming: older files give way first; the current question's files always go
        r = runners.get(hconv["id"])
        r.messages = None
        r._load()
        r._append("assistant", [{"type": "text", "text": "ok"}])
        newer = upload(alice, png(), "new.png").json()
        alice_id = db.one("SELECT id FROM users WHERE username='alice'")["id"]
        attachments.claim([newer["id"]], alice_id, hconv["id"])
        r._append("user", [newer, {"type": "text", "text": "and this one"}])
        conn = providers.resolve(hatz_id, alice_id)
        real = providers.context_window
        providers.context_window = lambda c, m: 1500  # ~4,500 characters: room for one image, not three
        try:
            sent = r._context_messages(r.conv(), conn, "anthropic.claude-sonnet-mock")
        finally:
            providers.context_window = real
        first, last = sent[0]["content"], sent[-1]["content"]
        assert all(b["type"] == "text" for b in first) and "left out to save context" in first[0]["text"], first
        assert last[0]["type"] == "image" and last[-1]["text"] == "and this one", last

        # ---- deleting the chat deletes its files; deleting a user removes their unsent uploads
        assert alice.delete(f"/api/conversations/{hconv['id']}").status_code == 200
        assert db.one("SELECT count(*) AS n FROM attachments WHERE conversation_id=?", (hconv["id"],))["n"] == 0
        upload(bob, b"bob's note", "b.txt")
        bob_id = db.one("SELECT id FROM users WHERE username='bob'")["id"]
        assert admin.delete(f"/api/users/{bob_id}", headers=ORIGIN).status_code == 200
        assert db.one("SELECT count(*) AS n FROM attachments WHERE owner_id=?", (bob_id,))["n"] == 0

        # unsent uploads older than a day are cleared on the next upload
        db.ex("UPDATE attachments SET created_at=0 WHERE id=?", (mine,))
        old = upload(alice, b"stale", "old.txt").json()["id"]
        db.ex("UPDATE attachments SET created_at=0, conversation_id=NULL WHERE id=?", (old,))
        upload(alice, b"fresh", "f.txt")
        assert not db.one("SELECT id FROM attachments WHERE id=?", (old,))
        assert db.one("SELECT id FROM attachments WHERE id=?", (mine,))  # sent: kept with its chat

    server.should_exit = True
    print("attachments: all checks passed")


if __name__ == "__main__":
    main()
