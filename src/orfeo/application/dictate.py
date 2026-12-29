"""Dictation (D-053): type what was said into the focused window, tidied first by the
text model in the windows the config names (D-090); and type what the text model wrote
for a command, as dictation, so "borra eso" and "deshaz" reach it: a translation
(D-091), or a rewrite of what was just typed or of the selection (D-092); or copy that
rewrite to the clipboard instead (D-125)."""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import (
    Clipboard,
    ClipboardContents,
    ClipboardStore,
    Clock,
    Failure,
    FocusedWindow,
    Notifier,
    Progress,
    Rewriter,
    Rewritten,
    Selection,
    TextTyper,
    Working,
)
from orfeo.domain.apps import Window
from orfeo.domain.dictation import (
    SEND,
    Dictation,
    Key,
    NothingToErase,
    PressKey,
    Typed,
    TypeText,
    dictate,
    edit_target,
    spoken_edit,
    tidies,
    type_text,
    typed_over,
)

NO_TEXT_MODEL = Failure("no text model: [layers.text] is off or has no provider")


@dataclass(frozen=True, slots=True)
class Wrote:
    """The keystrokes reached the focused window."""

    keystrokes: TypeText | PressKey
    tidied: bool = False
    """The text typed is the text model's tidied dictation (D-090)."""
    untidied: Failure | None = None
    """Why a dictation that was to be tidied was typed as said instead."""


@dataclass(frozen=True, slots=True)
class Copied:
    """Typing failed; the text is on the clipboard instead."""

    text: str
    failure: Failure
    toast_failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class Lost:
    """Nothing reached the window or the clipboard."""

    failure: Failure
    toast_failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class Unerased:
    """ "Borra eso" with nothing of this dictation left to erase."""

    toast_failure: Failure | None = None


type Dictated = Wrote | Copied | Lost | Unerased


@dataclass(frozen=True, slots=True)
class _Taken:
    """What "deshaz" takes back (D-091, D-092): the piece the text model's text was typed
    as, and the text it replaced, as it stood, if any. In memory only."""

    piece: Typed
    replaced: str


@dataclass(frozen=True, slots=True)
class _Clipped:
    """What "deshaz" puts back after a rewrite went to the clipboard (D-125): the
    rewrite, to tell that the clipboard still holds it, and the clipboard it replaced,
    None when that was empty. In memory only."""

    rewrite: str
    replaced: ClipboardContents | None


@dataclass(frozen=True, slots=True)
class TextTools:
    """What dictation needs to reach the text model (D-090): the model, the focused
    window, and the window classes whose dictation is tidied in force (none while the
    text layer is off). Without a way to see the focused window nothing is tidied; a
    translation (D-091) needs none. Without `selection`, `dictate_edit` rewrites only
    what was just typed (D-092); with it, the rewrite is typed over the selection it
    reads, the primary selection, refused where typing would not replace it. A rewrite
    copied to the clipboard reads the primary selection from `primary`, in any window,
    and needs `store` to keep the clipboard it replaces (D-125). `progress` hears each
    wait on the model (D-143)."""

    rewriter: Rewriter
    windows: FocusedWindow | None
    tidy_classes: Callable[[], frozenset[str]]
    selection: Selection | None = None
    primary: Selection | None = None
    store: ClipboardStore | None = None
    progress: Progress | None = None

    def thinking(self) -> None:
        if self.progress is not None:
            self.progress.thinking(Working.TEXT)


