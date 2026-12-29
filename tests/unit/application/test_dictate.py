import pytest

from orfeo.application.dictate import Copied, Dictator, Lost, TextTools, Unerased, Wrote
from orfeo.application.ports import ClipboardContents, Failure, FocusedWindow, Rewritten
from orfeo.domain.apps import Window
from orfeo.domain.dictation import Key, PressKey, TypeText
from tests.fakes import (
    FixedFocus,
    ManualClock,
    NoFocus,
    ScriptedClipboard,
    ScriptedClipboardStore,
    ScriptedNotifier,
    ScriptedRewriter,
    ScriptedSelection,
    ScriptedTyper,
)

NO_WTYPE = Failure("wtype: program not found")


def dictator(
    typer: ScriptedTyper,
    clipboard: ScriptedClipboard | None = None,
    notifier: ScriptedNotifier | None = None,
) -> Dictator:
    return Dictator(
        typer, clipboard or ScriptedClipboard(), notifier or ScriptedNotifier(), ManualClock()
    )


def test_dictations_are_typed_with_a_space_between_them() -> None:
    typer = ScriptedTyper(None, None)
    dictating = dictator(typer)
    assert dictating.dictate("Hola.") == Wrote(TypeText("Hola."))
    assert dictating.dictate("Adiós.") == Wrote(TypeText(" Adiós."))
    assert typer.calls == ["Hola.", " Adiós."]


def test_spoken_edits_press_keys() -> None:
    typer = ScriptedTyper(None, None, None)
    dictating = dictator(typer)
    _ = dictating.dictate("Hola.")
    assert dictating.dictate("Nueva línea.") == Wrote(PressKey(Key.RETURN))
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, 1))
    assert typer.calls == ["Hola.", (Key.RETURN, 1), (Key.BACKSPACE, 1)]


def test_text_that_cannot_be_typed_goes_to_the_clipboard_and_says_so() -> None:
    clipboard, notifier = ScriptedClipboard(None), ScriptedNotifier(None)
    typer = ScriptedTyper(None, NO_WTYPE, None)
    dictating = dictator(typer, clipboard, notifier)
    _ = dictating.dictate("Hola.")
    assert dictating.dictate("Adiós.") == Copied("Adiós.", NO_WTYPE)
    assert clipboard.calls == ["Adiós."]
    assert notifier.calls == [
        ("Copiado al portapapeles", "No se pudo escribir: wtype: program not found")
    ]
    # Where the window stands is unknown now: no leading space, nothing to erase.
    assert dictating.dictate("Otra.") == Wrote(TypeText("Otra."))


def test_when_the_clipboard_fails_too_the_text_is_lost_and_the_toast_says_why() -> None:
    notifier = ScriptedNotifier(Failure("no notification daemon"))
    dictating = dictator(ScriptedTyper(NO_WTYPE), ScriptedClipboard(Failure("no")), notifier)
    assert dictating.dictate("Hola.") == Lost(NO_WTYPE, Failure("no notification daemon"))
    assert notifier.calls == [
        ("No se pudo escribir", "wtype: program not found; tampoco se pudo copiar: no")
    ]


def test_a_key_that_cannot_be_pressed_is_lost_not_copied() -> None:
    notifier = ScriptedNotifier(None)
    dictating = dictator(ScriptedTyper(NO_WTYPE), notifier=notifier)
    assert dictating.dictate("Nueva línea") == Lost(NO_WTYPE)
    assert notifier.calls == [("No se pudo escribir", "wtype: program not found")]


def test_nothing_to_erase_types_nothing_and_says_so() -> None:
    notifier = ScriptedNotifier(None)
    assert dictator(ScriptedTyper(), notifier=notifier).dictate("Borra eso") == Unerased()
    assert notifier.calls == [("Nada que borrar", "Este dictado no ha escrito nada.")]


# --- tidied by the text model (D-090) -------------------------------------------------

MAIL = Window(window_class="Thunderbird", address="0x1")
TERMINAL = Window(window_class="kitty", address="0x2")
TIDIED = frozenset({"thunderbird"})


