import QtQuick
import QtTest

Item {
    OrfeoDaemon {
        id: d
    }

    QtObject {
        id: plugins
        property var settings: ({})
        function loadPluginData(pluginId, key, fallback) {
            const mine = settings[pluginId] || {};
            return mine[key] !== undefined ? mine[key] : fallback;
        }
    }

    SignalSpy {
        id: hideSpy
        target: d
        signalName: "osdHide"
    }

    SignalSpy {
        id: panelSpy
        target: d
        signalName: "listPanel"
    }

    function body(id) {
        return { id: id, intent: "todo_list", count: 7, seconds: 300, panel: "muéstralos todos",
                 sections: [{ key: "today", label: "Hoy" }],
                 items: [{ n: 1, label: "Uno", kind: "todo.item@orfeo", section: "today", pick: "la uno",
                           actions: [{ role: "done", label: "Hecho", say: "hecho", take: "la uno hecha", risk: "green", suggested: true }] },
                         { n: 2, label: "Dos", kind: "todo.item@orfeo", section: "today", pick: "la dos", actions: [] }] };
    }

    function client() {
        for (let i = 0; i < d.children.length; i++)
            if (d.children[i].sent !== undefined)
                return d.children[i];
        return null;
    }

    TestCase {
        name: "DaemonListing"

        function init() {
            d._hide();
            d._setListing(null);
            d.osd = ({});
            d.closeListPanel();
            d.closePanel();
            panelSpy.clear();
        }

        function listed() {
            d._onEvent({ event: "answered", intent: "todo_list", question: "pendientes", answer: "Tienes 7.", lang: "es", listing: body(1) });
        }

        function test_a_listing_shows_the_list_card() {
            listed();
            compare(d.osd.kind, "list");
            compare(d.listing.id, 1);
            verify(Array.isArray(d.listing.items));
            verify(Array.isArray(d.listing.items[0].actions));
            compare(d.listing.panel, "muéstralos todos");
            verify(d.osd.offers === undefined);
        }

        function test_a_long_listing_answer_hands_the_panel_its_listing_not_offers() {
            const offers = [{ n: 1, role: "done", text: "Hecho «Uno»", take: "la uno hecha", risk: "green" }];
            d._onEvent({ event: "answered", intent: "todo_list", question: "pendientes", answer: "Tienes 7.", lang: "es", long: true, listing: body(1), offers: offers, offers_seconds: 60 });
            verify(d.panelOpen);
            compare(d.panel.listing, 1);
            verify(d.panel.offers === undefined);
            verify(d.offers === undefined);
            d._onEvent({ event: "answered", intent: "ask_general", question: "q", answer: "a", lang: "es", long: true });
            compare(d.panel.listing, 0);
        }

        function test_focused_highlights_and_keeps_the_card() {
            listed();
            d._onEvent({ event: "handled", intent: "choose_option", item: "Dos", label: "" });
            compare(d.osd.kind, "list");
            d._onEvent({ event: "focused", listing: 1, n: 2 });
            compare(d.listingFocus, 2);
            d._onEvent({ event: "focused", listing: 5, n: 1 });
            compare(d.listingFocus, 2);
        }

        function test_an_action_keeps_the_card_with_a_done_line() {
            listed();
            d._onEvent({ event: "handled", intent: "todo_done", item: "Uno", label: "hecho: Uno", undo: true });
            compare(d.osd.kind, "list");
            compare(d.listingDone.undo, true);
            compare(d.listingDone.text, "Hecho: Uno");
            compare(d.listingDone.item, "");
            d._onEvent({ event: "listing", listing: body(2) });
            compare(d.listing.id, 2);
            compare(d.listingFocus, 0);
            compare(d.listingDone.text, "Hecho: Uno");
            compare(d.osd.kind, "list");
        }

        function test_same_listing_marked_keeps_focus() {
            listed();
            d._onEvent({ event: "focused", listing: 1, n: 1 });
            d._onEvent({ event: "listing", listing: body(1) });
            compare(d.listingFocus, 1);
        }

        function test_a_pick_shows_the_card_again_once_gone() {
            listed();
            d._hide();
            d._onEvent({ event: "handled", intent: "choose_option", item: "Uno" });
            compare(d.osd.kind, "list");
        }

        function test_an_action_without_the_card_gets_its_own() {
            listed();
            d._hide();
            d.osd = ({});
            d._onEvent({ event: "ran", intent: "todo_done", item: "Uno", label: "hecho" });
            compare(d.osd.kind, "done");
        }

        function test_a_ran_card_shows_what_the_handler_noted() {
            d._onEvent({ event: "ran", intent: "open_url", note: "Abrí www.netflix.com: lo encontré buscando «Netflix»." });
            compare(d.osd.kind, "done");
            compare(d.osd.note, "Abrí www.netflix.com: lo encontré buscando «Netflix».");
        }

        function test_an_unkept_listing_is_an_answer() {
            d._onEvent({ event: "answered", intent: "todo_list", answer: "x", listing: Object.assign(body(0), { id: 0 }) });
            compare(d.osd.kind, "answer");
            compare(d.listing, null);
        }

        function test_an_answer_without_a_listing_keeps_the_last() {
            listed();
            d._onEvent({ event: "answered", intent: "ask_general", answer: "42" });
            compare(d.osd.kind, "answer");
            compare(d.listing.id, 1);
        }

        function test_list_panel_hands_the_listing_over() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            compare(panelSpy.count, 1);
            compare(panelSpy.signalArguments[0][0].id, 1);
        }

        function test_a_press_sends_the_phrase_as_a_button() {
            const c = client();
            c.sent = [];
            d.sayListed("la dos");
            compare(c.sent[0], { cmd: "transcript", text: "la dos", button: true });
            listed();
            d.sayListed("la uno hecha");
            compare(c.sent[c.sent.length - 1], { cmd: "transcript", text: "la uno hecha", button: true, listing: 1 });
            verify(!d.sayListed(""));
        }
        function test_a_listing_carries_its_language() {
            d._onEvent({ event: "answered", intent: "todo_list", answer: "x", lang: "en", listing: Object.assign(body(1), { lang: "en" }) });
            compare(d.listing.lang, "en");
            listed();
            compare(d.listing.lang, "es");
        }

        function test_list_panel_opens_the_panel_and_closes_the_answer() {
            listed();
            d._openPanel({ intent: "ask_general", answer: "x" });
            verify(d.panelOpen);
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            verify(d.listPanelOpen);
            verify(!d.panelOpen);
            d._openPanel({ intent: "ask_general", answer: "y" });
            verify(!d.listPanelOpen);
        }

        function test_close_the_list_by_voice() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            d._onEvent({ event: "handled", intent: "answer_close" });
            verify(!d.listPanelOpen);
        }

        function test_with_the_panel_open_results_go_to_its_status_line() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            d._hide();
            d.osd = ({});
            d._onEvent({ event: "handled", intent: "choose_option", item: "Dos" });
            verify(d.osd.kind === undefined);
            d._onEvent({ event: "ran", intent: "todo_done", item: "Uno", label: "hecho: Uno", undo: true });
            verify(d.osd.kind === undefined);
            compare(d.listingDone.text, "Hecho: Uno");
            compare(d.listingDone.undo, true);
            d._onEvent({ event: "listing", listing: body(3) });
            compare(d.listing.id, 3);
            compare(d.listingDone.text, "Hecho: Uno");
        }

        function test_with_the_panel_open_a_press_clears_the_thinking_card() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            d._onEvent({ event: "heard", text: "la dos" });
            compare(d.osd.kind, "thinking");
            hideSpy.clear();
            d._onEvent({ event: "handled", intent: "choose_option", item: "Dos" });
            compare(hideSpy.count, 1);
            d._onEvent({ event: "heard", text: "la uno hecha" });
            hideSpy.clear();
            d._onEvent({ event: "ran", intent: "todo_done", item: "Uno", label: "hecho: Uno", undo: true });
            compare(hideSpy.count, 1);
        }

        function test_with_the_panel_open_a_new_listing_goes_to_it() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            d.osd = ({});
            d._onEvent({ event: "answered", intent: "todo_list", answer: "x", lang: "es", listing: body(6) });
            compare(d.listing.id, 6);
            verify(d.osd.kind !== "list");
            verify(d.listPanelOpen);
        }

        function test_with_the_panel_open_a_relisting_with_no_card_refreshes_it_even_emptied() {
            listed();
            d._onEvent({ event: "handled", intent: "list_panel", panel: { kind: "list", listing: body(1) } });
            d._hide();
            d.osd = ({});
            const emptied = Object.assign(body(4), { count: 0, sections: [], items: [] });
            d._onEvent({ event: "listing", listing: emptied });
            compare(d.listing.id, 4);
            compare(d.listing.items.length, 0);
            verify(d.osd.kind === undefined);
            verify(d.listPanelOpen);
        }

        function test_without_the_panel_an_action_off_the_card_still_gets_its_own() {
            listed();
            d._hide();
            d.osd = ({});
            d._onEvent({ event: "ran", intent: "todo_done", item: "Uno", label: "hecho" });
            compare(d.osd.kind, "done");
        }
        function test_the_socket_setting_points_the_client_elsewhere() {
            compare(client().socket, "");
            d.pluginService = plugins;
            compare(client().socket, "");
            plugins.settings = { orfeo: { enabled: true, socket: "/tmp/fake/orfeo.sock" } };
            compare(client().socket, "/tmp/fake/orfeo.sock");
            plugins.settings = { orfeo: { enabled: true } };
            compare(client().socket, "");
            d.pluginService = null;
        }

        function settingsFile() {
            for (let i = 0; i < d.resources.length; i++)
                if (d.resources[i].watchChanges !== undefined)
                    return d.resources[i];
            return null;
        }

        function test_an_edit_to_the_settings_file_made_outside_dms_moves_the_socket() {
            // DMS reads the file once and keeps what it read: its plugin data says nothing.
            d.pluginService = plugins;
            const file = settingsFile();
            verify(file.watchChanges);
            file.content = JSON.stringify({ orfeo: { enabled: true, socket: "/tmp/fake/orfeo.sock" } });
            file.fileChanged();
            compare(client().socket, "/tmp/fake/orfeo.sock");
            // An editor caught mid-write: the last reading stands.
            file.content = "{ half written";
            file.fileChanged();
            compare(client().socket, "/tmp/fake/orfeo.sock");
            file.content = JSON.stringify({ orfeo: { enabled: true } });
            file.fileChanged();
            compare(client().socket, "");
            file.content = JSON.stringify({ orfeo: { enabled: true, socket: "/tmp/fake/orfeo.sock" } });
            file.fileChanged();
            file.content = null;
            file.fileChanged();
            compare(client().socket, "");
            d.pluginService = null;
        }

        function test_a_typed_to_do_goes_as_todo_add_not_as_a_transcript() {
            listed();
            const c = client();
            c.sent = [];
            c.reply = { ok: true, todo: 8, title: "comprar pan y abre firefox" };
            let error = null;
            verify(d.addTodo("  comprar pan y abre firefox ", e => error = e));
            c.reply = null;
            compare(c.sent[0], { cmd: "todo_add", title: "comprar pan y abre firefox", lang: "es", listing: 1 });
            verify(!c.sent.some(m => m.cmd === "transcript"));
            compare(error, "");
            compare(d.listingDone.text, "Añadido: «comprar pan y abre firefox»");
            verify(!d.addTodo("   ", e => error = e));
        }

        function test_a_typed_to_do_is_undone_by_its_id_within_the_window_given() {
            listed();
            const c = client();
            c.reply = { ok: true, todo: 8, title: "pagar la luz", undo_seconds: 60 };
            d.addTodo("pagar la luz", e => {});
            compare(d.listingDone.typed, 8);
            c.sent = [];
            c.reply = null;
            // A second press before the daemon answers sends nothing.
            verify(d.undoTyped());
            verify(!d.undoTyped());
            compare(c.sent, [{ cmd: "todo_undo", todo: 8, listing: 1 }]);
            c.reply = { ok: true, todo: 9, title: "regar", undo_seconds: 60 };
            d.addTodo("regar", e => {});
            c.reply = { ok: true, todo: 9 };
            verify(d.undoTyped());
            c.reply = null;
            compare(d.listingDone.text, "Quitado: «regar»");
            verify(!d.undoTyped());
        }

        function test_a_typed_to_do_cannot_be_undone_once_its_window_passed() {
            listed();
            const c = client();
            c.reply = { ok: true, todo: 8, title: "pagar la luz", undo_seconds: 0.05 };
            d.addTodo("pagar la luz", e => {});
            c.reply = null;
            tryVerify(() => d.listingDone.typed === 0, 1000);
            compare(d.listingDone.text, "Añadido: «pagar la luz»");
            c.sent = [];
            verify(!d.undoTyped());
            compare(c.sent, []);
        }

        function test_a_typed_to_do_refused_says_why() {
            listed();
            const c = client();
            c.reply = { ok: false, error: "title: the text is empty" };
            let error = null;
            d.addTodo("x", e => error = e);
            c.reply = null;
            compare(error, "title: the text is empty");
            compare(d.listingDone, null);
        }
    }

    TestCase {
        name: "DaemonResultCards"

        function init() {
            d._hide();
            d._setListing(null);
            d.osd = ({});
            d.closeListPanel();
            d.closePanel();
        }

        function test_a_done_card_says_the_label_and_hides_the_diagnostic_detail() {
            d._onEvent({ event: "handled", intent: "todo_done", item: "renovar el pasaporte", label: "hecho: «renovar el pasaporte»", detail: "to-do 4 done", via: "item_act", undo: true });
            compare(d.osd.kind, "done");
            compare(d.osd.title, "Hecho: «renovar el pasaporte»");
            compare(d.osd.item, "");
            verify(!d.osd.detail);
        }

        function test_a_done_card_keeps_the_item_its_label_does_not_name() {
            d._onEvent({ event: "ran", intent: "mail_open", item: "Factura de octubre", label: "abre el correo" });
            compare(d.osd.item, "Factura de octubre");
        }

        function test_an_undo_card_says_undone_without_the_intent_or_detail() {
            d._onEvent({ event: "undone", intent: "undo", detail: "undo of todo_done: reopened to-do 4" });
            compare(d.osd.title, "Deshecho");
            verify(!d.osd.detail);
        }

        function test_an_undo_card_says_what_the_daemon_undid() {
            d._onEvent({ event: "undone", intent: "undo", lang: "es", say: "Reabierto: «renovar el pasaporte»", detail: "undo of todo_done: reopened to-do 4" });
            compare(d.osd.title, "Reabierto: «renovar el pasaporte»");
            verify(!d.osd.detail);
        }

        function test_an_undo_on_the_list_card_says_what_the_daemon_undid() {
            d._onEvent({ event: "answered", intent: "todo_list", answer: "x", lang: "es", listing: body(1) });
            d._onEvent({ event: "undone", intent: "undo", lang: "es", say: "Reabierto: «Uno»", label: "hecho: Uno" });
            compare(d.listingDone.text, "Reabierto: «Uno»");
        }

        function test_a_handled_card_without_a_label_never_names_the_intent() {
            d._onEvent({ event: "handled", intent: "wake_word_on", lang: "es" });
            compare(d.osd.title, "Hecho");
            d._onEvent({ event: "handled", intent: "wake_word_on", lang: "en" });
            compare(d.osd.title, "Done");
        }

        function test_a_failure_says_the_daemons_words_under_a_title_without_the_intent() {
            d._onEvent({ event: "failed", intent: "focus_act", lang: "es", say: "Eso no se puede hacer con este elemento.", detail: "nothing does read on a todo.item" });
            compare(d.osd.title, "No se pudo");
            compare(d.osd.detail, "Eso no se puede hacer con este elemento.");
            d._onEvent({ event: "failed", intent: "item_act", lang: "en", say: "The list has only 4.", detail: "the list has 4 items, not 9" });
            compare(d.osd.title, "Couldn't");
            compare(d.osd.detail, "The list has only 4.");
        }

        function test_a_red_card_asks_in_words_and_still_states_the_call() {
            const call = "mail_trash: mailspring trash_threads: threadIds [\"t1\"]; thread «Contrato»";
            d._onEvent({ event: "pending", intent: "mail_trash", outcome: "pending", lang: "es", label: "bórralo", ask: "¿Mandar «Contrato» a la papelera?", detail: call, seconds_left: 5 });
            compare(d.osd.title, "¿Mandar «Contrato» a la papelera?");
            compare(d.osd.detail, call);
            d._endPending();
            d._onEvent({ event: "pending", intent: "reboot", outcome: "pending", lang: "es", label: "reinicia el equipo", argv: ["systemctl", "reboot"], detail: "reboot: systemctl reboot", seconds_left: 5 });
            compare(d.osd.title, "¿Reinicia el equipo?");
            d._endPending();
            d._onEvent({ event: "pending", intent: "app_kill", outcome: "pending", lang: "en", label: "kill firefox", detail: "app_kill: kills firefox", seconds_left: 5 });
            compare(d.osd.title, "Kill firefox?");
            d._endPending();
        }

        function test_a_plan_s_held_press_is_red_only_when_it_ends_the_plan() {
            const press = { event: "pending", intent: "press_control", outcome: "pending", lang: "es", plan: "abre el perfil", ask: "¿Pulso el botón «Enviar»?", detail: "press_control: press button", seconds_left: 5 };
            d._onEvent(press);
            compare(d.osd.tone, "warning");
            d._endPending();
            d._onEvent(Object.assign({ risk: "red" }, press));
            compare(d.osd.tone, "error");
            d._endPending();
        }

        function test_a_plan_s_question_shows_its_five_names() {
            d._onEvent({ event: "choice", intent: "press_control", outcome: "choice", lang: "es", ask: "¿Cuál: 1 a, 2 b, 3 c, 4 d, 5 e?", options: ["a", "b", "c", "d", "e"], detail: "1 · a   2 · b   3 · c   4 · d   5 · e", plan: "abre el perfil", steps: 1, seconds_left: 60 });
            compare(d.pendingKind, "choice");
            compare(d.pendingIntent, "a / b / c / d / e");
            compare(d.pendingTotal, 60);
            d._endPending();
        }

        function test_a_red_card_drops_a_detail_that_only_repeats_its_quoted_call() {
            d._onEvent({ event: "pending", intent: "logout", outcome: "pending", lang: "es", argv: ["hyprctl", "dispatch", "hl.dsp.exit()"], detail: "logout: hyprctl dispatch 'hl.dsp.exit()'", detail_is_argv: true, seconds_left: 5 });
            compare(d.osd.detail, "");
            compare(d.osd.argv, ["hyprctl", "dispatch", "hl.dsp.exit()"]);
            d._endPending();
        }

        function test_an_english_red_card_is_answered_in_english() {
            d._onEvent({ event: "pending", intent: "reboot", outcome: "pending", lang: "en", argv: ["systemctl", "reboot"], detail: "reboot: systemctl reboot", detail_is_argv: true, seconds_left: 5 });
            compare(d.osd.lang, "en");
            compare(d.osd.title, "Confirm? · reboot");
            compare(d.osd.answers, ["«confirm»", "«cancel»"]);
            compare(d.osd.note, "Say «confirm» to do it or «cancel» to drop it");
            d._endPending();
            d._onEvent({ event: "pending", intent: "reboot", outcome: "pending", lang: "es", argv: ["systemctl", "reboot"], detail: "reboot: systemctl reboot", detail_is_argv: true, seconds_left: 5 });
            compare(d.osd.answers, ["«confirmo»", "«cancela»"]);
            d._endPending();
            d._onEvent({ event: "choice", options: ["a", "b"], detail: "1 · a   2 · b", lang: "en", seconds_left: 8 });
            compare(d.osd.title, "Which one?");
            compare(d.osd.note, "Say its number; «cancel» drops it");
            d._endPending();
        }

        function test_a_failure_shows_a_localized_line_not_the_detail() {
            d._onEvent({ event: "failed", intent: "item_act", item: "comprar café", detail: "nothing does read on a todo.item" });
            compare(d.osd.detail, "No se pudo hacer · detalles en el historial");
            compare(d.osd.item, "comprar café");
            d._onEvent({ event: "answered", intent: "todo_list", answer: "x", lang: "en", listing: Object.assign(body(1), { lang: "en" }) });
            d._hide();
            d._onEvent({ event: "failed", intent: "item_act", detail: "list 1 was replaced by a newer one" });
            compare(d.osd.detail, "Couldn't do it · details in the history");
        }
    }

    TestCase {
        name: "DaemonSignIn"

        function init() {
            d._hide();
            d.osd = ({});
            d.helpLang = "es";
            d._signInFromStatus({});
        }

        function test_a_sign_in_needed_is_shown_once() {
            d._onEvent({ event: "sign_in_needed", plugin: "demeteo", detail: "needs sign-in: orfeo mcp login demeteo", command: "orfeo mcp login demeteo" });
            compare(d.osd.title, "Demeteo necesita que inicies sesión");
            compare(d.osd.detail, "orfeo mcp login demeteo");
            d._hide();
            d.osd = ({});
            d._signInFromStatus({ demeteo: "orfeo mcp login demeteo" });
            d._onEvent({ event: "sign_in_needed", plugin: "demeteo", command: "orfeo mcp login demeteo" });
            verify(d.osd.title === undefined);
            compare(d.signInNeeded, { demeteo: "orfeo mcp login demeteo" });
        }

        function test_a_status_naming_it_first_shows_it_in_english_too() {
            d.helpLang = "en";
            d._signInFromStatus({ demeteo: "orfeo mcp login demeteo" });
            compare(d.osd.title, "Demeteo needs you to sign in");
        }

        function test_once_signed_in_it_is_shown_again_when_needed_anew() {
            d._signInFromStatus({ demeteo: "orfeo mcp login demeteo" });
            d._hide();
            d.osd = ({});
            d._signInFromStatus({});
            compare(d.signInNeeded, {});
            d._onEvent({ event: "sign_in_needed", plugin: "demeteo", command: "orfeo mcp login demeteo" });
            compare(d.osd.title, "Demeteo necesita que inicies sesión");
        }
    }

    TestCase {
        name: "DaemonPointed"

        readonly property var leftScreen: ({ x: 0, y: 0, width: 1920, height: 1080 })
        readonly property var rightScreen: ({ x: 1920, y: 0, width: 2560, height: 1440 })

        function init() {
            d.pointed = null;
        }

        function test_one_box_is_drawn_unnumbered_on_its_screen_only() {
            d._onEvent({ event: "pointed", label: "Guardar", boxes: [{ n: 1, box: [2120, 110, 80, 30] }], seconds: 4 });
            compare(d.pointed.label, "Guardar");
            compare(d.pointedOn(leftScreen), []);
            compare(d.pointedOn(rightScreen), [{ n: 0, x: 200, y: 110, width: 80, height: 30 }]);
        }

        function test_several_are_numbered() {
            d._onEvent({ event: "pointed", label: "Exportar", boxes: [{ n: 1, box: [300, 110, 120, 30] }, { n: 2, box: [430, 110, 120, 30] }] });
            compare(d.pointedOn(leftScreen).map(b => b.n), [1, 2]);
        }

        function test_a_box_with_no_area_or_no_shape_is_dropped() {
            d._onEvent({ event: "pointed", label: "x", boxes: [{ n: 1, box: [0, 0, 0, 30] }, { n: 2, box: [1, 2] }, null] });
            compare(d.pointed, null);
            compare(d.pointedOn(leftScreen), []);
        }

        function test_the_rings_go_when_their_time_is_up() {
            d._onEvent({ event: "pointed", label: "Guardar", boxes: [{ n: 1, box: [10, 10, 80, 30] }], seconds: 0.05 });
            verify(d.pointed !== null);
            tryCompare(d, "pointed", null, 2000);
        }

        function test_no_screen_draws_nothing() {
            d._onEvent({ event: "pointed", label: "Guardar", boxes: [{ n: 1, box: [10, 10, 80, 30] }] });
            compare(d.pointedOn(null), []);
        }
    }
}
