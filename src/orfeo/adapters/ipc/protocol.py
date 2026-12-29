"""The socket protocol's request shape (D-046): newline-delimited JSON, one per line.

Only the shape lives here; what a request does is the daemon's business.
"""

import json
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from orfeo.domain.settings_edit import TomlValue

# A request line longer than this is refused and its connection closed.
MAX_LINE = 64 * 1024

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type RequestId = str | int | None


class _Request(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: Annotated[str, Field(max_length=128)] | int | None = None


class TranscriptRequest(_Request):
    cmd: Literal["transcript"]
    text: str
    button: bool = False
    """The text is a button's phrase (D-148): never a voice session's turn."""
    listing: int | None = None
    """The id of the listing the button's phrase was built from (D-201), which its
    numbers name."""
    typed: bool = False
    """The text was typed in a UI (D-212): heard as words are, and recorded as typed."""

    @model_validator(mode="after")
    def _typed_or_button(self) -> Self:
        if self.typed and self.button:
            raise ValueError("typed and button: a line is typed or a button's phrase, not both")
        return self


# A held item's id (D-212), as `inbox` gives it; `id` is the request's own (D-046).
type HeldId = Annotated[str, Field(min_length=1, max_length=256)]


class ConfirmRequest(_Request):
    cmd: Literal["confirm"]
    held: HeldId | None = None
    """Confirm only the item `inbox` listed under this id (D-212); else the red match."""
    click: bool = False
    """A click in a UI (D-212): refused within `CLICK_GRACE` of the hold, else recorded
    as «confirmo» is."""
    option: Annotated[int, Field(ge=1, le=20)] | None = None
    """The option clicked, 1-based, of the choice or the agent's question `held` names
    (D-216): answered as its number said is. Only with `held` and `click`."""

    @model_validator(mode="after")
    def _option_clicked(self) -> Self:
        if self.option is not None and (self.held is None or not self.click):
            raise ValueError("option: only a click on an item named by held picks an option")
        return self


class CancelRequest(_Request):
    cmd: Literal["cancel"]
    held: HeldId | None = None
    """Cancel only the item `inbox` listed under this id (D-212); else the open one."""
    click: bool = False
    """A click in a UI (D-216): recorded as how the item was decided; no grace."""


class MatchRequest(_Request):
    """A dry run of the templates alone (D-212): nothing asked, run or recorded."""

    cmd: Literal["match"]
    text: Annotated[str, Field(max_length=4096)]
    lang: Literal["es", "en"] | None = None
    """The language the UI shows: the label is said in it when the intent has one."""


class InboxRequest(_Request):
    """Everything held for the user, each by its id (D-212)."""

    cmd: Literal["inbox"]


class StatusRequest(_Request):
    cmd: Literal["status"]


class HistoryRequest(_Request):
    cmd: Literal["history"]
    limit: Annotated[int, Field(ge=1, le=1000)] = 20


class RepeatRequest(_Request):
    """Repeat the history entry heard at `at` (D-146), as "otra vez" repeats the newest."""

    cmd: Literal["repeat"]
    # Not strict: JSON has no datetime, so the entry's `at` comes back as its ISO text.
    at: Annotated[AwareDatetime, Field(strict=False)]


class ReloadRequest(_Request):
    cmd: Literal["reload"]


class SubscribeRequest(_Request):
    cmd: Literal["subscribe"]
    ui: bool = False
    """A feedback UI: while one is subscribed, the daemon shows no toasts (D-055)."""


class HelpRequest(_Request):
    """The cheat sheet: what can be said, in one language."""

    cmd: Literal["help"]
    lang: Literal["es", "en"] = "es"


class PttDownRequest(_Request):
    """A push-to-talk key went down (D-051): start a clip, pre-roll included."""

    cmd: Literal["ptt_down"]
    mode: Literal["command", "dictation"]


class PttUpRequest(_Request):
    """The key came up: the clip goes to be transcribed; the answer does not wait."""

    cmd: Literal["ptt_up"]


class PttCancelRequest(_Request):
    """Drop the clip being recorded, or the ones not yet acted on."""

    cmd: Literal["ptt_cancel"]


class LatchRequest(_Request):
    """Latch dictation, or end the latch (D-064): what a double-tap of the dictation
    trigger does, for a bind or the CLI."""

    cmd: Literal["latch"]
    mode: Literal["dictation"] = "dictation"


class ProfileRequest(_Request):
    """Switch to the named profile; without a name, say which is active (M6)."""

    cmd: Literal["profile"]
    name: Annotated[str, Field(min_length=1, max_length=64)] | None = None


class Question(BaseModel):
    """A question the agent asks with options (D-168), as the hook read it."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)

    text: Annotated[str, Field(min_length=1, max_length=1024)]
    options: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=256)]],
        Field(min_length=1, max_length=4),
    ]


class ToolRequest(_Request):
    """The coding agent's PermissionRequest hook asks whether a tool call may run (D-137). The
    answer waits for "confirmo", or until the call's time runs out."""

    cmd: Literal["tool"]
    session: Annotated[str, Field(min_length=1, max_length=128)]
    """The agent's session id, which must be the voice session Orfeo is in."""
    call: Annotated[str, Field(min_length=1, max_length=128)]
    """The tool call's id, which names it while it waits."""
    tool: Annotated[str, Field(min_length=1, max_length=256)]
    detail: Annotated[str, Field(max_length=16 * 1024)]
    """The tool's input as the user is shown it: a command, a file path."""
    questions: Annotated[list[Question], Field(max_length=4)] = []
    """The questions the call asks the user to pick from, answered by number (D-168)."""


class TurnAnsweredRequest(_Request):
    """The coding agent's Stop hook: its turn ended with `answer` (D-137)."""

    cmd: Literal["turn_answered"]
    session: Annotated[str, Field(min_length=1, max_length=128)]
    answer: Annotated[str, Field(max_length=48 * 1024)]


class SessionFocusRequest(_Request):
    """Focus the running voice session of that id, as a UI's click (D-171)."""

    cmd: Literal["session_focus"]
    session: Annotated[str, Field(min_length=1, max_length=128)]


class SessionCloseRequest(_Request):
    """Close the running voice session of that id, as a UI's click (D-171): its agent
    stops, and the index keeps it to resume."""

    cmd: Literal["session_close"]
    session: Annotated[str, Field(min_length=1, max_length=128)]


class TodoAddRequest(_Request):
    """A to-do typed in the list panel (D-201): kept undated, its title as typed. It is
    never heard as an utterance, so nothing it says is run."""

    cmd: Literal["todo_add"]
    title: str
    lang: Literal["es", "en"] | None = None
    """The language it rings in; the open listing's when none is given."""
    listing: int | None = None
    """The id of the listing the panel shows (D-201): listed again with the to-do while it
    is the last, its window passed or not."""


class TodoUndoRequest(_Request):
    """Take back the to-do just typed in the list panel (D-201), by the id `todo_add`
    answered with, within the `undo_seconds` it gave."""

    cmd: Literal["todo_undo"]
    todo: int
    listing: int | None = None
    """The id of the listing the panel shows, listed again without the to-do while it is
    the last."""


class TodosRequest(_Request):
    """The open to-dos as a listing, for the app's pages (D-214): nothing said or
    recorded; kept as the last listing unless another is still open to the voice."""

    cmd: Literal["todos"]
    lang: Literal["es", "en"] = "es"


class TimersRequest(_Request):
    """The pending timers and reminders, for the app's page (D-214): read-only."""

    cmd: Literal["timers"]
    lang: Literal["es", "en"] = "es"
    """The language of the phrases that cancel them."""


# --- Orfeo's app: its settings (D-211) ------------------------------------------------


class _Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


type _Path = Annotated[str, Field(min_length=1, max_length=512)]


class SetOperation(_Strict):
    """Give a key of the app's fragment a value: a TOML scalar, an array or a table."""

    op: Literal["set"]
    path: _Path
    value: TomlValue = Field(repr=False)


class ClearOperation(_Strict):
    """Take a key out of the app's fragment, so the one below it is in force again."""

    op: Literal["clear"]
    path: _Path


type EditOperation = Annotated[SetOperation | ClearOperation, Field(discriminator="op")]
type _Edit = Annotated[list[EditOperation], Field(max_length=256)]


class ConfigGetRequest(_Request):
    """The merged settings, each value with the file that set it; secrets only as the
    references the files hold."""

    cmd: Literal["config_get"]


class ConfigCheckRequest(_Request):
    """Every problem the edit would have, nothing written."""

    cmd: Literal["config_check"]
    edit: _Edit = []


class ConfigSetRequest(_Request):
    """The edit checked, written to the app's fragment and reloaded, or nothing done."""

    cmd: Literal["config_set"]
    edit: _Edit


class CandidateProvider(_Strict):
    """A provider described in the app, not yet written."""

    kind: Literal["ollama", "openai", "anthropic"]
    base_url: Annotated[str, Field(min_length=1, max_length=2048)]
    trust: Literal["local", "lan", "cloud"]
    api_key: Annotated[str, Field(max_length=512)] | None = None
    """A reference (`secret:` or `env:`), never the key."""


class ProviderModelsRequest(_Request):
    """The models a provider serves: one in the config by name, or a candidate."""

    cmd: Literal["provider_models"]
    provider: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    candidate: CandidateProvider | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.provider is None) == (self.candidate is None):
            msg = "give exactly one of 'provider' and 'candidate'"
            raise ValueError(msg)
        return self


