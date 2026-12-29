"""The window in focus as a plan reads it (D-246), off the rig's own bus: a native
window, and pages this test serves to a real browser, offline."""

import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import override

import pytest

from tests.e2e.screen import Screen, no_browser

HOST = "127.0.0.1"
LOADS_SECONDS = 1.5
FIRST = """<!doctype html><html lang=es><title>Cine</title><body><h1>Cine</h1>
<input type=search aria-label="Buscar"><input aria-label="Correo">
<input type=password aria-label="Clave">
<div style="clip-path:inset(0)"><input autofocus aria-label="Títulos">
<input aria-label="Recortado"></div>
<h2>Seguir viendo</h2><div><a href="#a">Naruto</a></div>
<header><h2>Popular</h2></header><div><a href="#b">Naruto</a> <a href="#c">Dark</a></div>
<button onclick="location='/slow'">Ir lento</button>
<button onclick="document.getElementById('m').hidden=false">Abrir perfil</button>
<div id=m role=dialog aria-modal=true aria-label="Quién eres" hidden>
<a href="#p">Bruno</a> <button onclick="this.parentNode.hidden=true">Cerrar</button></div>
"""

SEARCH = """<!doctype html><html lang=es><title>Cine</title><body>
<div style="clip-path:inset(0)"><input autofocus aria-label="Títulos, personas, géneros"
oninput="document.getElementById('r').textContent=this.value"></div>
<button id=r>Nada</button>
"""


class Pages(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        slow = self.path == "/slow"
        self.send_response(200 if slow or self.path in {"/", "/busca"} else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if slow:
            _ = self.wfile.write(b"<title>Lenta</title><button>Primero</button>" + b" " * 2048)
            self.wfile.flush()
            time.sleep(LOADS_SECONDS)
            _ = self.wfile.write("<button>Último</button>".encode())
        elif self.path == "/":
            _ = self.wfile.write(FIRST.encode())
        elif self.path == "/busca":
            _ = self.wfile.write(SEARCH.encode())

    @override
    def log_message(self, format: str, *args: object) -> None: ...


@pytest.fixture
def site() -> Iterator[str]:
    server = ThreadingHTTPServer((HOST, 0), Pages)
    thread = Thread(target=server.serve_forever)
    thread.start()
    yield f"http://{HOST}:{server.server_port}/"
    server.shutdown()
    thread.join()
    server.server_close()


def test_a_native_window_is_read_as_it_is_with_no_document_to_wait_for(screen: Screen) -> None:
    started = time.monotonic()
    [told] = screen.pages(str(screen.pid))
    assert time.monotonic() - started < 5.0
    assert told.startswith("The window in focus: «Ventana».\nIts controls:\n1. button «Guardar»\n")
    assert "field «Asunto»" in told
    assert "Contraseña" not in told


def test_a_page_in_a_real_browser_is_read_with_its_headings_dialog_and_loading(
    screen: Screen, site: str
) -> None:
    if (why := no_browser()) is not None:
        pytest.skip(why)
    screen.browse(site)
    first, dialog, closed, slow = screen.pages("gecko", HOST, "Abrir perfil", "Cerrar", "Ir lento")
    assert first.splitlines() == [
        "The window in focus: 127.0.0.1, «Ventana».",
        "Its controls:",
        "under «Cine»:",
        "1. field «Buscar» (search)",
        "2. field «Correo»",
        "3. field «Títulos»",
        "under «Seguir viendo»:",
        "4. link «Naruto»",
        "under «Popular»:",
        "5. link «Naruto»",
        "6. link «Dark»",
        "7. button «Ir lento»",
        "8. button «Abrir perfil»",
    ]
    assert dialog.splitlines()[1:] == [
        "A dialog is open in it: «Quién eres».",
        "Its controls:",
        "1. link «Bruno»",
        "2. button «Cerrar»",
    ]
    # The press took the caret out of the clipped field, the one thing that shows it.
    assert "«Títulos»" not in closed
    assert [line.partition(". ")[2] or line for line in closed.splitlines()] == [
        line.partition(". ")[2] or line for line in first.splitlines() if "«Títulos»" not in line
    ]
    assert slow.splitlines()[2:] == ["1. button «Primero»", "2. button «Último»"]


def test_a_search_box_the_browser_says_is_not_showing_is_filled_and_the_page_told(
    screen: Screen, site: str
) -> None:
    if (why := no_browser()) is not None:
        pytest.skip(why)
    screen.browse(f"{site}busca")
    box = "Títulos, personas, géneros"
    before, after = screen.pages("gecko", HOST, f"{box}=Naruto")
    assert before.splitlines()[2:] == [f"1. field «{box}»", "2. button «Nada»"]
    assert after.splitlines()[2:] == [f"1. field «{box}»", "2. button «Naruto»"]
