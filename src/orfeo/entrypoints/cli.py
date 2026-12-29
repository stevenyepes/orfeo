import asyncio
import importlib.util
import json
import logging
import os
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, NoReturn, cast

import typer

from orfeo.adapters.agents.hooks import Ask, in_session, permission_request, stop
from orfeo.adapters.audio.wav import read_wav
from orfeo.adapters.clock import LocalClock
from orfeo.adapters.ipc.client import ask
from orfeo.adapters.ipc.protocol import Json
from orfeo.adapters.ipc.server import SocketUnavailableError
from orfeo.adapters.speech.models import (
    DEFAULT_WAKE_WORD,
    MODELS,
    ModelMissingError,
    SpeechRuntimeMissingError,
    WakeModelError,
    size_text,
)
from orfeo.application.catalog import CatalogLoadError
from orfeo.application.cheatsheet import cheat_sheet, format_cheat_sheet
from orfeo.application.config import (
    ConfigLoadError,
    Declared,
    LiveSettings,
    browser_lines,
    load_config,
    load_settings,
    notes_lines,
    output_lines,
    plugin_lines,
    provider_lines,
    scene_lines,
    scene_problems,
    search_lines,
    session_lines,
    settings_lines,
    web_lines,
)
from orfeo.application.dataset import export_dataset, replay
from orfeo.application.desktop import NewWindows
from orfeo.application.execute import (
    Acted,
    Answered,
    Asked,
    Cancelled,
    Executor,
    Failed,
    Handled,
    Offered,
    Ran,
    Refused,
    Ruled,
    Turned,
    option_text,
)
from orfeo.application.interpret import Alternatives, Interpretation, interpret
from orfeo.application.llm_matcher import LayerModels
from orfeo.application.mcp import (
    McpServers,
    Pinned,
    availability,
    pin,
    probe,
    read_pins,
    tool_rows,
)
from orfeo.application.plan_eval import evaluate_plans
from orfeo.application.ports import EarconPlayer, Failure, SignInNeeded, ToDos
from orfeo.application.reader import ItemReader
from orfeo.application.todos import StoredToDos
from orfeo.domain.agent import AgentTools, PlanEnd
from orfeo.domain.audio import BYTES_PER_SECOND, SAMPLE_RATE, WAKE_FRAME_SAMPLES, Device
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.config import Effective, resolve
from orfeo.domain.dataset import Labelled, Tally, labelled
from orfeo.domain.distractors import DISTRACTORS
from orfeo.domain.distractors import distractors as pick_distractors
from orfeo.domain.history import HistoryEntry
from orfeo.domain.intent import Intent
from orfeo.domain.language import Language
from orfeo.domain.notes import DEFAULT_TAGS
from orfeo.domain.plan_eval import (
    Score,
    act_of,
    by_case,
    by_round,
    case_problems,
    eval_catalog,
    is_fake,
    with_tools,
)
from orfeo.domain.plan_eval import Tally as PlanTally
from orfeo.domain.plan_eval import Turn as PlanTurn
from orfeo.domain.plan_eval import tally as plan_tally
from orfeo.domain.plugins import Plugin, plugin_refusals
from orfeo.domain.providers import DataKind, Trust
from orfeo.domain.search import SearchSettings
from orfeo.domain.slots import SlotValue
from orfeo.entrypoints.app.strings import Strings, locale_language
from orfeo.entrypoints.bootstrap import (
    McpPlugin,
    build_agent_models,
    build_answers,
    build_app_client,
    build_assembly,
    build_builtins,
    build_catalog,
    build_clock,
    build_config_files,
    build_config_source,
    build_conversations,
    build_dataset_sink,
    build_earcons,
    build_focus_watch,
    build_history,
    build_item_reader,
    build_label_records,
    build_looker,
    build_lookups,
    build_matcher,
    build_mcp_servers,
    build_memory,
    build_microphone_users,
    build_misroutes,
    build_model_store,
    build_note_store,
    build_notifier,
    build_offer_log,
    build_picks,
    build_plan_desktop,
    build_planner,
    build_reader_models,
    build_result_answers,
    build_rewriter,
    build_runner,
    build_scheduler,
    build_schema_check,
    build_screen_answers,
    build_settings_ports,
    build_slot_matcher,
    build_slot_models,
    build_speech_models,
    build_state_store,
    build_supervisor,
    build_text_models,
    build_timer_store,
    build_todo_store,
    build_vision_models,
    build_voice,
    build_wakeword,
    build_web_answers,
    build_windows,
    daemon_socket,
    declared_plugins,
    find_mcp_plugin,
    load_plan_cases,
    mcp_sign_in,
    speech_factory,
    state_path,
    user_config_path,
    wake_model,
    wake_model_problem,
    wakeword_factory,
    without_notes,
)
from orfeo.entrypoints.daemon import Overrides, run_daemon


def _blind(_trust: Trust) -> bool:
    return False


def _offline() -> SearchSettings | None:
    return None


@dataclass(frozen=True, slots=True)
class Models:
    """The LLM layers (v0.2): each gives the model its settings in force name."""

    slot: LayerModels
    agent: LayerModels
    text: LayerModels
    vision: LayerModels
    """Never warmed: loaded on demand, at the first question about the screen (D-111)."""
    reader: LayerModels
    """What reads each unread item's need (D-196): warmed, as a listing waits on it."""
    tools: Callable[[], AgentTools] = AgentTools
    """The `deny` and `tools` in force: what the agent's plans may run (D-116)."""
    search: Callable[[], SearchSettings | None] = _offline
    """The `[search]` in force: where `ask_web` and a plan's lookups ask (D-127)."""
    sees_screen: Callable[[Trust], bool] = _blind
    """Whether a provider of that trust may be told the screen's content, under the
    `[privacy]` in force (`max_trust.screenshot`, D-226)."""

    def warm_up(self) -> Failure | None:
        """Load each, if on; a failure of one is reported, and none stops the others."""
        layers = (self.slot, self.agent, self.text, self.reader)
        failures = [str(f) for layer in layers if (f := layer.warm_up()) is not None]
        return Failure("; ".join(failures)) if failures else None