class SecretStoreRequest(_Request):
    """A provider's key, into the keyring. Never logged, echoed, or kept anywhere else:
    `repr=False` keeps it out of the request's repr too."""

    cmd: Literal["secret_store"]
    name: Annotated[str, Field(min_length=1, max_length=64)]
    value: Annotated[str, Field(min_length=1, max_length=8192, repr=False)]


class PluginsRequest(_Request):
    """The plugin directories the daemon knows, for the app's plugins page (D-213):
    read-only."""

    cmd: Literal["plugins"]


# ----------------------------------------------------------------------------------------


type Request = Annotated[
    TranscriptRequest
    | ConfirmRequest
    | CancelRequest
    | StatusRequest
    | HistoryRequest
    | RepeatRequest
    | ReloadRequest
    | SubscribeRequest
    | HelpRequest
    | PttDownRequest
    | PttUpRequest
    | PttCancelRequest
    | LatchRequest
    | ProfileRequest
    | ToolRequest
    | TurnAnsweredRequest
    | SessionFocusRequest
    | SessionCloseRequest
    | TodoAddRequest
    | TodoUndoRequest
    | TodosRequest
    | TimersRequest
    | ConfigGetRequest
    | ConfigCheckRequest
    | ConfigSetRequest
    | ProviderModelsRequest
    | SecretStoreRequest
    | MatchRequest
    | InboxRequest
    | PluginsRequest,
    Field(discriminator="cmd"),
]

_REQUEST: TypeAdapter[Request] = TypeAdapter(Request)


class RequestError(Exception):
    """A line that is not a valid request; the daemon answers it and carries on."""

    def __init__(self, message: str, request_id: RequestId = None) -> None:
        super().__init__(message)
        self.request_id: RequestId = request_id


def parse_request(line: bytes) -> Request:
    """One request from one line; `RequestError` says why not, with the id if it had one."""
    try:
        raw: object = json.loads(line)  # pyright: ignore[reportAny]
    except (ValueError, RecursionError) as error:
        raise RequestError(f"not JSON: {error}") from error
    if not isinstance(raw, dict):
        raise RequestError("a request must be a JSON object")
    request_id = _request_id(raw.get("id"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    try:
        return _REQUEST.validate_python(raw)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'request'}: {e['msg']}"
            for e in error.errors(include_url=False)
        )
        raise RequestError(problems, request_id) from error


def _request_id(value: object) -> RequestId:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) or (isinstance(value, str) and len(value) <= 128):
        return value
    return None


def encode(message: dict[str, Json]) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