def tidying(
    typer: ScriptedTyper,
    rewriter: ScriptedRewriter,
    windows: FocusedWindow,
    *,
    classes: frozenset[str] = TIDIED,
    clipboard: ScriptedClipboard | None = None,
    notifier: ScriptedNotifier | None = None,
    clock: ManualClock | None = None,
    selection: ScriptedSelection | None = None,
) -> Dictator:
    tools = TextTools(rewriter, windows, lambda: classes, selection)
    clipboard, notifier = clipboard or ScriptedClipboard(), notifier or ScriptedNotifier()
    return Dictator(typer, clipboard, notifier, clock or ManualClock(), text=tools)


def test_a_dictation_into_a_listed_window_is_typed_tidied() -> None:
    typer, rewriter = ScriptedTyper(None, None), ScriptedRewriter("Hola Marta.", "Nos vemos.")
    dictating = tidying(typer, rewriter, FixedFocus(MAIL))
    assert dictating.dictate("Eh, hola, Marta.") == Wrote(TypeText("Hola Marta."), tidied=True)
    assert dictating.dictate("Pues nos vemos.") == Wrote(TypeText(" Nos vemos."), tidied=True)
    assert rewriter.calls == [("tidy", "Eh, hola, Marta."), ("tidy", "Pues nos vemos.")]
    assert typer.calls == ["Hola Marta.", " Nos vemos."]


def test_borra_eso_erases_the_tidied_text_as_typed() -> None:
    typer = ScriptedTyper(None, None)
    dictating = tidying(typer, ScriptedRewriter("Hola."), FixedFocus(MAIL))
    _ = dictating.dictate("Eh, hola, eh.")
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, len("Hola.")))


def test_a_spoken_edit_is_never_sent_to_the_model() -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(), NoFocus())
    assert dictating.dictate("Nueva línea.") == Wrote(PressKey(Key.RETURN))


def test_a_tidied_dictation_is_typed_even_when_it_reads_like_an_edit() -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter("Borra eso."), FixedFocus(MAIL))
    assert dictating.dictate("Eh, borra eso.") == Wrote(TypeText("Borra eso."), tidied=True)


def test_a_window_that_is_not_listed_is_typed_as_said() -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(), FixedFocus(TERMINAL))
    assert dictating.dictate("eh ls menos la") == Wrote(TypeText("eh ls menos la"))


def test_no_classes_in_force_never_look_at_the_window() -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(), NoFocus(), classes=frozenset())
    assert dictating.dictate("Hola.") == Wrote(TypeText("Hola."))


@pytest.mark.parametrize("focus", [None, Failure("hyprctl: not running")])
def test_an_unknown_window_is_typed_as_said(focus: Failure | None) -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(), FixedFocus(focus))
    assert dictating.dictate("Hola.") == Wrote(TypeText("Hola."))


def test_a_model_that_fails_leaves_the_dictation_as_said_and_says_why() -> None:
    timeout = Failure("ollama: no answer from gemma4 within 6s")
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(timeout), FixedFocus(MAIL))
    assert dictating.dictate("Eh, hola.") == Wrote(TypeText("Eh, hola."), untidied=timeout)
    assert typer.calls == ["Eh, hola."]


def test_a_model_that_breaks_never_loses_the_dictation() -> None:
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter(RuntimeError("boom")), FixedFocus(MAIL))
    assert dictating.dictate("Eh, hola.") == Wrote(
        TypeText("Eh, hola."), untidied=Failure("tidying broke: RuntimeError")
    )


def test_a_tidied_dictation_that_cannot_be_typed_is_copied_tidied() -> None:
    clipboard, notifier = ScriptedClipboard(None), ScriptedNotifier(None)
    typer, rewriter = ScriptedTyper(NO_WTYPE), ScriptedRewriter("Hola.")
    dictating = tidying(typer, rewriter, FixedFocus(MAIL), clipboard=clipboard, notifier=notifier)
    assert dictating.dictate("Eh, hola.") == Copied("Hola.", NO_WTYPE)
    assert clipboard.calls == ["Hola."]