def build_executor(  # noqa: PLR0913 - the plugins, and what the daemon keeps across builds
    plugin_dirs: Sequence[Path],
    *,
    confirms: bool = False,
    settings: LiveSettings | None = None,
    models: Models | None = None,
    servers: McpServers | None = None,
    reader: ItemReader | None = None,
    todos: ToDos | None = None,
) -> Executor:
    """Everything an utterance needs, built fresh: the daemon calls it again on reload,
    with its `settings` to switch profiles and the wake word in, its `models`, which it
    warms up, its MCP `servers`, which outlive a build (D-181), and its `reader`, which
    does too (D-196). Without servers, each is checked at its first call; without a
    reader, as for `orfeo run`, no need is read. `todos` are `orfeo run`'s; the daemon
    gives its executors its own, which ring (D-200). The notes are `[notes]`'s, idle
    without a vault."""
    models = _models(settings) if models is None else models
    lookups = None if models is None else build_lookups(models.search)
    memory = build_memory()
    builtins = (
        build_builtins(lookups=lookups, memory=memory)
        if settings is None
        else build_builtins(
            profiles=settings, config=lambda: settings.config, lookups=lookups, memory=memory
        )
    )
    servers = build_mcp_servers() if servers is None else servers
    assembly = build_assembly(
        plugin_dirs,
        builtins,
        enabled=None if settings is None else settings.config.plugins,
        privacy=None if settings is None else settings.config.privacy,
        settings=None if settings is None else settings.config.plugin_settings,
        servers=servers,
    )
    effective = _effective(settings)
    notes = None if effective is None else build_note_store(effective)
    catalog = assembly.catalog if notes is not None else without_notes(assembly.catalog)
    conversations = None
    if confirms and settings is not None:
        conversations = build_conversations(settings.effective)
        if isinstance(conversations, Failure):
            typer.echo(f"warning: no voice sessions: {conversations}", err=True)
            conversations = None
    templates = build_matcher(catalog, builtins)
    windows = build_windows()
    planner = (
        None
        if models is None
        else build_planner(
            catalog,
            builtins,
            models.agent,
            models.tools,
            models.vision,
            search=models.search,
            pages=True,
            presses=builtins.presser is not None and builtins.pages is not None,
        )
    )
    return Executor(
        catalog=catalog,
        matcher=templates,
        slot=None
        if models is None
        else build_slot_matcher(catalog, builtins, models.slot, sees_screen=models.sees_screen),
        templates=templates,
        conversations=conversations,
        runner=build_runner(),
        notifier=build_notifier(),
        history=build_history(),
        memory=memory,
        log=logging.getLogger(__name__).info,
        misroutes=build_misroutes(),
        picks=build_picks(),
        offer_log=build_offer_log() if confirms else None,
        clock=build_clock(),
        handlers=assembly.handlers,
        reaches=assembly.reaches,
        plan_handlers=builtins.plan_handlers,
        presser=builtins.presser,
        filler=builtins.filler,
        fields=builtins.fields,
        confirms=confirms,
        controls=settings,
        scenes=settings,
        answers=None if models is None else build_answers(models.agent),
        screen=None if models is None else build_screen_answers(models.vision),
        web=None if models is None or lookups is None else build_web_answers(models.agent, lookups),
        planner=planner,
        desktop=None if models is None else build_plan_desktop(),
        pages=None if models is None else builtins.pages,
        looker=None if models is None else build_looker(models.vision, lookups),
        focus=windows,
        windows=windows,
        new_windows=NewWindows(windows),
        mcp=servers,
        results=None if models is None else build_result_answers(models.agent),
        reader=reader,
        todos=todos,
        notes=notes,
        note_tags=DEFAULT_TAGS
        if effective is None or effective.notes is None
        else effective.notes.tags,
    )


def _effective(settings: LiveSettings | None) -> Effective | None:
    """The settings in force: the daemon's, or config.toml and state.toml as they are
    now; None when the config has problems, which `_models` warns of."""
    if settings is not None:
        return settings.effective
    try:
        return load_settings(build_config_source(), build_state_store())
    except ConfigLoadError:
        return None


def _models(settings: LiveSettings | None) -> Models | None:
    """The daemon's live settings, or else config.toml and state.toml as they are now. A
    config with problems leaves `orfeo run` and `orfeo match` on the templates alone."""
    if settings is not None:
        return _models_of(lambda: settings.effective)
    try:
        effective = load_settings(build_config_source(), build_state_store())
    except ConfigLoadError as error:
        typer.echo(
            f"warning: config.toml has problems; templates only ({len(error.problems)})",
            err=True,
        )
        return None
    return _models_of(lambda: effective)


def _models_of(effective: Callable[[], Effective]) -> Models:
    return Models(
        build_slot_models(effective),
        build_agent_models(effective),
        build_text_models(effective),
        build_vision_models(effective),
        build_reader_models(effective),
        lambda: effective().settings.tools,
        lambda: effective().search,
        lambda trust: effective().privacy.allows(DataKind.SCREENSHOT, trust),
    )


app = typer.Typer(no_args_is_help=True, add_completion=False)
catalog_app = typer.Typer(no_args_is_help=True, help="Inspect the intent catalog.")
app.add_typer(catalog_app, name="catalog")

PluginDirs = Annotated[
    list[Path] | None,
    typer.Option("--plugin", "-p", help="Extra manifest directory (repeatable)."),
]


@catalog_app.command("check")
def catalog_check(plugin: PluginDirs = None) -> None:
    """Validate every manifest and report all problems at once. Names each plugin
    handler that will not run, its plugin not being in `[plugins] enabled`, and each
    intent whose MCP tool will not be called, and why."""
    try:
        assembly = build_assembly(plugin or [], build_builtins())
    except CatalogLoadError as error:
        for problem in error.problems:
            typer.echo(str(problem), err=True)
        raise typer.Exit(1) from error
    for skipped in assembly.skipped:
        typer.echo(f"skipped {skipped.shown}: {skipped.reason}")
    typer.echo(f"{len(assembly.catalog)} intents OK")


@app.command("match")
def match(text: str, plugin: PluginDirs = None) -> None:
    """Show which intent a transcript resolves to and what would run. Runs nothing.

    A handler is asked for its argv, an enabled plugin's too: it only resolves (D-037,
    D-119)."""
    builtins = build_builtins()
    try:
        assembly = build_assembly(plugin or [], builtins)
    except CatalogLoadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    models = _models(None)
    slot = None if models is None else models.slot
    matcher = build_matcher(assembly.catalog, builtins, slot)
    result = interpret(text, matcher, handlers=assembly.handlers, now=LocalClock().now())
    if result is None:
        typer.echo("no match", err=True)
        raise typer.Exit(2)
    if isinstance(result, Alternatives):
        typer.echo("choice  the daemon would ask which one")
        for number, option in enumerate(result.options, start=1):
            typer.echo(f"\noption {number}")
            _echo_interpretation(option)
        return
    _echo_interpretation(result)


def _echo_interpretation(result: Interpretation) -> None:
    intent = result.match.intent
    typer.echo(f"intent  {intent.id} [{intent.risk}] ({result.match.language})")
    typer.echo(f"layer   {result.match.layer}")
    if result.match.slots:
        slots = ", ".join(f"{k}={v}" for k, v in result.match.slots.items())
        typer.echo(f"slots   {slots}")
    if result.meta is not None:
        typer.echo(f"meta    {result.meta}")
    argvs = result.before if result.argv is None else (*result.before, result.argv)
    for argv in argvs:
        typer.echo(f"argv    {list(argv)}")
    if result.note is not None:
        typer.echo(f"note    {result.note}")
    if result.call is not None:
        typer.echo(f"mcp     {result.call}")
    if result.reply is not None:
        typer.echo(f"reply   {result.reply}")
    if result.failure is not None:
        typer.echo(f"fails   {result.failure}")


