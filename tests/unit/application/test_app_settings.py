"""The app's settings (D-211): an edit checked by the policy and as a load, written only
when it has no problem, and the settings shown with where each value comes from."""

from collections.abc import Sequence

import pytest

from orfeo.application.app_settings import (
    AppSettings,
    Checked,
    IntentView,
    ShelvedPlugin,
    candidate_provider,
    no_plugins,
    plugin_views,
)
from orfeo.application.config import Declared
from orfeo.application.ports import ConfigProblem, Failure, ManifestProblem, SourceLoad
from orfeo.domain.config import Config, Patch
from orfeo.domain.intent import Command
from orfeo.domain.language import Language
from orfeo.domain.mcp import McpAuth, McpServer
from orfeo.domain.plugins import Plugin
from orfeo.domain.providers import Privacy, Provider, ProviderKind, Trust
from orfeo.domain.settings_edit import ClearValue, SetValue, Table
from tests.factories import make_intent

FRAGMENT = "conf.d/90-ui.toml"
KEY = "sk-pasted-by-mistake"


class Documents:
    """The config files: `documents` as given; `candidate` answers only the fragments it
    was set up for, and keeps each it is asked about."""

    def __init__(
        self,
        documents: Sequence[tuple[str, Table]] | Sequence[ConfigProblem] = (),
        candidates: Sequence[tuple[Table, Config | Sequence[ConfigProblem]]] = (),
    ) -> None:
        self._documents: Sequence[tuple[str, Table]] | Sequence[ConfigProblem] = documents
        self._candidates: list[tuple[Table, Config | Sequence[ConfigProblem]]] = list(candidates)
        self.asked: list[Table] = []

    def documents(self) -> Sequence[tuple[str, Table]] | Sequence[ConfigProblem]:
        return self._documents

    def candidate(self, fragment: Table) -> Config | Sequence[ConfigProblem]:
        self.asked.append(fragment)
        for expected, answer in self._candidates:
            if expected == fragment:
                return answer
        pytest.fail(f"no candidate set up for {fragment!r}")


class Fragment:
    """The app's fragment: what `read` gives; `write` fails the test unless allowed."""

    name: str = FRAGMENT

    def __init__(self, now: Table | Failure, *, writable: Failure | bool | None = False) -> None:
        self._now: Table | Failure = now
        self._writable: Failure | bool | None = writable
        self.written: list[Table] = []

    def read(self) -> Table | Failure:
        return self._now

    def write(self, table: Table) -> Failure | None:
        if self._writable is False:
            pytest.fail("nothing may be written")
        self.written.append(table)
        return self._writable if isinstance(self._writable, Failure) else None


STOCKS = Plugin(
    name="stocks", root="/p/stocks", command=("handler",), enabled=True, secrets=("api_key",)
)


def declared(enabled: Sequence[str]) -> Sequence[tuple[str, Declared]]:
    return [(path, STOCKS) for path in enabled if path == "/p/stocks"]


def settings(documents: Documents, fragment: Fragment, profile: str = "default") -> AppSettings:
    return AppSettings(documents, fragment, declared, Config, lambda: profile)


def test_an_edit_without_problems_is_written_as_the_candidate_checked() -> None:
    edited: Table = {"layers": {"slot": {"model": "b"}}, "earcons": True}
    documents = Documents(candidates=[(edited, Config())])
    fragment = Fragment({"layers": {"slot": {"model": "a"}}, "earcons": True}, writable=None)
    checked = settings(documents, fragment).write([SetValue("layers.slot.model", "b")])
    assert checked == Checked([], [], edited)
    assert fragment.written == [edited]


def test_a_check_writes_nothing() -> None:
    documents = Documents(candidates=[({"layers": {"slot": {"model": "b"}}}, Config())])
    checked = settings(documents, Fragment({})).check([SetValue("layers.slot.model", "b")])
    assert checked.problems == []