# --- translate_type (D-091) -------------------------------------------------------------


def test_a_translation_is_typed_as_dictation_and_says_only_its_length() -> None:
    typer, rewriter = ScriptedTyper(None, None), ScriptedRewriter("Hi, how are you?")
    dictating = tidying(typer, rewriter, NoFocus(), classes=frozenset())
    _ = dictating.dictate("Hola.")
    assert dictating.translate("hola qué tal", "en") == Rewritten("translation", 16)
    assert rewriter.calls == [("translate", "hola qué tal", "en")]
    assert typer.calls == ["Hola.", " Hi, how are you?"]


def test_borra_eso_erases_a_translation() -> None:
    typer = ScriptedTyper(None, None)
    dictating = tidying(typer, ScriptedRewriter("See you."), NoFocus(), classes=frozenset())
    _ = dictating.translate("hasta luego", "en")
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, len("See you.")))


def test_without_a_text_model_nothing_is_translated() -> None:
    dictating = dictator(ScriptedTyper())
    assert dictating.translate("hola", "en") == Failure(
        "no text model: [layers.text] is off or has no provider"
    )


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (Failure("ollama: no answer"), Failure("ollama: no answer")),
        (RuntimeError("boom"), Failure("the translation broke: RuntimeError")),
    ],
)
def test_a_model_that_fails_types_nothing(answer: Failure | Exception, failure: Failure) -> None:
    dictating = tidying(ScriptedTyper(), ScriptedRewriter(answer), NoFocus(), classes=frozenset())
    assert dictating.translate("hola", "en") == failure


def test_a_translation_that_cannot_be_typed_is_copied_and_the_failure_holds_no_text() -> None:
    clipboard = ScriptedClipboard(None)
    rewriter = ScriptedRewriter("Hi there.")
    dictating = tidying(
        ScriptedTyper(NO_WTYPE), rewriter, NoFocus(), classes=frozenset(), clipboard=clipboard
    )
    failure = dictating.translate("hola", "en")
    assert failure == Failure("wtype: program not found; the translation is on the clipboard")
    assert clipboard.calls == ["Hi there."]


def test_revert_erases_the_translation_once() -> None:
    typer = ScriptedTyper(None, None, None, None)
    dictating = tidying(typer, ScriptedRewriter("Hi."), NoFocus(), classes=frozenset())
    _ = dictating.dictate("Hola.")
    _ = dictating.translate("hola", "en")
    assert dictating.revert() is None
    assert typer.calls == ["Hola.", " Hi.", (Key.BACKSPACE, len(" Hi."))]
    assert dictating.revert() == Failure("the text is no longer the newest Orfeo typed")
    # What was dictated before it is still there to erase.
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, len("Hola.")))


def test_revert_refuses_once_something_was_typed_after() -> None:
    typer = ScriptedTyper(None, None)
    dictating = tidying(typer, ScriptedRewriter("Hi."), NoFocus(), classes=frozenset())
    _ = dictating.translate("hola", "en")
    _ = dictating.dictate("Adiós.")
    assert dictating.revert() == Failure("the text is no longer the newest Orfeo typed")


def test_revert_refuses_once_the_dictation_is_old() -> None:
    clock = ManualClock()
    typer = ScriptedTyper(None)
    dictating = tidying(typer, ScriptedRewriter("Hi."), NoFocus(), classes=frozenset(), clock=clock)
    _ = dictating.translate("hola", "en")
    clock.advance(31)
    assert dictating.revert() == Failure("the text is no longer the newest Orfeo typed")


# --- dictate_edit (D-092) ---------------------------------------------------------------

NOT_TIDIED = frozenset[str]()


def editing(
    typer: ScriptedTyper,
    rewriter: ScriptedRewriter,
    *,
    selection: ScriptedSelection | None = None,
    clipboard: ScriptedClipboard | None = None,
    clock: ManualClock | None = None,
) -> Dictator:
    return tidying(
        typer,
        rewriter,
        NoFocus(),
        classes=NOT_TIDIED,
        clipboard=clipboard,
        clock=clock,
        selection=selection or ScriptedSelection(),
    )


