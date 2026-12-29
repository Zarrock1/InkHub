import socket
import pytest
from fastapi.testclient import TestClient
from server import app


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("INK_DB", str(tmp_path / "test.db"))
    with app.database() as db:
        db.execute("INSERT INTO devices VALUES(?,?)", (app.digest("test"), "reader"))
    return TestClient(app.app, headers={"Authorization": "Bearer test"})


def test_device(api):
    assert api.get("/library", headers={"Authorization": "Bearer wrong"}).status_code == 401
    with app.database() as db:
        db.execute("DELETE FROM devices")
    assert api.get("/library").status_code == 401


def test_html(api):
    payload = {"html": "<title>Книга</title><article>Текст<script>bad</script><nav>menu</nav></article>"}
    assert api.post("/articles", json=payload).status_code == 201
    assert api.get("/library").text == "1\t0\t0\t0\tКнига\n"
    assert api.get("/articles/1").text == "Текст"


def test_progress(api):
    api.post("/articles", json={"title": "Сон\nночь", "text": "абв"})
    path = "/progress/1?revision=0&offset=2&favorite=1"
    assert api.post(path, content=b"").status_code == 200
    assert api.post(path, content=b"").status_code == 409
    assert api.get("/library").text == "1\t2\t1\t1\tСон ночь\n"
    assert api.post(path.replace("offset=2", "offset=7").replace("revision=0", "revision=1"),
                    content=b"").status_code == 409


@pytest.mark.parametrize("url", ["http://localhost", "https://127.0.0.1", "https://10.1.1.1",
                                "https://169.254.169.254", "https://[::1]", "https://a@b",
                                "https://192.168.1.1", "https://8.8.8.8:8080"])
def test_private(api, url):
    assert api.post("/articles", json={"url": url}).status_code == 422


def test_dns(api, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("127.0.0.1", 443))])
    assert api.post("/articles", json={"url": "https://example.org"}).status_code == 422


def test_limit(api):
    assert api.post("/articles", json={"text": "x"*2000000}).status_code == 413


def test_missing(api):
    assert api.get("/articles/123").status_code == 404
    assert api.post("/articles", json={}).status_code == 422


def test_utf8_offset(api):
    api.post("/articles", json={"text": "абв"})
    assert api.post("/progress/1?revision=0&offset=1&favorite=0", content=b"").status_code == 422


def test_search_and_export(api):
    import io
    import zipfile
    from xml.etree import ElementTree
    api.post("/articles", json={"title": "a & b", "text": "<script>текст</script>"})
    assert api.get("/library?q=текст").text.endswith("a & b\n")
    assert api.get("/library?q=нет").text == ""
    with zipfile.ZipFile(io.BytesIO(api.get("/epub/1").content)) as book:
        assert book.namelist()[0] == "mimetype"
        assert book.getinfo("mimetype").compress_type == 0
        for path in book.namelist()[1:]:
            ElementTree.fromstring(book.read(path))
        assert b"<script>" not in book.read("article.xhtml")


def test_ui(api):
    assert api.get("/").status_code == 200
    assert api.get("/ui.js").status_code == 200
    assert "frame-ancestors 'none'" in api.get("/").headers["content-security-policy"]