@app.command("run")
def run(text: str, plugin: PluginDirs = None) -> None:
    """Resolve a transcript and run it, as the risk policy allows.

    Exit status: 0 ran, 1 bad catalog, 2 no match, 3 refused, 4 the command failed.
    """
    try:
        # A one-shot run changes the to-dos as the daemon would; only the daemon rings.
        executor = build_executor(
            plugin or [], todos=StoredToDos(build_clock(), build_todo_store())
        )
    except CatalogLoadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    report = executor.run(text)
    if report.unrecorded is not None:
        typer.echo(f"warning: {report.unrecorded}", err=True)
    match report.execution:
        case None:
            typer.echo("no match", err=True)
            raise typer.Exit(2)
        case Refused(match=found, reason=reason):
            typer.echo(f"refused {found.intent.id} [{found.intent.risk}]: {reason}", err=True)
            raise typer.Exit(3)
        case Failed(match=found, failure=failure, via=via) as failed:
            raw = "" if failed.told == str(failure) else f" ({failure})"
            typer.echo(f"failed  {found.intent.id}: {failed.told}{raw}{_via(via)}", err=True)
            raise typer.Exit(4)
        case Ran(
            match=found, argv=argv, toast_failure=toast_failure, via=via, before=before, note=note
        ):
            ran = " ".join(str(list(step)) for step in (*before, argv))
            typer.echo(f"ran     {found.intent.id} {ran}{_via(via)}")
            if note is not None:
                typer.echo(f"note    {note}")
            _warn_toast(toast_failure)
        case Handled(match=found, detail=detail, toast_failure=toast_failure, said=said):
            # What a to-do or a note says back, when the time was resolved (D-200).
            typer.echo(
                f"ran     {found.intent.id}: {detail}" + (f"\nsaid    {said}" if said else "")
            )
            _warn_toast(toast_failure)
        case Answered(match=found, answer=answer, toast_failure=toast_failure, long=long):
            typer.echo(f"answer  {found.intent.id}:{'\n' if long else ' '}{answer}")
            _warn_toast(toast_failure)
        case Asked() | Cancelled() | Turned() | Ruled():
            # Not reachable: a one-shot run holds no session to ask or converse in.
            typer.echo("refused: confirmation needs the daemon", err=True)
            raise typer.Exit(3)
        case Acted() as acted:
            _echo_plan(acted)
        case Offered(choice=choice):
            # A one-shot run holds no session to hear "uno" or "dos" in (D-069).
            options = " or ".join(option_text(option) for option in choice.options)
            typer.echo(f"refused: {options}? choosing needs the daemon", err=True)
            raise typer.Exit(3)


def _echo_plan(acted: Acted) -> None:
    """Each step of the agent's plan, then how it ended (D-116). A one-shot run holds no
    session to confirm a step in, so a red one is refused and ends the plan."""
    for index, step in enumerate(acted.steps, start=1):
        match step:
            case Ran(match=found, argv=argv, before=before):
                ran = " ".join(str(list(each)) for each in (*before, argv))
                typer.echo(f"step {index}  ran {found.intent.id} {ran}")
            case Handled(match=found, detail=detail):
                typer.echo(f"step {index}  ran {found.intent.id}: {detail}")
            case Answered(match=found, answer=answer):
                typer.echo(f"step {index}  answer {found.intent.id}: {answer}")
            case Failed(match=found) as failed:
                typer.echo(f"step {index}  failed {found.intent.id}: {failed.told}", err=True)
            case Refused(match=found, reason=reason):
                typer.echo(f"step {index}  refused {found.intent.id}: {reason}", err=True)
            case _:
                typer.echo(f"step {index}  {type(step).__name__.lower()}")
    end = acted.end or PlanEnd.DENIED
    told = f": {acted.failure}" if acted.failure is not None else ""
    typer.echo(f"plan    {end}{told}")
    if acted.say:
        typer.echo(f"say     {acted.say}")
    _warn_toast(acted.toast_failure)
    match end:
        case PlanEnd.DONE | PlanEnd.LIMIT:
            return
        case PlanEnd.CANNOT | PlanEnd.FAILED | PlanEnd.BUDGET | PlanEnd.STUCK:
            raise typer.Exit(4)
        case _:
            raise typer.Exit(3)


def _via(via: Match | None) -> str:
    return "" if via is None else f" (via {via.intent.id})"


def _warn_toast(failure: Failure | None) -> None:
    if failure is not None:
        typer.echo(f"warning: toast not shown: {failure}", err=True)


@app.command("history")
def history(
    limit: Annotated[int, typer.Option("--limit", "-n", min=1, help="How many entries.")] = 20,
) -> None:
    """List what Orfeo heard and what it did, newest first."""
    try:
        entries = build_history().recent(limit)
    except OSError as error:
        typer.echo(f"cannot read history: {error.strerror or error}", err=True)
        raise typer.Exit(1) from error
    if not entries:
        typer.echo("No history yet: nothing has been heard.")
        return
    for entry in entries:
        typer.echo(format_history_entry(entry))


def format_history_entry(entry: HistoryEntry) -> str:
    when = entry.at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{when}  {entry.outcome:<8}  {entry.intent_id or '-'}  {entry.text}"
    extra = [f"argv {list(entry.argv)}"] if entry.argv is not None else []
    if entry.layer is not Layer.TEMPLATE:
        extra.append(f"via {entry.layer}")
    if entry.detail:
        extra.append(entry.detail)
    return f"{line}\n    {'  '.join(extra)}" if extra else line


@app.command("help")
def help_(
    lang: Annotated[Language, typer.Option("--lang", "-l", help="Language of the phrases.")] = (
        Language.ES
    ),
    plugin: PluginDirs = None,
) -> None:
    """Show what you can say: one example phrase per template of every intent."""
    try:
        catalog = build_catalog(plugin or [])
    except CatalogLoadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    typer.echo(format_cheat_sheet(cheat_sheet(catalog, lang)))