def test_the_last_dictation_is_rewritten_in_place_and_undo_puts_it_back() -> None:
    said, formal = " oye mañana no puedo.", "Mañana no podré asistir."
    typer = ScriptedTyper(None, None, None, None, None, None, None)
    rewriter = ScriptedRewriter(formal)
    dictating = editing(typer, rewriter)
    _ = dictating.dictate("Hola.")
    _ = dictating.dictate(said.strip())
    assert dictating.edit("hazlo más formal") == Rewritten(
        "rewrite of the last dictation", len(formal)
    )
    assert rewriter.calls == [("edit", said.strip(), "hazlo más formal")]
    assert typer.calls[2:] == [(Key.BACKSPACE, len(said)), f" {formal}"]
    assert dictating.revert() is None
    assert typer.calls[4:] == [(Key.BACKSPACE, len(f" {formal}")), said]
    # What was put back is the dictation's newest piece again.
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, len(said)))


def test_a_rewrite_that_fails_leaves_the_dictation_untouched() -> None:
    timeout = Failure("ollama: no answer from gemma4 within 6s")
    typer = ScriptedTyper(None)
    dictating = editing(typer, ScriptedRewriter(timeout))
    _ = dictating.dictate("Hola.")
    assert dictating.edit("hazlo más formal") == timeout
    assert typer.calls == ["Hola."]


def test_without_a_text_model_nothing_is_erased() -> None:
    typer = ScriptedTyper(None)
    dictating = dictator(typer)
    _ = dictating.dictate("Hola.")
    assert dictating.edit("hazlo más formal") == Failure(
        "no text model: [layers.text] is off or has no provider"
    )
    assert typer.calls == ["Hola."]


def test_a_dictation_that_cannot_be_erased_is_not_retyped() -> None:
    typer = ScriptedTyper(None, NO_WTYPE)
    selection = ScriptedSelection(Failure("nothing is selected"))
    dictating = editing(typer, ScriptedRewriter("Hola, Marta."), selection=selection)
    _ = dictating.dictate("hola marta")
    assert dictating.edit("corrige la ortografía") == NO_WTYPE
    # What the window holds is unknown now: the next edit goes to the selection.
    assert dictating.edit("corrige la ortografía") == Failure("nothing is selected")
    assert selection.grabs == 1


def test_a_rewrite_that_cannot_be_typed_is_copied_and_says_so_without_it() -> None:
    clipboard = ScriptedClipboard(None)
    typer = ScriptedTyper(None, None, NO_WTYPE)
    dictating = editing(typer, ScriptedRewriter("Hola, Marta."), clipboard=clipboard)
    _ = dictating.dictate("hola marta")
    failure = dictating.edit("corrige la ortografía")
    assert failure == Failure("wtype: program not found; the rewrite is on the clipboard")
    assert clipboard.calls == ["Hola, Marta."]


def test_after_the_borra_eso_window_the_selection_is_rewritten() -> None:
    clock = ManualClock()
    typer = ScriptedTyper(None, None, None, None)
    selection = ScriptedSelection("hey can u send it")
    rewriter = ScriptedRewriter("Could you send it, please?")
    dictating = editing(typer, rewriter, selection=selection, clock=clock)
    _ = dictating.dictate("Hola.")
    clock.advance(31)
    assert dictating.edit("make it more formal") == Rewritten("rewrite of the selection", 26)
    assert rewriter.calls == [("edit", "hey can u send it", "make it more formal")]
    assert typer.calls[1:] == ["Could you send it, please?"]
    # Undo erases the rewrite and types the selection back as it was.
    assert dictating.revert() is None
    assert typer.calls[2:] == [(Key.BACKSPACE, 26), "hey can u send it"]


def test_a_newest_piece_without_words_sends_the_edit_to_the_selection() -> None:
    typer = ScriptedTyper(None, None)
    selection = ScriptedSelection(Failure("nothing is selected"))
    dictating = editing(typer, ScriptedRewriter(), selection=selection)
    _ = dictating.dictate("Hola")
    _ = dictating.dictate("Nueva línea.")
    assert dictating.edit("hazlo más formal") == Failure("nothing is selected")
    assert selection.grabs == 1