def test_the_policy_and_the_load_report_every_problem_and_nothing_is_written() -> None:
    edited: Table = {"providers": {"x": {"api_key": KEY}}}
    load = [ConfigProblem("config.toml + conf.d/90-ui.toml", "providers.x.kind: Field required")]
    documents = Documents(candidates=[(edited, load)])
    checked = settings(documents, Fragment({})).write(
        [SetValue("providers.x.api_key", KEY), SetValue("privacy.max_trust.audio", "cloud")]
    )
    assert checked.fragment is None
    assert [problem.split(":")[0] for problem in checked.problems] == [
        "edit[0] providers.x.api_key",
        "edit[1] privacy.max_trust.audio",
        "config.toml + conf.d/90-ui.toml",
    ]
    assert all(KEY not in problem for problem in checked.problems)


def test_a_policy_problem_alone_writes_nothing_though_the_load_is_fine() -> None:
    edited: Table = {"plugins": {"config": {"stocks": {"api_key": KEY}}}}
    config = Config(plugins=("/p/stocks",), plugin_settings={"stocks": {"api_key": KEY}})
    documents = Documents(candidates=[(edited, config)])
    checked = settings(documents, Fragment({})).write(
        [SetValue("plugins.config.stocks.api_key", KEY)]
    )
    assert checked.fragment is None
    assert checked.problems == [
        "edit[0] plugins.config.stocks.api_key: plugins.config.stocks.api_key: a secret plugin"
        + " 'stocks' declares must be a reference, 'env:VAR' or 'secret:attribute=value',"
        + " never the key itself"
    ]


def test_what_a_reload_would_take_but_warn_about_is_a_warning() -> None:
    edited: Table = {"plugins": {"config": {"gone": {"units": "metric"}}}}
    config = Config(plugin_settings={"gone": {"units": "metric"}})
    documents = Documents(candidates=[(edited, config)])
    fragment = Fragment({}, writable=None)
    checked = settings(documents, fragment, profile="gaming").write(
        [SetValue("plugins.config.gone.units", "metric")]
    )
    assert checked.problems == []
    assert checked.warnings == [
        "profile 'gaming' is not in the config (known: default); using default",
        "plugins.config.gone: no enabled plugin is named 'gone'; it is given to none",
    ]
    assert fragment.written == [edited]


def test_a_fragment_that_cannot_be_read_or_written_is_a_problem() -> None:
    unreadable = settings(Documents(), Fragment(Failure("cannot read it")))
    assert unreadable.write([ClearValue("layers.slot")]) == Checked(["cannot read it"])
    documents = Documents(candidates=[({}, Config())])
    unwritable = settings(documents, Fragment({}, writable=Failure("cannot save it")))
    assert unwritable.write([]) == Checked(["cannot save it"])


def test_the_view_merges_the_files_and_says_where_each_value_comes_from() -> None:
    documents = Documents(
        [
            ("config.toml", {"layers": {"slot": {"model": "a", "provider": "p"}}, "profiles": {}}),
            (
                FRAGMENT,
                {"layers": {"slot": {"model": "b"}}, "profiles": {"work": {}, "gaming": {}}},
            ),
        ]
    )
    view = settings(documents, Fragment({})).view()
    assert not isinstance(view, list)
    assert view.settings == {
        "layers": {"slot": {"model": "b", "provider": "p"}},
        "profiles": {"work": {}, "gaming": {}},
    }
    assert view.sources == {
        "layers.slot.model": FRAGMENT,
        "layers.slot.provider": "config.toml",
        "profiles.work": FRAGMENT,
        "profiles.gaming": FRAGMENT,
    }
    assert view.files == ["config.toml", FRAGMENT]
    assert view.profiles == ["default", "gaming", "work"]
    assert view.fragment == FRAGMENT
    assert view.app == {"layers": {"slot": {"model": "b"}}, "profiles": {"work": {}, "gaming": {}}}


def test_the_view_without_the_fragment_or_any_file() -> None:
    view = settings(Documents([]), Fragment({})).view()
    assert not isinstance(view, list)
    assert (view.settings, view.files, view.profiles, view.app) == ({}, [], ["default"], {})


def test_the_view_of_unreadable_files_is_every_problem() -> None:
    problems = [ConfigProblem("a.toml", "unreadable: x"), ConfigProblem("b.toml", "unreadable: y")]
    view = settings(Documents(problems), Fragment({})).view()
    assert view == ["a.toml: unreadable: x", "b.toml: unreadable: y"]