class Dictator:
    """Types dictated utterances, remembering what it typed for spacing and "borra eso".

    Thread-safe: the daemon hands it dictations one at a time from one worker thread,
    and commands may reach it from another.
    """

    def __init__(
        self,
        typer: TextTyper,
        clipboard: Clipboard,
        notifier: Notifier,
        clock: Clock,
        *,
        text: TextTools | None = None,
    ) -> None:
        self._typer: TextTyper = typer
        self._clipboard: Clipboard = clipboard
        self._notifier: Notifier = notifier
        self._clock: Clock = clock
        self._text: TextTools | None = text
        self._dictation: Dictation = Dictation()
        self._taken: _Taken | _Clipped | None = None
        self._lock: threading.Lock = threading.Lock()

    def dictate(self, text: str) -> Dictated:
        with self._lock:
            tidy = None if spoken_edit(text) is not None else self._tidy(text)
            now = self._clock.now()
            if isinstance(tidy, str):
                keystrokes, after = type_text(tidy, self._dictation, now)
            else:
                keystrokes, after = dictate(text, self._dictation, now)
            if isinstance(keystrokes, NothingToErase):
                return Unerased(self._toast("Nada que borrar", "Este dictado no ha escrito nada."))
            match self._write(keystrokes, after), tidy:
                case Wrote(), str():
                    return Wrote(keystrokes, tidied=True)
                case Wrote(), Failure():
                    return Wrote(keystrokes, untidied=tidy)
                case done, _:
                    return done

    def translate(self, text: str, target: str) -> Rewritten | Failure:
        """Type `text` translated, as a dictation would be typed (D-091)."""
        with self._lock:
            translation = self._rewrite(lambda r: r.translate(text, target), "translation")
            if isinstance(translation, Failure):
                return translation
            keystrokes, after = type_text(translation, self._dictation, self._clock.now())
            if (failure := self._type_out(keystrokes.text, "translation")) is not None:
                return failure
            self._dictation = after
            self._taken = _Taken(after.pieces[-1], "")
            return Rewritten("translation", len(translation))

    def edit(self, instruction: str, *, to_clipboard: bool = False) -> Rewritten | Failure:
        """Rewrite as `instruction` asks the text this dictation typed last, while "borra
        eso" would still erase it; else the selection (D-092). `to_clipboard` copies the
        rewrite and types nothing (D-125)."""
        with self._lock:
            now = self._clock.now()
            dictation = self._dictation.current(now)
            piece = edit_target(dictation, now)
            if to_clipboard:
                return self._edit_to_clipboard(piece, instruction)
            if piece is not None:
                return self._edit_typed(piece, dictation, instruction)
            return self._edit_selection(instruction)

    def _edit_to_clipboard(self, piece: Typed | None, instruction: str) -> Rewritten | Failure:
        """The rewrite on the clipboard; the window, its selection and what this
        dictation typed are left as they were. The clipboard it replaces is kept, in
        memory, for "deshaz"."""
        tools = self._text
        if tools is None:
            return NO_TEXT_MODEL
        if tools.store is None:
            return Failure("the clipboard cannot be kept for an undo, so nothing is copied")
        source = _clip_source(piece, tools.primary)
        if isinstance(source, Failure):
            return source
        text, what = source
        rewrite = self._rewrite(lambda r: r.edit(text, instruction), "rewrite")
        if isinstance(rewrite, Failure):
            return rewrite
        taken = self._copy_kept(tools.store, rewrite)
        if isinstance(taken, Failure):
            return taken
        self._taken = taken
        return Rewritten(what, len(rewrite), copied=True)

    def _copy_kept(self, store: ClipboardStore, rewrite: str) -> _Clipped | Failure:
        saved = store.save()
        if isinstance(saved, Failure):
            # Copying would lose what the user has copied: not without keeping it.
            return Failure(f"the clipboard could not be kept: {saved}")
        if (failure := self._clipboard.copy(rewrite)) is not None:
            return Failure(f"the rewrite could not be copied: {failure}")
        return _Clipped(rewrite, saved)

    def _edit_typed(
        self, piece: Typed, dictation: Dictation, instruction: str
    ) -> Rewritten | Failure:
        said = piece.text.lstrip()
        rewrite = self._rewrite(lambda r: r.edit(said, instruction), "rewrite")
        if isinstance(rewrite, Failure):
            return rewrite
        if (failure := self._typer.press(Key.BACKSPACE, piece.chars)) is not None:
            self._dictation = Dictation()
            return failure
        # Retyped with the space that led it, so it sits where it did.
        typed = piece.text[: len(piece.text) - len(said)] + rewrite
        if (failure := self._type_out(typed, "rewrite")) is not None:
            return failure
        new = Typed(len(typed), spaced=True, text=typed)
        self._dictation = Dictation((*dictation.pieces[:-1], new), self._clock.now())
        self._taken = _Taken(new, piece.text)
        return Rewritten("rewrite of the last dictation", len(rewrite))

    def _edit_selection(self, instruction: str) -> Rewritten | Failure:
        if self._text is None:
            return NO_TEXT_MODEL
        if self._text.selection is None:
            return Failure("nothing to rewrite: Orfeo typed nothing here just now")
        selected = self._text.selection.grab()
        if isinstance(selected, Failure):
            return selected
        rewrite = self._rewrite(lambda r: r.edit(selected, instruction), "rewrite")
        if isinstance(rewrite, Failure):
            return rewrite
        # Typing over the selection replaces it; one no longer highlighted is left, and
        # the rewrite lands at the cursor (D-125).
        if (failure := self._type_out(rewrite, "rewrite")) is not None:
            return failure
        new, self._dictation = typed_over(rewrite, self._clock.now())
        self._taken = _Taken(new, selected)
        return Rewritten("rewrite of the selection", len(rewrite))

    def send(self) -> Failure | None:
        """Press the Return that sends (D-104). What this dictation typed went with the
        message, so nothing before it is left to erase or take back."""
        with self._lock:
            failure = self._typer.press(SEND.key, SEND.times, exact=SEND.exact)
            self._dictation = Dictation()
            if not isinstance(self._taken, _Clipped):
                # Return leaves the clipboard as it was.
                self._taken = None
            return failure

    def revert(self) -> Failure | None:
        """Erase the text model's text typed last, if it is still the newest piece of
        this dictation, and type back what it replaced, as it stood; only once. After a
        rewrite copied to the clipboard, put back the clipboard it replaced, if the
        clipboard still holds that rewrite; only once (D-125)."""
        with self._lock:
            taken, self._taken = self._taken, None
            if isinstance(taken, _Clipped):
                return self._unclip(taken)
            dictation = self._dictation.current(self._clock.now())
            if taken is None or not dictation.pieces or dictation.pieces[-1] is not taken.piece:
                return Failure("the text is no longer the newest Orfeo typed")
            if (failure := self._typer.press(Key.BACKSPACE, taken.piece.chars)) is not None:
                self._dictation = Dictation()
                return failure
            pieces = dictation.pieces[:-1]
            if taken.replaced:
                if (failure := self._type_out(taken.replaced, "original text")) is not None:
                    return failure
                pieces = (*pieces, Typed(len(taken.replaced), spaced=True, text=taken.replaced))
            self._dictation = Dictation(pieces, self._clock.now()) if pieces else Dictation()
            return None

    def _unclip(self, taken: _Clipped) -> Failure | None:
        store = None if self._text is None else self._text.store
        if store is None:
            return Failure("the clipboard cannot be put back")
        now = store.save()
        if isinstance(now, Failure):
            return Failure(f"the clipboard could not be read: {now}")
        if now is None or not _holds(now, taken.rewrite):
            return Failure("the clipboard no longer holds the rewrite")
        if taken.replaced is None:
            return store.clear()
        return store.restore(taken.replaced)

    def _rewrite(self, ask: Callable[[Rewriter], str | Failure], what: str) -> str | Failure:
        if self._text is None:
            return NO_TEXT_MODEL
        self._text.thinking()
        try:
            return ask(self._text.rewriter)
        except Exception as error:  # noqa: BLE001 - a broken model must not break the daemon
            return Failure(f"the {what} broke: {type(error).__name__}")

    def _type_out(self, text: str, what: str) -> Failure | None:
        """Type the text model's text; when that fails, copy it, so it is not lost. The
        failure names what it was, never the text."""
        if (failure := self._typer.type(text)) is None:
            return None
        # What the window holds is no longer known: the next dictation starts afresh.
        self._dictation = Dictation()
        if (unclipped := self._clipboard.copy(text.lstrip())) is not None:
            return Failure(f"{failure}; the {what} could not be copied either: {unclipped}")
        return Failure(f"{failure}; the {what} is on the clipboard")

    def _tidy(self, text: str) -> str | Failure | None:
        """The tidied dictation, why it could not be tidied, or None when this window's
        dictation is typed as said."""
        tools = self._text
        if tools is None or tools.windows is None or not (classes := tools.tidy_classes()):
            return None
        window = tools.windows.focused()
        if not isinstance(window, Window) or not tidies(window.window_class, classes):
            return None
        tools.thinking()
        try:
            return tools.rewriter.tidy(text)
        except Exception as error:  # noqa: BLE001 - a dictation is never lost to its tidying
            return Failure(f"tidying broke: {type(error).__name__}")

    def _write(self, keystrokes: TypeText | PressKey, after: Dictation) -> Dictated:
        match keystrokes:
            case TypeText(text=typed):
                failure = self._typer.type(typed)
            case PressKey(key=key, times=times, shift=shift, exact=exact):
                failure = self._typer.press(key, times, shift=shift, exact=exact)
        if failure is None:
            self._dictation = after
            return Wrote(keystrokes)
        # What the window holds is no longer known: the next dictation starts afresh.
        self._dictation = Dictation()
        if isinstance(keystrokes, PressKey):
            return Lost(failure, self._toast("No se pudo escribir", str(failure)))
        copied = keystrokes.text.lstrip()
        if (unclipped := self._clipboard.copy(copied)) is not None:
            body = f"{failure}; tampoco se pudo copiar: {unclipped}"
            return Lost(failure, self._toast("No se pudo escribir", body))
        toast = self._toast("Copiado al portapapeles", f"No se pudo escribir: {failure}")
        return Copied(copied, failure, toast)

    def _toast(self, summary: str, body: str) -> Failure | None:
        return self._notifier.notify(summary, body)


def _holds(contents: ClipboardContents, text: str) -> bool:
    """Whether the clipboard holds `text`, as Orfeo copied it."""
    return contents.data == text.encode()


def _clip_source(piece: Typed | None, primary: Selection | None) -> tuple[str, str] | Failure:
    """What a rewrite to the clipboard rewrites, and what it is: the piece just typed,
    else the primary selection (D-125), which needs no key and no window to hold it."""
    if piece is not None:
        return piece.text.lstrip(), "rewrite of the last dictation"
    if primary is None:
        return Failure("nothing to rewrite: Orfeo typed nothing here just now")
    selected = primary.grab()
    if isinstance(selected, Failure):
        return selected
    return selected, "rewrite of the selection"
