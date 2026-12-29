import hashlib
import html
import io
import zipfile
import http.client
import ipaddress
import os
import secrets
import socket
import sqlite3
import ssl
import time
from contextlib import closing, contextmanager
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response, FileResponse
from pathlib import Path
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
LIMIT = 2_000_000


@contextmanager
def database():
    with closing(sqlite3.connect(os.environ.get("INK_DB", "ink.db"))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS devices(hash TEXT PRIMARY KEY, label TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS articles(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, url TEXT, body TEXT,
            position INTEGER DEFAULT 0, revision INTEGER DEFAULT 0, favorite INTEGER DEFAULT 0)""")
        db.execute("CREATE TABLE IF NOT EXISTS rate(hash TEXT PRIMARY KEY, minute INTEGER, count INTEGER)")
        yield db


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def authorize(header):
    key = digest(header.removeprefix("Bearer "))
    with database() as db:
        if not header.startswith("Bearer ") or not db.execute(
                "SELECT 1 FROM devices WHERE hash=?", (key,)).fetchone():
            raise HTTPException(401)
        minute = int(time.time()) // 60
        count, = db.execute("""INSERT INTO rate VALUES(?,?,1)
            ON CONFLICT(hash) DO UPDATE SET count=CASE WHEN minute=excluded.minute
            THEN count+1 ELSE 1 END, minute=excluded.minute RETURNING count""", (key, minute)).fetchone()
        if count > 180:
            raise HTTPException(429)


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path not in ("/health", "/", "/ui.js"):
        try:
            await run_in_threadpool(authorize, request.headers.get("authorization", ""))
        except HTTPException as error:
            return Response(status_code=error.status_code)
        if request.method == "POST":
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 8 or int(size) > LIMIT:
                return Response(status_code=413)
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self'; form-action 'none'; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer"})
    return response


@app.get("/health")
def health():
    return {"ok": True}


def target(url):
    if any(ord(c) < 33 or c == "\\" for c in url):
        raise ValueError()
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.port not in (443, None):
        raise ValueError()
    return parts


def fetch(url):
    deadline = time.monotonic() + 20
    for _ in range(5):
        parts = target(url)
        host = parts.hostname.encode("idna").decode()
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        ip = ipaddress.ip_address(addresses[0][4][0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.version != 4:
            raise ValueError()
        # Pin the TCP address while retaining the original TLS hostname.
        conn = http.client.HTTPSConnection(host, timeout=6, context=ssl.create_default_context())
        conn._create_connection = lambda addr, timeout, source: socket.create_connection((str(ip), 443), timeout)
        with closing(conn):
            conn.request("GET", (parts.path or "/") + ("?" + parts.query if parts.query else ""),
                         headers={"User-Agent": "InkHub/0.2", "Accept-Encoding": "identity"})
            reply = conn.getresponse()
            if time.monotonic() > deadline:
                raise ValueError()
            if reply.status in (301, 302, 303, 307, 308):
                url = urljoin(url, reply.getheader("Location", ""))
                continue
            if reply.status != 200 or reply.headers.get_content_type() not in ("text/html", "text/plain"):
                raise ValueError()
            data = bytearray()
            while chunk := reply.read1(65536):
                data.extend(chunk)
                if len(data) > LIMIT or time.monotonic() > deadline:
                    raise ValueError()
            return data.decode(reply.headers.get_content_charset() or "utf-8", "replace")
    raise ValueError()


class Article(BaseModel):
    url: str = Field("", max_length=4096)
    title: str = Field("", max_length=500)
    text: str = ""
    html: str = ""


@app.post("/articles", status_code=201)
def submit(article: Article):
    title, body = article.title, article.text
    try:
        if article.url:
            target(article.url)
        if not body:
            source = article.html or fetch(article.url)
            soup = BeautifulSoup(source, "html.parser")
            for tag in soup.select("script,style,nav,footer,aside,form,iframe,noscript"):
                tag.decompose()
            title = title or (soup.title.get_text(strip=True) if soup.title else "")
            root = soup.find("article") or soup.find("main") or soup.body or soup
            body = root.get_text("\n", strip=True)
    except (ValueError, OSError, LookupError, http.client.HTTPException, RecursionError):
        raise HTTPException(422, "Ошибка загрузки")
    body = body.replace("\x00", "").strip()
    if not body or len(body.encode()) > LIMIT:
        raise HTTPException(422)
    title = " ".join((title or article.url or body).replace("\x00", "").split())[:200] or "Статья"
    with database() as db:
        row = db.execute("INSERT INTO articles(title,url,body) VALUES(?,?,?)",
                         (title, article.url, body))
        return {"id": row.lastrowid}


@app.get("/library", response_class=PlainTextResponse)
def library(q: str = ""):
    with database() as db:
        rows = db.execute("""SELECT id,position,revision,favorite,title FROM articles
            WHERE instr(title,?) OR instr(body,?) ORDER BY id DESC LIMIT 500""", (q, q))
        return "".join("%d\t%d\t%d\t%d\t%s\n" % row for row in rows)


@app.get("/articles/{item}", response_class=PlainTextResponse)
def read(item: int):
    with database() as db:
        row = db.execute("SELECT body FROM articles WHERE id=?", (item,)).fetchone()
        if not row:
            raise HTTPException(404)
        return row[0]


@app.post("/progress/{item}", response_class=PlainTextResponse)
def progress(item: int, offset: int, revision: int, favorite: int):
    with database() as db:
        row = db.execute("SELECT body FROM articles WHERE id=?", (item,)).fetchone()
        if not row:
            raise HTTPException(404)
        data = row[0].encode()
        if 0 <= offset < len(data) and data[offset] & 192 == 128:
            raise HTTPException(422)
        result = db.execute("""UPDATE articles SET position=?, revision=revision+1, favorite=?
            WHERE id=? AND revision=? AND ? BETWEEN 0 AND length(CAST(body AS BLOB))
            AND ? IN (0,1)""", (offset, favorite, item, revision, offset, favorite))
        if not result.rowcount:
            raise HTTPException(409)
        return str(revision + 1)


@app.get("/")
def ui():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/ui.js")
def script():
    return FileResponse(Path(__file__).with_name("ui.js"), media_type="text/javascript")


@app.get("/epub/{item}")
def epub(item: int):
    with database() as db:
        row = db.execute("SELECT title,body FROM articles WHERE id=?", (item,)).fetchone()
    if not row:
        raise HTTPException(404)
    title, body = (html.escape("".join(c for c in field if ord(c) >= 32 or c in "\n\t"))
                   for field in row)
    text = body.replace("\n", "</p><p>")
    book = io.BytesIO()
    with zipfile.ZipFile(book, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", """<container version="1.0"
            xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>
            <rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>
            </rootfiles></container>""")
        archive.writestr("book.opf", f"""<package xmlns="http://www.idpf.org/2007/opf"
            version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
            <dc:identifier id="id">urn:inkhub:{item}</dc:identifier><dc:title>{title}</dc:title>
            <dc:language>ru</dc:language><meta property="dcterms:modified">2026-12-29T00:00:00Z</meta>
            </metadata><manifest>
            <item id="nav" href="nav.xhtml" properties="nav" media-type="application/xhtml+xml"/>
            <item id="text" href="article.xhtml" media-type="application/xhtml+xml"/>
            </manifest><spine><itemref idref="text"/></spine></package>""")
        archive.writestr("nav.xhtml", f"""<html xmlns="http://www.w3.org/1999/xhtml"
            xmlns:epub="http://www.idpf.org/2007/ops"><head><title>{title}</title></head>
            <body><nav epub:type="toc"><ol><li><a href="article.xhtml">{title}</a></li></ol></nav></body></html>""")
        archive.writestr("article.xhtml", f"""<html xmlns="http://www.w3.org/1999/xhtml">
            <head><title>{title}</title></head><body><h1>{title}</h1><p>{text}</p></body></html>""",
            compress_type=zipfile.ZIP_DEFLATED)
    return Response(book.getvalue(), media_type="application/epub+zip",
                    headers={"Content-Disposition": f'attachment; filename="inkhub-{item}.epub"'})