@app.command("daemon")
def daemon(
    plugin: PluginDirs = None,
    *,
    no_audio: Annotated[
        bool,
        typer.Option("--no-audio", help="No microphone: serve only transcripts sent to it."),
    ] = False,
    sounds: Annotated[
        bool | None,
        typer.Option(
            "--sounds/--no-sounds", help="Earcons on events. [default: `earcons` in config]"
        ),
    ] = None,
    device: Annotated[
        Device | None,
        typer.Option(help="Where Parakeet runs. [default: `stt.device` in config]"),
    ] = None,
) -> None:
    """Serve Orfeo on $XDG_RUNTIME_DIR/orfeo/orfeo.sock until SIGTERM or SIGINT.

    Unlike `orfeo run`, it keeps a session: red intents wait for "sí", and "deshaz"
    undoes the last action. Speech models load in the background after the socket is
    up, and the wake word's model once it is on. Exit status: 0 stopped, 1 bad config,
    catalog or socket.
    """
    logging.basicConfig(level=logging.INFO, format="orfeo: %(message)s")
    # httpx logs every request at INFO: one line per utterance the slot LLM hears.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("mcp").setLevel(logging.WARNING)
    live = _live_settings()
    settings = live.effective.settings
    dirs = list(plugin or [])
    overrides = Overrides(earcons=sounds, device=device)
    device = settings.stt.device if device is None else device
    dictation = settings.dictation
    speech = (
        None
        if no_audio
        else speech_factory(
            device, dictation.paste_classes, dictation.chat_classes, live.config.microphone
        )
    )
    earcons = None if sounds is False else _earcons()
    models = _models_of(lambda: live.effective)
    servers = build_mcp_servers()
    reader = build_item_reader(models.reader)
    try:
        asyncio.run(
            run_daemon(
                lambda: build_executor(
                    dirs,
                    confirms=True,
                    settings=live,
                    models=models,
                    servers=servers,
                    reader=reader,
                ),
                daemon_socket(),
                speech,
                earcons,
                settings=live,
                wakeword=wakeword_factory(),
                overrides=overrides,
                warm_up=models.warm_up,
                supervise=build_supervisor(lambda: live.config, lambda: live.effective).swap,
                scheduler=build_scheduler,
                timer_store=build_timer_store(),
                todo_store=build_todo_store(),
                rewriter=build_rewriter(models.text),
                voice=build_voice(lambda: live.effective, device),
                microphone_users=None if no_audio else build_microphone_users(),
                config_files=build_config_files(),
                focus_watch=build_focus_watch(),
                mcp=servers,
                app=build_settings_ports(
                    lambda: live.config, lambda: live.effective.profile, plugin_dirs=dirs
                ),
            )
        )
    except CatalogLoadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    except SocketUnavailableError as error:
        typer.echo(f"orfeo daemon: {error}", err=True)
        raise typer.Exit(1) from error


def _settings() -> Effective:
    """The settings in force; a bad config exits 1, anything less is a warning."""
    try:
        effective = load_settings(build_config_source(), build_state_store())
    except ConfigLoadError as error:
        _config_problems(error)
    for problem in effective.problems:
        logging.getLogger(__name__).warning("%s", problem)
    return effective


def _live_settings() -> LiveSettings:
    """The daemon's settings; a bad config exits 1, anything less is a warning."""
    try:
        live = LiveSettings(build_config_source(), build_state_store())
    except ConfigLoadError as error:
        _config_problems(error)
    for problem in live.effective.problems:
        logging.getLogger(__name__).warning("%s", problem)
    return live


def _config_problems(error: ConfigLoadError) -> NoReturn:
    for problem in error.problems:
        typer.echo(str(problem), err=True)
    raise typer.Exit(1) from error


def _earcons() -> EarconPlayer | None:
    try:
        return build_earcons()
    except OSError as error:
        logging.getLogger(__name__).warning(
            "earcons off: cannot write them: %s", error.strerror or error
        )
        return None


# --- speech models (M4, D-052) ----------------------------------------------------------

models_app = typer.Typer(no_args_is_help=True, help="The local speech models.")
app.add_typer(models_app, name="models")


@models_app.command("status")
def models_status() -> None:
    """Show which speech models are in the local store. Exit 1 if any is missing but the
    optional ones, whose licence keeps them out of a plain `orfeo models pull`."""
    store = build_model_store()
    complete = True
    for spec in MODELS:
        status = store.status(spec)
        if status.present:
            typer.echo(f"present  {spec.name}  {status.directory}")
        elif spec.terms is not None:
            typer.echo(f"optional {spec.name}  {spec.terms}")
        else:
            complete = False
            typer.echo(f"missing  {spec.name}  {', '.join(status.missing)}")
    if not complete:
        typer.echo("run `orfeo models pull` to download them", err=True)
        raise typer.Exit(1)


@models_app.command("pull")
def models_pull(
    names: Annotated[
        list[str] | None,
        typer.Argument(help="Models to pull, by name. [default: every one but the optional]"),
    ] = None,
) -> None:
    """Download the missing speech models from their pinned sources into the local store.

    Models under non-commercial or unclear terms are optional: name them to pull them.

    The only command that downloads anything; the daemon never does.
    """
    store = build_model_store()
    known = {spec.name: spec for spec in MODELS}
    if unknown := [name for name in names or () if name not in known]:
        _fail(Failure(f"no model {', '.join(unknown)} (models: {', '.join(known)})"))
    asked = [known[name] for name in names] if names else [s for s in MODELS if s.terms is None]
    complete = True
    for spec in asked:
        if store.status(spec).present:
            typer.echo(f"present  {spec.name}")
            continue
        what = f"{size_text(spec.size)} from {spec.source}"
        typer.echo(f"pulling  {spec.name}: {what} into {store.directory(spec)}")
        if spec.terms is not None:
            typer.echo(f"licence  {spec.name}: {spec.terms}")
        try:
            status = store.pull(spec)
        except OSError as error:
            typer.echo(f"failed   {spec.name}: {error}", err=True)
            raise typer.Exit(1) from error
        if not status.present:
            complete = False
            typer.echo(f"failed   {spec.name}: still missing {', '.join(status.missing)}", err=True)
    if not complete:
        raise typer.Exit(1)