def test_with_nothing_typed_and_no_way_to_read_a_selection_nothing_is_rewritten() -> None:
    dictating = tidying(ScriptedTyper(), ScriptedRewriter(), NoFocus(), classes=NOT_TIDIED)
    assert dictating.edit("hazlo más formal") == Failure(
        "nothing to rewrite: Orfeo typed nothing here just now"
    )


def test_a_rewritten_selection_that_cannot_be_typed_is_copied() -> None:
    clipboard = ScriptedClipboard(None)
    dictating = editing(
        ScriptedTyper(NO_WTYPE),
        ScriptedRewriter("Hola, Marta."),
        selection=ScriptedSelection("hola marta"),
        clipboard=clipboard,
    )
    assert dictating.edit("corrige la ortografía") == Failure(
        "wtype: program not found; the rewrite is on the clipboard"
    )
    assert clipboard.calls == ["Hola, Marta."]
    assert dictating.revert() == Failure("the text is no longer the newest Orfeo typed")


# --- a rewrite to the clipboard (D-125) -------------------------------------------------

THEIRS = ClipboardContents("image/png", b"\x89PNG")
GONE = Failure("the text is no longer the newest Orfeo typed")


def copying(
    rewriter: ScriptedRewriter,
    store: ScriptedClipboardStore,
    clipboard: ScriptedClipboard,
    *,
    typer: ScriptedTyper | None = None,
    primary: ScriptedSelection | None = None,
) -> Dictator:
    # The selection typed over has nothing scripted: a grab of it fails the test.
    tools = TextTools(rewriter, NoFocus(), lambda: NOT_TIDIED, ScriptedSelection(), primary, store)
    typer = typer or ScriptedTyper()
    return Dictator(typer, clipboard, ScriptedNotifier(), ManualClock(), text=tools)


def ours(text: str) -> ClipboardContents:
    return ClipboardContents("text/plain;charset=utf-8", text.encode())


def test_a_rewrite_of_the_selection_goes_to_the_clipboard_and_nothing_is_typed() -> None:
    formal = "Could you send it, please?"
    rewriter, clipboard = ScriptedRewriter(formal), ScriptedClipboard(None)
    store, primary = ScriptedClipboardStore(THEIRS), ScriptedSelection("hey can u send it")
    dictating = copying(rewriter, store, clipboard, primary=primary)
    done = dictating.edit("make it more formal", to_clipboard=True)
    assert done == Rewritten("rewrite of the selection", len(formal), copied=True)
    assert rewriter.calls == [("edit", "hey can u send it", "make it more formal")]
    assert clipboard.calls == [formal]
    assert (primary.grabs, store.calls) == (1, [("save",)])


def test_the_last_dictation_rewritten_to_the_clipboard_stays_as_typed() -> None:
    typer = ScriptedTyper(None, None)
    formal = "Mañana no podré asistir."
    rewriter, clipboard = ScriptedRewriter(formal), ScriptedClipboard(None)
    dictating = copying(rewriter, ScriptedClipboardStore(None), clipboard, typer=typer)
    _ = dictating.dictate("oye mañana no puedo")
    done = dictating.edit("hazlo más formal", to_clipboard=True)
    assert done == Rewritten("rewrite of the last dictation", len(formal), copied=True)
    assert rewriter.calls == [("edit", "oye mañana no puedo", "hazlo más formal")]
    assert clipboard.calls == [formal]
    # Nothing was erased or typed: "borra eso" still erases the dictation as typed.
    assert dictating.dictate("Borra eso.") == Wrote(PressKey(Key.BACKSPACE, 19))
    assert typer.calls == ["oye mañana no puedo", (Key.BACKSPACE, 19)]


