import pytest

from orfeo.domain.config import LayerPatch, Patch, config_from
from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.providers import DataKind, Privacy, Provider, ProviderKind, Trust
from orfeo.domain.search import (
    DEFAULT_ENGINE_URL,
    RESULTS_LIMIT,
    SOURCE_TITLE_LIMIT,
    Result,
    SearchKind,
    SearchSettings,
    Source,
    fitting,
    read_results,
    result_sources,
    results_text,
    search_problems,
)

HYPRLAND = Result("Hyprland", "https://hyprland.org/", "A dynamic tiling Wayland compositor.")
WIKI = Result("Hyprland - Wikipedia", "https://en.wikipedia.org/wiki/Hyprland", "Hyprland is…")


def test_searxng_on_this_machine_is_the_default_engine() -> None:
    search = SearchSettings()
    assert (search.kind, search.base_url, search.trust) == (
        SearchKind.SEARXNG,
        DEFAULT_ENGINE_URL,
        Trust.LOCAL,
    )
    assert (search.timeout_seconds, search.results) == (5.0, 5)


def test_every_search_settings_problem_is_reported() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = SearchSettings(base_url="http://10.0.0.5:8888", timeout_seconds=0, results=11)
    assert list(raised.value.problems) == [
        "trust: 'local' needs a loopback host, not '10.0.0.5'; say 'lan'",
        "timeout_seconds: must be more than 0, and finite, not 0",
        "results: must be from 1 to 10, not 11",
    ]


def test_the_engine_is_told_each_language_s_locale_else_the_bare_language() -> None:
    search = SearchSettings(locales=((Language.ES, "es-CO"),))
    assert (search.locale(Language.ES), search.locale(Language.EN)) == ("es-CO", "en")


def test_every_malformed_locale_is_reported() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = SearchSettings(locales=((Language.ES, "es_CO"), (Language.EN, "english")))
    assert list(raised.value.problems) == [
        "locales.es: must be like es or es-CO, not 'es_CO'",
        "locales.en: must be like es or es-CO, not 'english'",
    ]


def test_a_search_url_must_be_http_without_credentials() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = SearchSettings(base_url="ftp://127.0.0.1")
    assert list(raised.value.problems) == [
        "base_url: 'ftp://127.0.0.1' is not an http or https URL with a host"
    ]


def test_the_engine_is_capped_by_the_search_policy_alone() -> None:
    homelab = SearchSettings(base_url="http://10.0.0.5:8888", trust=Trust.LAN)
    assert search_problems(homelab, Privacy()) == [
        "search.trust: lan, but privacy.max_trust.search is local"
    ]
    # The transcript cap does not reach the engine: allowing one is not the other (D-127).
    assert search_problems(homelab, Privacy({DataKind.SEARCH: Trust.LAN})) == []
    assert search_problems(None, Privacy()) == []


def test_a_config_whose_engine_is_past_the_cap_fails_to_load() -> None:
    homelab = SearchSettings(base_url="http://10.0.0.5:8888", trust=Trust.LAN)
    with pytest.raises(ConfigError) as raised:
        _ = config_from(Patch(), {}, search=homelab)
    assert list(raised.value.problems) == [
        "search.trust: lan, but privacy.max_trust.search is local"
    ]
    allowed = config_from(
        Patch(), {}, privacy=Privacy({DataKind.SEARCH: Trust.LAN}), search=homelab
    )
    assert allowed.search == homelab


def test_the_agent_reads_what_a_search_found_so_the_search_cap_holds_it() -> None:
    """D-127: a lookup's results reach the agent model; an agent provider past
    `max_trust.search` fails the config in every profile, even with no `[search]`."""
    homelab = Provider(
        name="homelab", kind=ProviderKind.OLLAMA, base_url="http://10.0.0.5:1", trust=Trust.LAN
    )
    caps = {kind: Trust.LAN for kind in DataKind if kind is not DataKind.SEARCH}
    with pytest.raises(ConfigError) as raised:
        _ = config_from(
            Patch(),
            {"heavy": Patch(agent=LayerPatch(provider="homelab", model="m", enabled=False))},
            {"homelab": homelab},
            Privacy(caps),
        )
    assert list(raised.value.problems) == [
        "profiles.heavy.layers.agent.provider: 'homelab' is trust lan,"
        + " but privacy.max_trust.search is local"
    ]


def test_results_keep_only_links_that_can_be_opened_up_to_the_limit() -> None:
    found = [
        Result("Magnet", "magnet:?xt=urn:btih:abc", "a torrent"),
        Result("", "https://empty.example", "  "),
        Result("  Hyprland \n home ", " https://hyprland.org/ ", "A  dynamic\ntiling compositor."),
        WIKI,
        Result("Third", "https://third.example", "more"),
    ]
    assert read_results(found, 2) == (
        Result("Hyprland home", "https://hyprland.org/", "A dynamic tiling compositor."),
        WIKI,
    )


def test_a_long_snippet_is_cut_short() -> None:
    (kept,) = read_results([Result("T", "https://t.example", "x " * 400)], 5)
    assert len(kept.snippet) == 400
    assert kept.snippet.endswith("…")


def test_results_are_numbered_for_the_model() -> None:
    assert results_text((HYPRLAND, Result("No snippet", "https://n.example", ""))) == (
        "1. Hyprland\n   https://hyprland.org/\n   A dynamic tiling Wayland compositor.\n"
        + "2. No snippet\n   https://n.example"
    )


def test_only_the_results_that_fit_whole_are_read() -> None:
    first = len(results_text((HYPRLAND,)))
    assert fitting((HYPRLAND, WIKI), first) == (HYPRLAND,)
    assert fitting((HYPRLAND, WIKI), first - 1) == ()
    assert fitting((HYPRLAND, WIKI)) == (HYPRLAND, WIKI)
    many = [Result(f"T{n}", f"https://{n}.example", "s" * 390) for n in range(10)]
    assert len(results_text(read_results(many, 10))) <= RESULTS_LIMIT


def test_each_title_url_and_snippet_is_a_source_of_its_own() -> None:
    assert result_sources((HYPRLAND, Result("T", "https://t.example", ""))) == (
        "Hyprland",
        "https://hyprland.org/",
        "A dynamic tiling Wayland compositor.",
        "T",
        "https://t.example",
    )


def test_a_source_s_title_is_one_line_without_control_or_format_characters() -> None:
    title = "  Clima\tde\n\nBogotá\x00\x1b[31m hoy\u202e\u200b  "
    assert Source("https://tiempo.example/bogota", title).title == "Clima de Bogotá[31m hoy"


def test_a_long_source_title_is_cut_short_and_an_empty_one_kept() -> None:
    long = Source("https://a.example", "palabra " * 40)
    assert (len(long.title), long.title[-1]) == (SOURCE_TITLE_LIMIT, "…")
    assert Source("https://a.example", " \n\x07").title == ""
    assert Source("https://a.example").title == ""


@pytest.mark.parametrize("url", ["file:///x", "javascript:alert(1)", "https://a b.example"])
def test_a_source_is_only_a_link_open_link_would_open(url: str) -> None:
    with pytest.raises(ValueError, match=r"link|spaces"):
        _ = Source(url, "x")