def test_a_candidate_provider_off_this_machine_is_refused_as_local() -> None:
    assert candidate_provider("ollama", "http://10.0.0.5:11434", "local", None) == [
        "trust: 'local' needs a loopback host, not '10.0.0.5'; say 'lan'"
    ]
    problems = candidate_provider("openai", "https://x.example/v1", "cloud", KEY)
    assert isinstance(problems, list)
    assert all(KEY not in problem for problem in problems)
    assert candidate_provider("ollama", "http://127.0.0.1:11434", "far", None) == [
        "kind 'ollama' or trust 'far' is not one Orfeo knows"
    ]


def test_a_candidate_provider_described_well_is_built() -> None:
    assert candidate_provider("anthropic", "https://api.anthropic.com/v1", "cloud", "env:K") == (
        Provider(
            name="candidate",
            kind=ProviderKind.ANTHROPIC,
            base_url="https://api.anthropic.com/v1",
            trust=Trust.CLOUD,
            api_key="env:K",
        )
    )


def test_the_config_in_force_names_the_plugins_when_the_candidate_does_not_load() -> None:
    edited: Table = {"plugins": {"config": {"stocks": {"api_key": KEY}}}}
    load = [ConfigProblem("config.toml", "earcons: Input should be a valid boolean")]
    documents = Documents(candidates=[(edited, load)])
    in_force = Config(plugins=("/p/stocks",), profiles={"work": Patch()})
    checked = AppSettings(
        documents, Fragment({}), declared, lambda: in_force, lambda: "work"
    ).check([SetValue("plugins.config.stocks.api_key", KEY)])
    assert len(checked.problems) == 2
    assert "must be a reference" in checked.problems[0]


# --- the plugins page (D-213) ---------------------------------------------------------

MAIL = Plugin(
    "mail",
    "/p/mail",
    (),
    enabled=True,
    mcp=McpServer(url="http://127.0.0.1:2587/mcp", auth=McpAuth.OAUTH, scopes=("read",)),
)
SKY = Plugin("sky", "/p/sky", ("python3", "h.py"), reaches=Trust.CLOUD, secrets=("key",))


def test_each_plugin_says_where_it_sends_what_it_hears_and_what_it_needs() -> None:
    peek = make_intent(
        "sky_peek",
        action=Command(("true",)),
        slots={},
        templates={Language.ES: ("(mira|ve) el cielo [ahora]",), Language.EN: ("look up",)},
    )
    found = plugin_views(
        [
            ShelvedPlugin("/p/sky", SourceLoad([peek], [], SKY), "/cfg/sky"),
            ShelvedPlugin("/p/mail", SourceLoad([], [ManifestProblem("x.yaml", "bad")], MAIL)),
            ShelvedPlugin("/p/bare/", SourceLoad([], [])),
        ],
        Privacy(),
        {"sky_peek": "not enabled"},
        ["mail"],
        {"/cfg/sky": "~/sky"},
    )
    sky, mail, bare = found
    assert (sky.name, sky.enabled, sky.entry, sky.handler) == ("sky", True, "~/sky", True)
    assert sky.reaches is Trust.CLOUD
    assert sky.refusals == ("plugin 'sky' reaches cloud, but privacy.max_trust.plugin is local",)
    assert sky.secrets == ("key",)
    assert sky.intents == (
        IntentView(
            "sky_peek",
            "green",
            {Language.ES: "mira el cielo", Language.EN: "look up"},
            "not enabled",
        ),
    )
    assert (mail.enabled, mail.entry, mail.handler) == (False, None, False)
    assert mail.mcp_url == "http://127.0.0.1:2587/mcp"
    assert mail.mcp_auth == "oauth"
    assert mail.sign_in == "orfeo mcp login mail"
    assert mail.problems == ("x.yaml: bad",)
    assert (bare.name, bare.declared, bare.reaches, bare.sign_in) == ("bare", False, None, None)


def test_a_shelf_for_a_daemon_without_plugins_is_empty() -> None:
    assert no_plugins(["/p/x"]) == ()