def test_undo_puts_back_the_clipboard_the_rewrite_replaced_once() -> None:
    store = ScriptedClipboardStore(THEIRS, ours("Hola, Marta."), puts=(None,))
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        store,
        ScriptedClipboard(None),
        primary=ScriptedSelection("hola marta"),
    )
    _ = dictating.edit("corrige la ortografía", to_clipboard=True)
    assert dictating.revert() is None
    assert store.calls[1:] == [("save",), ("restore", THEIRS)]
    assert dictating.revert() == GONE


def test_undo_empties_a_clipboard_that_was_empty() -> None:
    store = ScriptedClipboardStore(None, ours("Hola, Marta."), puts=(None,))
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        store,
        ScriptedClipboard(None),
        primary=ScriptedSelection("hola marta"),
    )
    _ = dictating.edit("corrige la ortografía", to_clipboard=True)
    assert dictating.revert() is None
    assert store.calls[1:] == [("save",), ("clear",)]


@pytest.mark.parametrize("now", [ours("otra cosa"), None, THEIRS])
def test_undo_leaves_a_clipboard_that_no_longer_holds_the_rewrite(
    now: ClipboardContents | None,
) -> None:
    store = ScriptedClipboardStore(THEIRS, now)
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        store,
        ScriptedClipboard(None),
        primary=ScriptedSelection("hola marta"),
    )
    _ = dictating.edit("corrige la ortografía", to_clipboard=True)
    assert dictating.revert() == Failure("the clipboard no longer holds the rewrite")
    assert store.calls == [("save",), ("save",)]


def test_a_clipboard_that_cannot_be_kept_is_not_replaced() -> None:
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        ScriptedClipboardStore(Failure("wl-paste: timed out")),
        ScriptedClipboard(),
        primary=ScriptedSelection("hola marta"),
    )
    assert dictating.edit("corrige la ortografía", to_clipboard=True) == Failure(
        "the clipboard could not be kept: wl-paste: timed out"
    )
    assert dictating.revert() == GONE


def test_a_rewrite_that_cannot_be_copied_says_so_without_it() -> None:
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        ScriptedClipboardStore(THEIRS),
        ScriptedClipboard(Failure("wl-copy: program not found")),
        primary=ScriptedSelection("hola marta"),
    )
    failure = dictating.edit("corrige la ortografía", to_clipboard=True)
    assert failure == Failure("the rewrite could not be copied: wl-copy: program not found")
    assert dictating.revert() == GONE


def test_nothing_selected_copies_nothing_and_asks_no_model() -> None:
    nothing = Failure("nothing is selected, and Orfeo typed nothing here just now")
    dictating = copying(
        ScriptedRewriter(),
        ScriptedClipboardStore(),
        ScriptedClipboard(),
        primary=ScriptedSelection(nothing),
    )
    assert dictating.edit("hazlo más formal", to_clipboard=True) == nothing


@pytest.mark.parametrize(
    ("store", "failure"),
    [
        (None, "the clipboard cannot be kept for an undo, so nothing is copied"),
        (ScriptedClipboardStore(), "nothing to rewrite: Orfeo typed nothing here just now"),
    ],
)
def test_without_a_store_or_the_primary_selection_nothing_is_copied(
    store: ScriptedClipboardStore | None, failure: str
) -> None:
    tools = TextTools(ScriptedRewriter(), NoFocus(), lambda: NOT_TIDIED, None, None, store)
    dictating = Dictator(
        ScriptedTyper(), ScriptedClipboard(), ScriptedNotifier(), ManualClock(), text=tools
    )
    assert dictating.edit("hazlo más formal", to_clipboard=True) == Failure(failure)


def test_return_after_a_copied_rewrite_still_lets_undo_put_the_clipboard_back() -> None:
    store = ScriptedClipboardStore(THEIRS, ours("Hola, Marta."), puts=(None,))
    dictating = copying(
        ScriptedRewriter("Hola, Marta."),
        store,
        ScriptedClipboard(None),
        typer=ScriptedTyper(None),
        primary=ScriptedSelection("hola marta"),
    )
    _ = dictating.edit("corrige la ortografía", to_clipboard=True)
    assert dictating.send() is None
    assert dictating.revert() is None