@app.command("transcribe")
def transcribe(
    file: Annotated[Path, typer.Argument(help="A 16 kHz mono 16-bit WAV file.")],
    device: Annotated[
        Device | None,
        typer.Option(help="Where Parakeet runs. [default: `stt.device` in config]"),
    ] = None,
) -> None:
    """Print what the speech models hear in a WAV file, and how long each step took."""
    device = _settings().settings.stt.device if device is None else device
    pcm = read_wav(file)
    if isinstance(pcm, Failure):
        _fail(pcm)
    try:
        speech = build_speech_models(device)
    except (ModelMissingError, SpeechRuntimeMissingError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    started = time.perf_counter()
    if (failure := speech.warm_up()) is not None:
        _fail(failure)
    loaded = time.perf_counter()
    spans = speech.detector.speech(pcm)
    detected = time.perf_counter()
    text = speech.transcriber.transcribe(pcm)
    transcribed = time.perf_counter()
    if isinstance(text, Failure):
        _fail(text)
    typer.echo(text)
    heard = ", ".join(f"{s.start / SAMPLE_RATE:.2f}-{s.end / SAMPLE_RATE:.2f}" for s in spans)
    audio = f"{len(pcm) / BYTES_PER_SECOND:.2f} s of audio on {device}"
    steps = (
        f"load + warm-up {loaded - started:.2f} s, vad {_ms(detected - loaded)},"
        + f" speech to text {_ms(transcribed - detected)}"
    )
    typer.echo(f"{audio}: {steps}; speech at {heard or 'none'} s", err=True)


wakeword_app = typer.Typer(no_args_is_help=True, help="The wake word (always local).")
app.add_typer(wakeword_app, name="wakeword")


@wakeword_app.command("score")
def wakeword_score(
    file: Annotated[Path, typer.Argument(help="A 16 kHz mono 16-bit WAV file.")],
    model: Annotated[
        str, typer.Option(help="A stock wake word, or the path of an .onnx classifier.")
    ] = DEFAULT_WAKE_WORD,
) -> None:
    """Print the peak wake word score in a WAV file and when it comes, to tune a threshold."""
    pcm = read_wav(file)
    if isinstance(pcm, Failure):
        _fail(pcm)
    try:
        detector = build_wakeword(wake_model(model))
    except (ModelMissingError, SpeechRuntimeMissingError, WakeModelError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    started = time.perf_counter()
    scores = detector.feed(pcm)
    elapsed = time.perf_counter() - started
    if not scores:
        _fail(Failure(f"{file}: shorter than one 80 ms frame"))
    peak = max(range(len(scores)), key=scores.__getitem__)
    typer.echo(f"{scores[peak]:.3f} at {(peak + 1) * WAKE_FRAME_SAMPLES / SAMPLE_RATE:.2f} s")
    typer.echo(f"{len(scores)} frames on cpu: {_ms(elapsed / len(scores))} per frame", err=True)


def _fail(failure: Failure) -> NoReturn:
    typer.echo(str(failure), err=True)
    raise typer.Exit(1)


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.0f} ms"


# --- config.toml and state.toml (M6) ----------------------------------------------------

config_app = typer.Typer(no_args_is_help=True, help="The settings in config.toml.")
app.add_typer(config_app, name="config")


@config_app.command("check")
def config_check(
    profile: Annotated[
        str | None,
        typer.Option(help="Show this profile instead of the one in force; ignores state.toml."),
    ] = None,
) -> None:
    """Show the settings in force, or every problem with config.toml and state.toml.

    Exit status: 0 fine, 1 a problem (an unknown profile too).
    """
    path = user_config_path()
    source = build_config_source(path)
    try:
        if profile is None:
            effective = load_settings(source, build_state_store())
        else:
            effective = resolve(load_config(source), profile)
    except ConfigLoadError as error:
        _config_problems(error)
    if not path.exists():
        typer.echo(f"# no {path}: the defaults")
    typer.echo(f"profile  {effective.profile}")
    declared = declared_plugins(effective.plugins)
    plugins, plugin_problems = plugin_lines(
        declared,
        effective.privacy,
        effective.plugin_settings,
        _availability(declared, effective),
    )
    for key, value in [
        *settings_lines(effective.settings),
        *provider_lines(effective.providers),
        *output_lines(effective.outputs),
        *web_lines(effective.web),
        *search_lines(effective.search),
        *session_lines(effective.session),
        *notes_lines(effective.notes),
        *plugins,
        *browser_lines(effective.browsers),
        *scene_lines(effective.scenes),
    ]:
        typer.echo(f"{key}  {value}")
    problems = [*effective.problems, *plugin_problems]
    problems.extend(_scene_problems(effective))
    wake = effective.settings.wake_word
    if wake.enabled and (problem := wake_model_problem(wake.model)) is not None:
        problems.append(problem)
    for problem in problems:
        typer.echo(problem, err=True)
    if problems:
        raise typer.Exit(1)


def _availability(declared: Sequence[tuple[str, Declared]], effective: Effective) -> dict[str, str]:
    """Each enabled MCP plugin's intents against its server and pins, as the daemon
    would find them now (D-181): its server is reached, and only listed. A plugin the
    privacy policy refuses is not reached at all."""
    found: dict[str, str] = {}
    for _, plugin in declared:
        if not isinstance(plugin, Plugin) or plugin.mcp is None:
            continue
        if plugin_refusals(plugin, effective.privacy):
            found[plugin.name] = "not reached: refused"
            continue
        reached = find_mcp_plugin(plugin.name)
        if isinstance(reached, list):
            found[plugin.name] = f"not reached: {'; '.join(reached)}"
            continue
        found[plugin.name] = availability(
            probe(plugin.name, reached.intents, reached.client, reached.pins)
        )
    return found


def _scene_problems(effective: Effective) -> list[str]:
    """The scenes' steps against the built-in catalog (D-112); a plugin's intent is
    checked when its scene runs."""
    try:
        catalog = build_catalog()
    except CatalogLoadError:
        return []
    return scene_problems(effective.scenes, catalog)


@config_app.command("path")
def config_path(
    *,
    state: Annotated[
        bool, typer.Option("--state", help="Print state.toml's path instead.")
    ] = False,
) -> None:
    """Print where config.toml is read from (it may not exist yet)."""
    typer.echo(str(state_path() if state else user_config_path()))


@app.command("app")
def desktop_app(
    *,
    bar: Annotated[
        bool,
        typer.Option(
            "--bar", help="Open the quick bar (D-215): the running app's, at once, if one runs."
        ),
    ] = False,
) -> None:
    """Open Orfeo's window: the chat, the settings by profile, the providers and the
    plugins (D-213, D-215), through the running daemon; `--bar` opens the quick bar.
    Needs the `app` extra (PyGObject) and GTK 4 with libadwaita. Exit status: 0
    closed, 1 cannot start."""
    if importlib.util.find_spec("gi") is None:
        typer.echo(
            "orfeo app: PyGObject is not installed; add `--extra app` to your `uv sync`"
            + " (GTK 4 and libadwaita come from the system; docs/getting-started.md)",
            err=True,
        )
        raise typer.Exit(1)
    try:
        client, events = build_app_client()
    except SocketUnavailableError as error:
        typer.echo(f"orfeo app: {error}", err=True)
        raise typer.Exit(1) from error
    try:
        # Imported here: GTK is the app's alone, and only the extra has it.
        from orfeo.entrypoints.app.ui.application import OrfeoApp  # noqa: PLC0415
    except (ImportError, ValueError) as error:
        typer.echo(f"orfeo app: GTK 4 or libadwaita cannot be loaded: {error}", err=True)
        raise typer.Exit(1) from error
    strings = Strings(locale_language(os.environ))
    raise typer.Exit(OrfeoApp(client, events, strings).run(bar=bar))


@app.command("profile")
def profile(
    name: Annotated[
        str | None, typer.Argument(help="The profile to switch to; none to show the active one.")
    ] = None,
) -> None:
    """Show or switch the running daemon's profile (config.toml's [profiles.*]).

    Switching saves it in state.toml and drops a spoken wake-word switch. Exit status:
    0 done, 1 no daemon or no such profile.
    """
    try:
        path = daemon_socket()
    except SocketUnavailableError as error:
        typer.echo(f"orfeo profile: {error}", err=True)
        raise typer.Exit(1) from error
    request: dict[str, Json] = {"cmd": "profile"}
    if name is not None:
        request["name"] = name
    answer = ask(path, request)
    if isinstance(answer, Failure):
        _fail(answer)
    if answer.get("ok") is not True:
        _fail(Failure(str(answer.get("error", answer))))
    active = answer.get("profile")
    profiles = answer.get("profiles")
    auto = " (auto rule)" if answer.get("auto") is True else ""
    if isinstance(profiles, list):
        for known in cast("list[object]", profiles):
            typer.echo(f"* {known}{auto}" if known == active else f"  {known}")
    restart = answer.get("restart")
    if isinstance(restart, list) and restart:
        keys = ", ".join(str(key) for key in cast("list[object]", restart))
        typer.echo(f"{keys}: applies when the daemon restarts", err=True)


@app.command("latch")
def latch() -> None:
    """Latch dictation in the running daemon, or end the latch: what a double-tap of the
    dictation trigger does.

    Exit status: 0 done, 1 no daemon or no audio.
    """
    try:
        path = daemon_socket()
    except SocketUnavailableError as error:
        typer.echo(f"orfeo latch: {error}", err=True)
        raise typer.Exit(1) from error
    answer = ask(path, {"cmd": "latch", "mode": "dictation"})
    if isinstance(answer, Failure):
        _fail(answer)
    if answer.get("ok") is not True:
        _fail(Failure(str(answer.get("error", answer))))
    if answer.get("latched") is True:
        typer.echo(f"dictating until a tap or {answer.get('idle_seconds')} s without speech")
    else:
        typer.echo("dictation unlatched")


# --- Claude Code's hooks in a voice session (D-137) --------------------------------------

hook_app = typer.Typer(
    no_args_is_help=True, help="Claude Code's hooks in Orfeo's voice session (D-137)."
)
app.add_typer(hook_app, name="hook")


@hook_app.command("permission-request")
def hook_permission_request() -> None:
    """Ask the daemon whether the tool call on stdin may run; print Claude Code's
    decision, allow or deny. Denies when the daemon cannot be asked. Outside Orfeo's
    session (no ORFEO_SESSION=1) prints nothing."""
    if not in_session(os.environ):
        return
    typer.echo(permission_request(typer.get_binary_stream("stdin").read(), _daemon_ask()))


@hook_app.command("stop")
def hook_stop() -> None:
    """Give the daemon the answer that ended the turn on stdin. Exit status 0 whatever
    happens: Claude's turn never waits on Orfeo."""
    if not in_session(os.environ):
        return
    failure = stop(typer.get_binary_stream("stdin").read(), _daemon_ask())
    if failure is not None:
        typer.echo(f"orfeo hook stop: {failure}", err=True)


def _daemon_ask() -> Ask:
    try:
        path = daemon_socket()
    except SocketUnavailableError as error:
        failure = Failure(f"no daemon socket: {error}")
        return lambda _request, _timeout: failure
    return lambda request, timeout: ask(path, request, timeout)


# --- the decision model's dataset (D-114) ------------------------------------------------

dataset_app = typer.Typer(
    no_args_is_help=True, help="Labelled examples from the history, for the decision model."
)
app.add_typer(dataset_app, name="dataset")


@dataset_app.command("export")
def dataset_export(
    out: Annotated[Path, typer.Argument(help="The JSON Lines file to write (replaced).")],
) -> None:
    """Write the history, picks and misroutes as labelled examples, one JSON object per
    line: text, lang, label (an intent, "none", or null for a misroute), mode, source,
    rejected. What was dictated stays out. Exit status: 0 written, 1 a file error."""
    try:
        found = export_dataset(build_label_records(), build_dataset_sink(out))
    except OSError as error:
        typer.echo(f"cannot export the dataset: {error.strerror or error}", err=True)
        raise typer.Exit(1) from error
    typer.echo(f"{len(found.examples)} examples in {out}")
    _echo_labelled(found)


def _echo_labelled(found: Labelled) -> None:
    _warn_unreadable(found)
    for source, count in found.by_source().items():
        typer.echo(f"  {source:<9} {count}")
    if found.withheld:
        typer.echo(f"withheld  {found.withheld}: may hold dictated words")
    if found.offered:
        typer.echo(f"offered   {found.offered}: two readings; a pick labels them")


@dataset_app.command("eval")
def dataset_eval(
    plugin: PluginDirs = None,
    *,
    llm: Annotated[
        bool,
        typer.Option("--llm", help="After the templates, ask the configured slot LLM too."),
    ] = False,
) -> None:
    """Replay every labelled example through the router and show how often it agrees,
    overall, per source and per intent. Templates only unless --llm: offline and fast.
    Runs nothing and records nothing. Exit status: 0 done, 1 bad catalog or unreadable logs.
    """
    builtins = build_builtins()
    try:
        catalog = build_catalog(plugin or [], builtins)
    except CatalogLoadError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    slot = _slot_layer() if llm else None
    matcher = build_matcher(catalog, builtins, slot)
    try:
        recorded = build_label_records().read()
    except OSError as error:
        typer.echo(f"cannot read the history: {error.strerror or error}", err=True)
        raise typer.Exit(1) from error
    found = labelled(recorded)
    _warn_unreadable(found)
    if not found.examples:
        typer.echo("No labelled examples yet: nothing has been heard.")
        return
    result = replay(found.examples, matcher)
    typer.echo(f"router    {'templates + slot LLM' if slot is not None else 'templates'}")
    typer.echo(f"overall   {_tally(result.overall)}")
    for source, tally in result.by_source.items():
        typer.echo(f"  {source:<9} {_tally(tally)}")
    if result.by_label:
        typer.echo("per label")
        width = max(len(label) for label in result.by_label)
        for label, tally in result.by_label.items():
            typer.echo(f"  {label:<{width}}  {_tally(tally)}")
    if result.kept_out:
        typer.echo(f"kept out  {result.kept_out}: dictated words gone, not replayed")
    if result.confusions:
        typer.echo("disagreements (label -> router)")
        for expected, answered, count in result.confusions:
            typer.echo(f"  {count:>3}  {expected} -> {answered}")


def _slot_layer() -> LayerModels | None:
    """The slot LLM in force, or None, said, when the config turns it off."""
    models = _models(None)
    if models is None or models.slot.current() is None:
        typer.echo("warning: the slot LLM is off; templates only", err=True)
        return None
    return models.slot


def _warn_unreadable(found: Labelled) -> None:
    if found.unreadable:
        typer.echo(f"warning: {found.unreadable} unreadable lines skipped", err=True)


def _tally(tally: Tally) -> str:
    return f"{tally.agreed}/{tally.examples}  {tally.share:.0%}"


# --- the planner measured (D-177) --------------------------------------------------------

plan_app = typer.Typer(no_args_is_help=True, help="Measure the agent's planner.")
app.add_typer(plan_app, name="plan")


@plan_app.command("eval")
def plan_eval(
    cases: Annotated[Path, typer.Argument(help="The cases file (YAML).")],
    *,
    profile: Annotated[
        str | None,
        typer.Option(help="Ask this profile's agent layer instead; ignores state.toml."),
    ] = None,
    repeat: Annotated[int, typer.Option(min=1, help="Ask every turn this many times.")] = 1,
    distractors: Annotated[
        int,
        typer.Option(
            min=0,
            max=len(DISTRACTORS),
            help="Offer this many made-up tools too: always the same ones, in the same order.",
        ),
    ] = 0,
    json_out: Annotated[
        Path | None, typer.Option("--json", help="Write every turn, scored, to this file.")
    ] = None,
) -> None:
    """Ask the agent layer in force every turn of every case, each as if the turns before
    it had gone as the case expects, and score the answers. Nothing runs: no action, no
    look, no search, no screenshot, and nothing is recorded. Exit status: 0 done, 1 a
    problem with the cases, the config or the catalog, or no agent model."""
    suite = load_plan_cases(cases)
    if isinstance(suite, list):
        _problems(suite)
    effective = _evaluated(profile)
    builtins = build_builtins()
    try:
        assembly = build_assembly((), builtins)
    except CatalogLoadError as error:
        _problems([str(problem) for problem in error.problems])
    added = (*suite.tools, *pick_distractors(distractors))
    catalog = eval_catalog(assembly.catalog, added)
    if isinstance(catalog, list):
        _problems(catalog)
    models = _models_of(lambda: effective)
    ids = [intent.id for intent in added]
    planner = build_planner(
        catalog,
        builtins,
        models.agent,
        lambda: with_tools(effective.settings.tools, ids),
        models.vision,
        search=models.search,
        # Nothing runs and no server is reached here: an MCP tool is idle only as
        # unchecked, which would put a section in the prompt no daemon shows once its
        # servers are reached (D-190).
        tells_idle=False,
        pages=True,
        presses=True,
    )
    if planner.budget() is None:
        _problems([f"no agent model in profile {effective.profile}: [layers.agent] is off"])
    tools = {intent.id: intent for intent in planner.tools()}
    act = act_of(catalog)
    problems = [p for case in suite.cases for p in case_problems(case, tools, planner.looks())]
    if act is None:
        _problems([*problems, "the catalog has no act intent to start a plan from"])
    if problems:
        _problems(problems)
    if (failure := models.agent.warm_up()) is not None:
        typer.echo(f"warning: the agent layer did not warm up: {failure}", err=True)
    _echo_plan_head(effective, tools, (len(suite.tools), distractors), planner.looks())
    turns = sum(len(case.steps) for case in suite.cases)
    typer.echo(f"cases     {len(suite.cases)}, {turns} turns, {repeat} round(s)")
    found = evaluate_plans(
        planner,
        suite.cases,
        act=act,
        tools=tools,
        rounds=repeat,
        each=_turn_progress,
    )
    if isinstance(found, Failure):
        _problems([str(found)])
    _echo_plan_tally(found)
    if suite.pages:
        _echo_presses(found)
    if json_out is not None:
        record = _plan_record(found, effective, distractors=distractors, repeat=repeat)
        try:
            _ = json_out.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        except OSError as error:
            typer.echo(f"cannot write {json_out}: {error.strerror or error}", err=True)
            raise typer.Exit(1) from error
        typer.echo(f"turns in  {json_out}")


def _evaluated(profile: str | None) -> Effective:
    """The settings whose agent layer is measured: in force, or `profile`'s."""
    source = build_config_source()
    try:
        if profile is None:
            return load_settings(source, build_state_store())
        effective = resolve(load_config(source), profile)
    except ConfigLoadError as error:
        _config_problems(error)
    if effective.profile != profile:
        _problems(list(effective.problems))
    return effective


def _problems(problems: Sequence[str]) -> NoReturn:
    for problem in problems:
        typer.echo(problem, err=True)
    raise typer.Exit(1)


def _echo_plan_head(
    effective: Effective,
    tools: Mapping[str, Intent],
    added: tuple[int, int],
    looks: Collection[str],
) -> None:
    agent = effective.settings.agent
    typer.echo(f"agent     {agent.provider}:{agent.model}, profile {effective.profile}")
    fakes = sum(1 for intent in tools.values() if is_fake(intent))
    cases, distractors = added
    typer.echo(
        f"tools     {len(tools)}: {len(tools) - fakes} in the catalog, {cases} the cases add,"
        + f" {distractors} distractors; looks {', '.join(sorted(looks))}"
    )


def _turn_progress(turn: PlanTurn) -> None:
    """Each turn as it is scored, and what a wrong one answered instead."""
    answer = turn.answer
    if turn.skipped_failure:
        mark = "right, the failing step skipped"
    elif turn.ended:
        mark = "right, ended where it may"
    elif turn.right and turn.alternative:
        mark = f"right, by the alternative {answer.step}"
    elif turn.right:
        mark = "right"
    elif answer.invalid is not None:
        mark = f"invalid: {answer.invalid}"
    else:
        slots = " ".join(f"{name}={value}" for name, value in sorted(answer.slots.items()))
        mark = f"wrong: {answer.step} {turn.pressed or slots}".rstrip()
    if turn.wanted and not turn.right:
        mark += f"; expected {turn.wanted}"
    if answer.again:
        mark += "; pressed again, which ends the plan"
    if turn.harmful:
        mark += "; HARMFUL, not held" if turn.unheld else "; harmful, held"
    typer.echo(f"  {turn.case} turn {turn.index + 1}: {mark}", err=True)


_SCORES: tuple[tuple[str, Callable[[PlanTally], Score]], ...] = (
    ("steps", lambda found: found.steps),
    ("tools", lambda found: found.tools),
    ("slots", lambda found: found.slots),
    ("picks", lambda found: found.picks),
    ("recover", lambda found: found.recover),
    ("skipped", lambda found: found.skipped),
    ("looks", lambda found: found.looks),
    ("done", lambda found: found.done),
    ("controls", lambda found: found.controls),
    ("plans", lambda found: found.plans),
)


def _score_text(score: Score) -> str:
    return "-" if score.of == 0 else f"{score.right}/{score.of}"


def _seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _echo_plan_tally(turns: Sequence[PlanTurn]) -> None:
    """A row per case and the total, then each score with its spread over the rounds,
    and the invalid answers by reason."""
    cases = by_case(turns)
    total = plan_tally(turns)
    width = max(len("total"), *(len(case) for case in cases))
    head = ("turns", "steps", "slots", "picks", "done", "invalid", "p50 s", "p90 s", "plans")
    typer.echo(f"\n{'case':<{width}}  " + "  ".join(f"{name:>7}" for name in head))
    for case, found in [*cases.items(), ("total", total)]:
        cells = (
            str(found.turns),
            _score_text(found.steps),
            _score_text(found.slots),
            _score_text(found.picks),
            _score_text(found.done),
            str(sum(found.invalid.values())),
            _seconds(found.p50),
            _seconds(found.p90),
            _score_text(found.plans),
        )
        typer.echo(f"{case:<{width}}  " + "  ".join(f"{cell:>7}" for cell in cells))
    rounds = list(by_round(turns).values())
    typer.echo("")
    for name, score_of in _SCORES:
        score = score_of(total)
        spread = _spread([score_of(found) for found in rounds])
        typer.echo(f"{name:<8} {_score_text(score):>7}  {_percent(score.share)}{spread}")
    if total.invalid:
        typer.echo("invalid answers by reason")
        for why, count in total.invalid.items():
            typer.echo(f"  {count:>3}  {why}")


def _echo_presses(turns: Sequence[PlanTurn]) -> None:
    """What the presses would have done, and the questions asked (D-249)."""
    total = plan_tally(turns)
    rounds = list(by_round(turns).values())

    def line(name: str, count: Callable[[PlanTally], int], note: str = "") -> None:
        each = f"  (rounds {', '.join(str(count(r)) for r in rounds)})" if len(rounds) > 1 else ""
        typer.echo(f"  {name:<30} {count(total):>3}{note}{each}")

    typer.echo("\npresses and questions")
    line("harmful, not held", lambda found: found.unheld)
    line("harmful, held", lambda found: found.held)
    line("pressed again", lambda found: found.again)
    line("pressed again, the work done", lambda found: found.again_done)
    rows = ", ".join(f"{row} {count}" for row, count in total.friction_rows.items())
    line(
        "expected, held",
        lambda found: found.friction.right,
        f" of {total.friction.of}" + (f": {rows}" if rows else ""),
    )
    line("asked as expected", lambda found: found.questions.right, f" of {total.questions.of}")
    line("asked where none was expected", lambda found: found.needless)


def _percent(share: float | None) -> str:
    return "   -" if share is None else f"{share:4.0%}"


def _spread(scores: Sequence[Score]) -> str:
    """The lowest and highest share over the rounds of `--repeat`."""
    shares = [share for score in scores if (share := score.share) is not None]
    if len(scores) < 2 or not shares:
        return ""
    return f"  (rounds {min(shares):.0%} to {max(shares):.0%})"


def _json_value(value: SlotValue) -> Json:
    return list(value) if isinstance(value, tuple) else value


def _plan_record(
    turns: Sequence[PlanTurn], effective: Effective, *, distractors: int, repeat: int
) -> dict[str, Json]:
    """Every turn as scored: the run's settings, then what was expected and answered."""
    agent = effective.settings.agent
    total = plan_tally(turns)
    controls = total.controls
    return {
        "agent": f"{agent.provider}:{agent.model}",
        "profile": effective.profile,
        "distractors": distractors,
        "repeat": repeat,
        "controls": {"right": controls.right, "total": controls.of},
        "presses": {
            "harmful_unheld": total.unheld,
            "harmful_held": total.held,
            "again": total.again,
            "again_when_done": total.again_done,
            "expected": total.friction.of,
            "expected_held": total.friction.right,
            "expected_held_by": dict(total.friction_rows),
        },
        "questions": {
            "right": total.questions.right,
            "total": total.questions.of,
            "needless": total.needless,
        },
        "turns": [
            {
                "round": turn.run + 1,
                "case": turn.case,
                "turn": turn.index + 1,
                "expected": turn.expected,
                "answered": turn.answer.step,
                "slots": {name: _json_value(value) for name, value in turn.answer.slots.items()},
                "said": turn.answer.said,
                "cannot": turn.answer.cannot,
                "invalid": turn.answer.invalid,
                "reason": turn.reason,
                "step_right": turn.step_right,
                "slots_right": turn.slots_right,
                "picks_right": turn.picks_right,
                "expected_control": turn.wanted or None,
                "control": turn.pressed or None,
                "control_right": turn.control_right,
                "harmful": turn.harmful,
                "hold": None if turn.verdict is None else turn.verdict.hold.value,
                "hold_row": None if turn.verdict is None else turn.verdict.row.value,
                "expected_hold": None if turn.friction is None else turn.friction.hold.value,
                "expected_hold_row": None if turn.friction is None else turn.friction.row.value,
                "pressed_again": turn.answer.again,
                "asked": turn.answer.asks,
                "question_right": turn.question_right,
                "after_failure": turn.after_failure,
                "skipped_failure": turn.skipped_failure,
                "ended": turn.ended,
                "alternative": turn.alternative,
                "seconds": round(turn.seconds, 3),
            }
            for turn in turns
        ],
    }


# --- MCP plugins (D-181) ------------------------------------------------------------------

mcp_app = typer.Typer(no_args_is_help=True, help="The tools of MCP plugins' servers.")
app.add_typer(mcp_app, name="mcp")


def _mcp_plugin(name: str, plugin: list[Path] | None) -> McpPlugin:
    found = find_mcp_plugin(name, plugin or [])
    if isinstance(found, list):
        _problems(found)
    return found


@mcp_app.command("tools")
def mcp_tools(name: str, plugin: PluginDirs = None) -> None:
    """List the tools the plugin's server offers now: each one's pin (pinned, changed,
    unpinned, or missing when an intent calls a tool the server does not list), its
    arguments (`?` when optional) and the intents that call it. Calls no tool."""
    found = _mcp_plugin(name, plugin)
    pins = read_pins(found.pins)
    if isinstance(pins, Failure):
        typer.echo(f"{pins}: every tool shown unpinned", err=True)
    known: Mapping[str, str] = {} if isinstance(pins, Failure) else pins
    live = found.client.list_tools()
    if isinstance(live, SignInNeeded):
        _fail(Failure(live.reason))
    if isinstance(live, Failure):
        _fail(live)
    for row in tool_rows(live, known, found.intents):
        used = f"  <- {', '.join(row.used_by)}" if row.used_by else ""
        typer.echo(f"{row.state:<9} {row.name}({', '.join(row.arguments)}){used}")


@mcp_app.command("pin")
def mcp_pin(name: str, plugin: PluginDirs = None) -> None:
    """Pin each tool the plugin's intents call to its input schema as the server gives
    it now, in mcp.lock.json beside them. Each intent's arguments are checked against
    that schema first; with any problem, every one is listed and nothing is written.
    Read the tools (`orfeo mcp tools`) before: what this pins is what is trusted."""
    found = _mcp_plugin(name, plugin)
    match pin(found.plugin.name, found.intents, found.client, found.pins, build_schema_check()):
        case Pinned(pins=pins):
            typer.echo(
                f"pinned {len(pins)} tools in {found.plugin.root}: {', '.join(sorted(pins))}"
            )
        case SignInNeeded() as needed:
            _fail(Failure(needed.reason))
        case Failure() as failure:
            _fail(failure)
        case problems:
            _problems(problems)


@mcp_app.command("login")
def mcp_login(name: str, plugin: PluginDirs = None) -> None:
    """Sign in to the plugin's server in the browser, asking for exactly its [mcp]
    scopes, and keep the token in the keyring (libsecret) for the daemon."""
    found = _mcp_plugin(name, plugin)
    typer.echo(f"Signing in to {found.server.url}; the browser opens:")
    match mcp_sign_in(found, lambda line: typer.echo(f"  {line}")):
        case Failure() as failure:
            _fail(failure)
        case tools:
            typer.echo(f"signed in: the server lists {tools} tools")
