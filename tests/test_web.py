from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from pathlib import Path

import pymupdf
import pytest

from local_pdf_redaction.web import MAX_UPLOAD_BYTES, parse_multipart, start_server

from helpers import SECRETS, encode_multipart, make_sample_pdf


@pytest.fixture()
def server(tmp_path):
    pdf_path = tmp_path / "sample.pdf"
    make_sample_pdf(pdf_path, with_extras=True)

    httpd, token, _url = start_server(port=0, open_browser=False, capabilities={"allow_quit": True})
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"base": base, "token": token, "pdf": pdf_path, "httpd": httpd}
    finally:
        httpd.shutdown()
        httpd.server_close()
        httpd.job_store.close()


def _request(base, path, *, data=None, headers=None, method=None):
    request = urllib.request.Request(base + path, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as error:
        return error.code, error.read(), dict(error.headers)


def _analyze(server):
    body, content_type = encode_multipart(
        {
            "rules": ["email", "phone_cn", "id_card_cn", "bank_card"],
            "keywords": "PROJECT-SECRET-ALPHA",
        },
        {"file": ("sample.pdf", server["pdf"].read_bytes(), "application/pdf")},
    )
    status, raw, _ = _request(
        server["base"],
        "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    return status, json.loads(raw)


def test_index_requires_token(server) -> None:
    status, _, _ = _request(server["base"], "/")
    assert status == 403

    status, body, headers = _request(server["base"], f"/?token={server['token']}")
    assert status == 200
    assert "Local PDF Redaction" in body.decode("utf-8")
    assert headers.get("X-Content-Type-Options") == "nosniff"


def test_info_reports_version_and_quit_capability(server) -> None:
    status, raw, _ = _request(server["base"], f"/api/info?token={server['token']}")
    payload = json.loads(raw)
    assert status == 200
    assert payload["canQuit"] is True
    assert payload["maxUploadBytes"] == MAX_UPLOAD_BYTES
    assert "ocr" in payload
    assert isinstance(payload["ocr"]["available"], bool)
    assert isinstance(payload["ocr"]["languages"], list)


def test_rejects_foreign_host_header(server) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", server["httpd"].server_address[1], timeout=10)
    connection.request("GET", f"/?token={server['token']}", headers={"Host": "evil.example.com"})
    response = connection.getresponse()
    assert response.status == 403
    connection.close()


def test_analyze_and_apply_redacts_everywhere(server) -> None:
    status, analysis = _analyze(server)
    assert status == 200
    assert len(analysis["hits"]) >= 5
    assert analysis["pageCount"] == 1
    keyword_hits = [hit for hit in analysis["hits"] if hit["rule"] == "keyword"]
    assert keyword_hits
    assert all(hit["keyword"] == "PROJECT-SECRET-ALPHA" for hit in keyword_hits)
    # The local UI can name the keyword, while the UI payload stays masked
    # and exported reports never include the raw keyword value.
    assert all(hit["masked"] == "***" for hit in keyword_hits)

    payload = json.dumps(
        {"jobId": analysis["jobId"], "selectedIds": [hit["id"] for hit in analysis["hits"]]}
    ).encode()
    status, raw, _ = _request(
        server["base"],
        "/api/apply",
        data=payload,
        headers={"Content-Type": "application/json", "X-LPR-Token": server["token"]},
    )
    applied = json.loads(raw)
    assert status == 200
    assert applied["residual"]["attachments_removed"] == 1
    assert applied["residual"]["outline_entries_removed"] == 1
    assert applied["residual"]["annotations_removed"] == 1
    assert applied["residual"]["form_fields_cleared"] == 1

    report = applied["report"]
    serialized = json.dumps(report, ensure_ascii=False)
    for secret in SECRETS.values():
        assert secret not in serialized
    assert "/tmp" not in serialized
    assert report["input_file_name"] == "sample.pdf"

    status, pdf_bytes, headers = _request(server["base"], applied["downloadUrl"])
    assert status == 200
    assert headers.get("Content-Type", "").startswith("application/pdf")
    output = Path(server["pdf"].parent / "out.pdf")
    output.write_bytes(pdf_bytes)

    with pymupdf.open(output) as doc:
        text = "\n".join(page.get_text() for page in doc)
        assert "PUBLIC REFERENCE DOCUMENT" in text
        for secret in SECRETS.values():
            assert secret not in text.replace(" ", "")
        assert doc.metadata.get("title") == ""
        assert doc.get_xml_metadata() == ""
        assert doc.embfile_names() == []

    status, report_bytes, _ = _request(server["base"], applied["reportUrl"])
    assert status == 200
    assert json.loads(report_bytes)["redacted_hits"] == len(analysis["hits"])


def test_apply_rejects_broken_payload(server) -> None:
    status, raw, _ = _request(
        server["base"],
        "/api/apply",
        data=b"{not json",
        headers={"Content-Type": "application/json", "X-LPR-Token": server["token"]},
    )
    assert status == 400
    assert "JSON" in json.loads(raw)["error"]

    status, raw, _ = _request(
        server["base"],
        "/api/apply",
        data=json.dumps({"jobId": "missing", "selectedIds": []}).encode(),
        headers={"Content-Type": "application/json", "X-LPR-Token": server["token"]},
    )
    assert status == 400
    assert "过期" in json.loads(raw)["error"]


def test_rejects_non_pdf_upload(server) -> None:
    body, content_type = encode_multipart(
        {"rules": ["email"]},
        {"file": ("fake.pdf", b"this is not a pdf", "application/pdf")},
    )
    status, raw, _ = _request(
        server["base"],
        "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    assert status == 400
    assert "PDF" in json.loads(raw)["error"]


def test_rejects_wrong_token(server) -> None:
    status, _, _ = _request(
        server["base"],
        "/api/info?token=wrong",
        headers={"X-LPR-Token": "wrong"},
    )
    assert status == 403


def test_rejects_too_large_declared_body(server) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", server["httpd"].server_address[1], timeout=10)
    connection.putrequest("POST", "/api/analyze")
    connection.putheader("X-LPR-Token", server["token"])
    connection.putheader("Content-Type", "multipart/form-data; boundary=x")
    connection.putheader("Content-Length", str(MAX_UPLOAD_BYTES + 1))
    connection.endheaders()
    response = connection.getresponse()
    assert response.status == 413
    connection.close()


def test_expired_job_disappears(server) -> None:
    _, analysis = _analyze(server)
    server["httpd"].job_store.purge_expired(ttl=-1)

    status, _, _ = _request(
        server["base"], f"/api/download?jobId={analysis['jobId']}&token={server['token']}&type=pdf"
    )
    assert status == 404


def test_parse_multipart_handles_utf8_filename() -> None:
    body, content_type = encode_multipart(
        {"rules": ["email"]},
        {"file": ("合同.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    fields, files = parse_multipart(body, content_type)
    assert fields["rules"] == ["email"]
    assert files["file"]["filename"] == "合同.pdf"
    assert files["file"]["content"] == b"%PDF-1.4 fake"

def test_detect_upload_kind_by_magic_and_extension() -> None:
    from local_pdf_redaction.web import detect_upload_kind

    assert detect_upload_kind("a.pdf", b"%PDF-1.7 stuff") == "pdf"
    assert detect_upload_kind("a.png", b"\x89PNG\r\n\x1a\n rest") == "image"
    assert detect_upload_kind("a.jpg", b"\xff\xd8\xff\xe0 rest") == "image"
    assert detect_upload_kind("a.webp", b"RIFFxxxxWEBP") == "image"
    assert detect_upload_kind("a.tif", b"II*\x00 rest") == "image"
    assert detect_upload_kind("a.png", b"not a real image but extension wins") == "image"
    assert detect_upload_kind("a.txt", b"hello") is None


def test_rejects_unsupported_upload_type(server) -> None:
    body, content_type = encode_multipart(
        {"rules": ["email"]},
        {"file": ("notes.txt", b"just text", "text/plain")},
    )
    status, raw, _ = _request(
        server["base"],
        "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    assert status == 400
    assert "图片" in json.loads(raw)["error"]


def test_image_analyze_reports_missing_language_data(server, monkeypatch) -> None:
    from local_pdf_redaction import redactor

    # A valid one-page image; OCR is forced for image jobs and fails cleanly
    # when no language data is available in the test environment.
    image_doc = pymupdf.open()
    image_doc.new_page(width=200, height=100)
    png = image_doc[0].get_pixmap(dpi=72).tobytes("png")
    image_doc.close()

    monkeypatch.setattr(redactor, "ocr_languages", lambda: [])

    body, content_type = encode_multipart(
        {"rules": ["phone_cn"], "ocr": "false"},
        {"file": ("shot.png", png, "image/png")},
    )
    status, raw, _ = _request(
        server["base"],
        "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    assert status == 422
    assert "tessdata" in json.loads(raw)["error"]


def test_non_ascii_token_is_rejected_not_dropped(server) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", int(server["base"].rsplit(":", 1)[1]), timeout=10)
    try:
        connection.request(
            "GET",
            "/api/info",
            headers={"X-LPR-Token": "tökén".encode("utf-8").decode("latin-1")},
        )
        response = connection.getresponse()
        assert response.status == 403
        response.read()
    finally:
        connection.close()

    status, _, _ = _request(server["base"], "/api/info?token=%C3%A9")
    assert status == 403


def test_failed_analyze_leaves_no_job_behind(server) -> None:
    body, content_type = encode_multipart(
        {},
        {"file": ("broken.png", b"not-an-image", "image/png")},
    )
    status, raw, _ = _request(
        server["base"],
        "/api/analyze",
        data=body,
        headers={"Content-Type": content_type, "X-LPR-Token": server["token"]},
    )
    assert status == 400
    store = server["httpd"].job_store
    assert store._jobs == {}
    assert list(store.root.iterdir()) == []


def test_browser_page_close_quits_after_grace(tmp_path) -> None:
    import time

    httpd, token, _url = start_server(
        port=0,
        open_browser=False,
        capabilities={"allow_quit": True, "page_close_grace": 0.2},
    )
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        status, raw, _ = _request(
            base,
            f"/api/bye?token={token}",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        assert status == 200
        assert json.loads(raw)["status"] == "quit-pending"
        assert httpd.quit_event.wait(2.0)
    finally:
        httpd.shutdown()
        httpd.server_close()
        httpd.job_store.close()


def test_reload_cancels_pending_browser_close_quit(tmp_path) -> None:
    import time

    httpd, token, _url = start_server(
        port=0,
        open_browser=False,
        capabilities={"allow_quit": True, "page_close_grace": 0.3},
    )
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        _request(base, f"/api/bye?token={token}", data=b"{}", headers={"Content-Type": "application/json"})
        status, _, _ = _request(base, f"/?token={token}")
        assert status == 200
        time.sleep(0.6)
        assert not httpd.quit_event.is_set()
    finally:
        httpd.shutdown()
        httpd.server_close()
        httpd.job_store.close()


def test_activity_keeps_job_alive_past_ttl(tmp_path, monkeypatch) -> None:
    import time

    from local_pdf_redaction import web as web_module

    store = web_module.JobStore(tmp_path / "jobs")
    job_id, _ = store.create("a.pdf", b"%PDF-1.4", suffix=".pdf")
    old = time.time() - web_module.JOB_TTL_SECONDS - 5
    store._jobs[job_id]["created_at"] = old
    store._jobs[job_id]["last_used_at"] = old
    store.get(job_id)  # user opens the job again -> refreshed
    assert store.purge_expired() == 0
    assert store.get(job_id) is not None
    store._jobs[job_id]["last_used_at"] = old
    assert store.purge_expired() == 1
    store.close()


def test_parse_multipart_keeps_boundary_like_bytes() -> None:
    boundary = "BOUNDARY123"
    content = b"start--BOUNDARY123middle\r\nmore\r\n"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"a.bin\"\r\nContent-Type: application/octet-stream\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    fields, files = parse_multipart(body, f"multipart/form-data; boundary={boundary}")
    assert fields == {}
    assert files["file"]["content"] == content
