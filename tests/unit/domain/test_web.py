import pytest

from orfeo.domain.errors import ConfigError
from orfeo.domain.web import (
    DEFAULT_SEARCH_URL,
    Web,
    link_argv,
    link_problems,
    link_url,
    open_argv,
    site_of,
    unclaimed,
)


def test_google_is_the_default_search_engine() -> None:
    assert Web().search_url == DEFAULT_SEARCH_URL == "https://www.google.com/search?q={q}"


@pytest.mark.parametrize(
    ("query", "url"),
    [
        ("recetas de pasta", "https://www.google.com/search?q=recetas+de+pasta"),
        ("C++ & rust", "https://www.google.com/search?q=C%2B%2B+%26+rust"),
        ("canción", "https://www.google.com/search?q=canci%C3%B3n"),
        ("{q} {ws.__class__}", "https://www.google.com/search?q=%7Bq%7D+%7Bws.__class__%7D"),
    ],
)
def test_the_query_is_url_encoded_into_the_placeholder_once(query: str, url: str) -> None:
    assert Web().search_argv(query) == ("xdg-open", url)


def test_another_engine_takes_the_query_where_it_says() -> None:
    web = Web(search_url=" https://duckduckgo.com/?q={q}&ia=web ")
    assert web.search_argv("rust") == ("xdg-open", "https://duckduckgo.com/?q=rust&ia=web")


def test_every_search_url_problem_is_reported() -> None:
    with pytest.raises(ConfigError) as raised:
        Web(search_url="http://example.com/search?q={q}{q}")
    assert raised.value.problems == (
        "web.search_url: 'http://example.com/search?q={q}{q}' must be an https:// URL",
        "web.search_url: must hold {q} exactly once, where the query goes (it holds it 2 times)",
    )


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("https://www.google.com/search", "must hold {q} exactly once"),
        ("https:///search?q={q}", "has no host"),
        ("file:///etc/passwd?{q}", "must be an https:// URL"),
        ("https://example.com/?q={q} x", "must not hold spaces or control characters"),
        ("https://[::1/?q={q}", "is not a URL"),
    ],
)
def test_a_search_url_must_be_https_with_a_host_and_one_placeholder(url: str, problem: str) -> None:
    with pytest.raises(ConfigError, match=problem.replace("{", r"\{").replace("}", r"\}")):
        Web(search_url=url)


def test_site_names_are_stored_as_said() -> None:
    web = Web(
        sites={" Hacker  News ": " https://news.ycombinator.com ", "github": "https://github.com"}
    )
    assert web.sites == {
        "hacker news": "https://news.ycombinator.com",
        "github": "https://github.com",
    }


def test_every_site_problem_is_reported() -> None:
    with pytest.raises(ConfigError) as raised:
        Web(
            sites={
                " ": "https://a.example",
                "GitHub": "http://github.com",
                "github": "https://github.com",
                "home": "javascript:alert(1)",
            }
        )
    assert raised.value.problems == (
        "web.sites: a site's spoken name must not be empty",
        "web.sites: 'GitHub': 'http://github.com' must be an https:// URL",
        "web.sites: 'github' and 'GitHub' are said the same",
        "web.sites: 'home': 'javascript:alert(1)' must be an https:// URL",
        "web.sites: 'home': 'javascript:alert(1)' has no host",
    )


def test_a_site_opens_with_xdg_open() -> None:
    assert open_argv("https://github.com") == ("xdg-open", "https://github.com")


def test_a_site_an_app_is_also_called_is_claimed_by_the_app() -> None:
    assert unclaimed(["github", "youtube", "files"], ["YouTube", "Files", "firefox"]) == ["github"]


@pytest.mark.parametrize(
    "url", ["https://hyprland.org", "http://127.0.0.1:8888/search", "HTTPS://Example.com/a?b=c"]
)
def test_an_http_or_https_link_may_be_opened(url: str) -> None:
    assert link_problems(url) == []


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("file:///etc/passwd", "'file:///etc/passwd' is not an http or https link"),
        ("javascript:alert(1)", "'javascript:alert(1)' is not an http or https link"),
        ("steam://run/570", "'steam://run/570' is not an http or https link"),
        ("hyprland.org", "'hyprland.org' is not an http or https link"),
        ("https://", "'https://' has no host"),
        (
            "https://a.example/x y",
            "'https://a.example/x y' must not hold spaces or control characters",
        ),
        ("https://[::1", "'https://[::1' is not a URL (Invalid IPv6 URL)"),
    ],
)
def test_no_other_link_is_ever_opened(url: str, problem: str) -> None:
    assert link_problems(url) == [problem]


@pytest.mark.parametrize(
    ("said", "url"),
    [
        ("hyprland.org", "https://hyprland.org"),
        ("wiki.hyprland.org/Configuring", "https://wiki.hyprland.org/Configuring"),
        (" https://hyprland.org ", "https://hyprland.org"),
        ("http://router.lan", "http://router.lan"),
        ("javascript:alert(1)", "javascript:alert(1)"),
        ("localhost:8080", "localhost:8080"),
        ("hyprland", "hyprland"),
        ("...", "..."),
    ],
)
def test_a_bare_host_is_said_as_an_https_link(said: str, url: str) -> None:
    assert link_url(said) == url


def test_a_link_opens_in_the_browser_or_says_why_not() -> None:
    assert link_argv("hyprland.org") == ("xdg-open", "https://hyprland.org")
    assert link_argv("file:///etc/passwd") == ["'file:///etc/passwd' is not an http or https link"]


@pytest.mark.parametrize(
    ("name", "urls", "site"),
    [
        ("Netflix", ["https://www.netflix.com/co/"], "https://www.netflix.com/"),
        ("chat gpt", ["https://chatgpt.com/auth"], "https://chatgpt.com/"),
        ("Steam", ["https://store.steampowered.com/"], "https://store.steampowered.com/"),
        ("Mercado Libre", ["https://www.mercadolibre.com.co/"], "https://www.mercadolibre.com.co/"),
        (
            "crunchyroll",
            ["https://en.wikipedia.org/wiki/Crunchyroll", "https://www.crunchyroll.com/es"],
            "https://www.crunchyroll.com/",
        ),
    ],
)
def test_the_site_is_the_first_result_whose_host_carries_the_name(
    name: str, urls: list[str], site: str
) -> None:
    assert site_of(name, urls) == site


@pytest.mark.parametrize(
    ("name", "urls"),
    [
        ("Hacker News", ["https://news.ycombinator.com/"]),
        ("netflix", ["https://example.org/netflix", "https://www.google.com/search?q=netflix"]),
        ("netflix", ["javascript://netflix.com/", "ftp://netflix.com/"]),
        ("com", ["https://www.netflix.com/"]),
        ("tv", ["https://tv.example.org/"]),
        ("netflix", []),
    ],
)
def test_no_site_is_guessed_when_no_host_carries_the_name(name: str, urls: list[str]) -> None:
    assert site_of(name, urls) is None
