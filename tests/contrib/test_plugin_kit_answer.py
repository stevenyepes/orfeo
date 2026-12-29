"""`plugin_kit.answer` (D-155): the request read, the answer written; and a handler in
`contrib/plugins/<name>/` finding the kit when Orfeo runs it."""

import io
import json
import shutil
from pathlib import Path

import pytest

from orfeo.adapters.plugins.process import PluginProcess
from orfeo.application.ports import Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin
from orfeo.domain.search import Source as Cited
from plugin_kit import (
    MAX_SOURCES,
    AllFailed,
    PluginError,
    Request,
    Source,
    error,
    reply,
    serve,
)
from plugin_kit.answer import Handler as Answering
from tests.factories import make_intent

REQUEST = {
    "protocol": 1,
    "handler": "currency:rate",
    "intent": "currency_rate",
    "lang": "es",
    "layer": "llm",
    "slots": {"pair": "USD/COP"},
    "settings": {"pairs": ["USD/COP"]},
}
TRM = Source("https://www.banrep.gov.co/es/trm", "TRM")


def test_the_request_is_read_whole() -> None:
    assert Request.read(REQUEST) == Request(
        "currency:rate", "currency_rate", "es", "llm", {"pair": "USD/COP"}, {"pairs": ["USD/COP"]}
    )
    assert Request.read(REQUEST).text("pair") == "USD/COP"
    assert Request.read(REQUEST).text("amount") is None


@pytest.mark.parametrize(
    ("data", "said"),
    [
        ([], "the request must be a JSON object"),
        ({**REQUEST, "lang": 1}, "handler, intent and lang must be strings"),
        ({**REQUEST, "slots": []}, "slots must be a JSON object"),
        ({**REQUEST, "settings": "x"}, "settings must be a JSON object"),
    ],
)
def test_anything_but_orfeo_s_request_is_refused(data: object, said: str) -> None:
    with pytest.raises(ValueError, match=said):
        _ = Request.read(data)


def test_an_older_request_without_settings_reads_as_none_given() -> None:
    old = {k: v for k, v in REQUEST.items() if k != "settings"}
    assert Request.read(old).settings == {}


def test_a_reply_names_each_source_once_and_at_most_ten() -> None:
    many = [Source(f"https://a.example/{n}", f"n{n}") for n in range(12)]
    answer = reply("3.630,89 pesos", [TRM, TRM, *many])
    assert answer["reply"] == "3.630,89 pesos"
    urls = [f"https://a.example/{n}" for n in range(MAX_SOURCES - 1)]
    assert answer["sources"] == [
        {"url": TRM.url, "title": "TRM"},
        *({"url": url, "title": f"n{n}"} for n, url in enumerate(urls)),
    ]
    assert reply("ok") == {"reply": "ok"}
    assert error("No pude") == {"error": "No pude"}


def served(handlers: dict[str, Answering], request: object = REQUEST) -> tuple[object, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    serve(handlers, io.StringIO(json.dumps(request)), stdout, stderr)
    return json.loads(stdout.getvalue()), stderr.getvalue()


def test_serve_answers_with_the_handler_the_request_names() -> None:
    def rate(request: Request) -> dict[str, object]:
        return reply(f"{request.text('pair')}: 3.630,89", [TRM])

    answer, log = served({"currency:rate": rate})
    assert answer == {"reply": "USD/COP: 3.630,89", "sources": [{"url": TRM.url, "title": "TRM"}]}
    assert log == ""


def test_a_plugin_error_is_the_answer_s_error() -> None:
    def rate(request: Request) -> dict[str, object]:
        raise PluginError(f"No conozco el par {request.text('pair')}")

    assert served({"currency:rate": rate})[0] == {"error": "No conozco el par USD/COP"}


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("es", "Ninguna fuente respondió; inténtalo más tarde."),
        ("en", "No source answered; try again later."),
    ],
)
def test_when_every_source_failed_the_user_is_told_and_the_log_gets_why(
    lang: str, said: str
) -> None:
    def rate(request: Request) -> dict[str, object]:
        del request
        raise AllFailed([("banrep", "www.banrep.gov.co: HTTP 503")])

    answer, log = served({"currency:rate": rate}, {**REQUEST, "lang": lang})
    assert answer == {"error": said}
    assert log == "currency:rate: banrep: www.banrep.gov.co: HTTP 503\n"


def test_a_handler_it_does_not_have_is_an_error() -> None:
    assert served({})[0] == {"error": "no handler 'currency:rate'"}


# --- a handler in contrib/plugins/<name>/ finds the kit (D-155) ----------------------

KIT = Path(__file__).parents[2] / "contrib" / "plugins" / "plugin_kit"
HANDLER = """\
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plugin_kit import Request, Source, number, reply, serve


def rate(request: Request) -> dict[str, object]:
    said = number(3630.891, request.lang)
    return reply(f"{said} ({request.settings['pairs'][0]})", [Source("https://x.example", "X")])


serve({"currency:rate": rate})
"""


def test_a_handler_beside_the_kit_imports_it_when_orfeo_runs_it(tmp_path: Path) -> None:
    """Run as Orfeo runs it: a `python3` of its own, in the plugin's
    own directory, where only the handler's own `sys.path` line finds the kit."""
    plugins = tmp_path / "plugins"
    root = plugins / "currency"
    root.mkdir(parents=True)
    _ = shutil.copytree(KIT, plugins / "plugin_kit")
    _ = (root / "handler.py").write_text(HANDLER, encoding="utf-8")
    plugin = Plugin("currency", str(root), ("python3", "handler.py"), enabled=True)
    intent = make_intent("currency_rate", action=Handler("currency:rate"), slots={}, templates={})
    process = PluginProcess(plugin, "currency:rate", {"pairs": ["USD/COP"]})
    assert process.resolve(Match(intent, {}, "es")) == Reply(
        "3.630,89 (USD/COP)", sources=(Cited("https://x.example", "X"),)
    )


def test_without_its_path_line_the_handler_cannot_find_the_kit(tmp_path: Path) -> None:
    plugins = tmp_path / "plugins"
    root = plugins / "currency"
    root.mkdir(parents=True)
    _ = shutil.copytree(KIT, plugins / "plugin_kit")
    body = HANDLER.replace("sys.path.insert(0, str(Path(__file__).resolve().parent.parent))", "")
    _ = (root / "handler.py").write_text(body, encoding="utf-8")
    plugin = Plugin("currency", str(root), ("python3", "handler.py"), enabled=True)
    intent = make_intent("currency_rate", action=Handler("currency:rate"), slots={}, templates={})
    resolved = PluginProcess(plugin, "currency:rate").resolve(Match(intent, {}, "es"))
    assert resolved == Failure("plugin currency: its handler failed (exit 1)")
