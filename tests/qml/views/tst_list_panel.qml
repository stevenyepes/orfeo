import QtQuick
import QtTest
import "fixtures.js" as F

Item {
    id: top
    width: 1000
    height: 1000

    FakeOrfeo { id: fake }
    OrfeoListPanel { id: panel; orfeo: fake }

    TestCase {
        name: "ListPanel"
        when: windowShown

        function init() {
            fake.listPanelOpen = false;
            fake.said = [];
            fake.added = [];
            fake.undone = 0;
            fake.addReply = "";
            panel.draft = "";
            panel.addError = "";
            fake.listingFocus = 0;
            fake.listingDone = null;
            fake.listing = F.todos("es");
            fake.listPanelOpen = true;
            wait(50);
        }

        function find(item, pred) {
            if (!item)
                return null;
            if (pred(item))
                return item;
            const kids = item.children || [];
            for (let i = 0; i < kids.length; i++) {
                const hit = find(kids[i], pred);
                if (hit)
                    return hit;
            }
            if (item.contentItem && item.contentItem !== item) {
                const hit = find(item.contentItem, pred);
                if (hit)
                    return hit;
            }
            return null;
        }

        function all(item, pred, out) {
            out = out || [];
            if (!item)
                return out;
            if (pred(item))
                out.push(item);
            const kids = item.children || [];
            for (let i = 0; i < kids.length; i++)
                all(kids[i], pred, out);
            return out;
        }

        function named(name) {
            return find(panel, it => it.accessibleName === name && it.visible);
        }

        function texts() {
            return all(panel, it => it.text !== undefined && typeof it.text === "string" && it.visible && it.text.length > 0).map(t => t.text);
        }

        function test_opens_with_the_listing() {
            verify(panel.shown);
            compare(panel.groups.length, 6);
            compare(panel.groups[0].key, "over");
        }

        // Opened by voice over a fullscreen window, a Top-layer panel sits
        // unseen beneath it, asking for the keyboard.
        function test_shows_over_a_fullscreen_window() {
            verify(panel.useOverlayLayer);
        }

        function test_checkbox_sends_the_done_take() {
            const box = named("Hecho: Llamar a la notaría");
            verify(box);
            mouseClick(box);
            compare(fake.said, ["la dos hecha"]);
        }

        function test_row_click_sends_the_pick() {
            const row = named("4. Factura de noviembre, mañana 9:00");
            verify(row);
            mouseClick(row);
            compare(fake.said, ["la cuatro"]);
        }

        function test_keyboard_presses_a_row() {
            const row = named("1. Pagar el arriendo, ayer 9:00");
            row.forceActiveFocus();
            compare(row.border.width, 2);
            keyClick(Qt.Key_Return);
            keyClick(Qt.Key_Space);
            compare(fake.said, ["la uno", "la uno"]);
        }

        function test_picked_item_has_its_actions_in_the_bar() {
            fake.listingFocus = 3;
            wait(20);
            verify(texts().indexOf("«la tres» · Revisar el horno") >= 0);
            const later = named("Mañana «mañana»");
            verify(later);
            mouseClick(later);
            compare(fake.said, ["la tres para mañana"]);
            verify(!named("Archivar: aún no disponible"));
        }

        function test_status_line_when_nothing_is_picked() {
            verify(texts().some(t => t.indexOf("«la tres»") >= 0 && t.indexOf("Haz clic") === 0));
            fake.listingDone = { text: "Hecho", item: "Revisar el horno", undo: true };
            wait(20);
            verify(texts().indexOf("Hecho: «Revisar el horno»") >= 0);
            mouseClick(named("Deshacer «deshaz»"));
            compare(fake.said, ["deshaz"]);
        }

        function test_a_typed_to_do_is_undone_by_its_own_request_not_by_deshaz() {
            fake.listingDone = { text: "Añadido: «pagar la luz»", item: "", undo: false, typed: 9 };
            wait(20);
            verify(!named("Deshacer «deshaz»"));
            mouseClick(named("Deshacer"));
            compare(fake.undone, 1);
            compare(fake.said, []);
            fake.listingDone = { text: "Añadido: «pagar la luz»", item: "", undo: false, typed: 0 };
            wait(20);
            verify(!named("Deshacer"));
        }

        function test_tabs_filter_without_renumbering() {
            mouseClick(named("Hoy 3"));
            compare(panel.tab, "today");
            compare(panel.groups.map(g => g.key), ["over", "today"]);
            mouseClick(named("Correos 2"));
            compare(panel.groups.map(g => g.items.map(i => i.n)), [[4], [8]]);
            fake.listingFocus = 1;
            wait(20);
            compare(panel.tab, "all");
        }

        function test_mail_folds_notices_and_offers_no_archive_yet() {
            fake.listing = F.mail();
            wait(20);
            verify(panel.isFolded("notice"));
            verify(!named("6. Tu extracto de noviembre está listo"));
            const head = named("Avisos 3, plegado");
            verify(head);
            mouseClick(head);
            verify(named("6. Tu extracto de noviembre está listo"));
            fake.listingFocus = 1;
            wait(20);
            const archive = named("Archivar: aún no disponible");
            verify(archive);
            verify(!archive.live);
            mouseClick(archive);
            compare(fake.said, []);
            mouseClick(named("Ábrelo «ábrelo»"));
            compare(fake.said, ["la uno ábrela"]);
        }

        function test_a_real_archive_action_replaces_the_placeholder() {
            const listing = F.mail();
            listing.items[0].actions.push(F.act(1, "archive", "Archivar", "archívalo", "la uno archívala", "yellow", false));
            fake.listing = listing;
            fake.listingFocus = 1;
            wait(20);
            verify(named("Archivar «archívalo»"));
            verify(!named("Archivar: aún no disponible"));
        }

        function test_a_pick_in_a_folded_section_unfolds_it() {
            fake.listing = F.mail();
            wait(20);
            fake.listingFocus = 7;
            wait(20);
            verify(!panel.isFolded("notice"));
        }

        function test_the_listing_refreshes_in_place() {
            const next = F.todos("es");
            next.id = 9;
            next.items = next.items.slice(1).map((it, i) => Object.assign({}, it, { n: i + 1 }));
            next.count = 11;
            fake.listing = next;
            wait(20);
            verify(!named("1. Pagar el arriendo, ayer 9:00"));
            verify(named("1. Llamar a la notaría, 10:00"));
        }

        function test_a_to_do_that_comes_back_says_so_beside_its_due_time() {
            const next = F.todos("es");
            next.items[1] = Object.assign({}, next.items[1], { repeat: "cada lunes" });
            fake.listing = next;
            wait(20);
            verify(named("2. Llamar a la notaría, 10:00, cada lunes"));
            verify(texts().indexOf("10:00 ↻") >= 0);
            verify(texts().indexOf("18:30") >= 0);
        }

        function test_marked_done_is_checked_and_not_pressable() {
            const next = F.todos("es");
            next.items[1] = Object.assign({}, next.items[1], { acted: "done" });
            fake.listing = next;
            wait(20);
            const box = named("Hecho: Llamar a la notaría");
            verify(!box.live);
            mouseClick(box);
            compare(fake.said, []);
        }

        function test_english() {
            fake.listing = F.todos("en");
            wait(20);
            verify(texts().indexOf("To-dos") >= 0);
            verify(named("Today 3"));
        }

        function test_close_button_and_no_listing_close_it() {
            mouseClick(named("Cerrar el panel"));
            verify(!fake.listPanelOpen);
            verify(!panel.shown);
            fake.listPanelOpen = true;
            verify(panel.shown);
            fake.listing = null;
            verify(!fake.listPanelOpen);
        }
        function addInput() {
            return find(panel, it => it.inputMethodHints !== undefined && it.selectByMouse !== undefined && it.visible);
        }

        function type(input, text) {
            input.forceActiveFocus();
            for (const c of text)
                keyClick(c);
        }

        function test_a_typed_to_do_is_added_never_said() {
            const input = addInput();
            verify(input);
            verify(!named("Añadir").live);
            type(input, " comprar pan y abre firefox ");
            compare(panel.draft, " comprar pan y abre firefox ");
            keyClick(Qt.Key_Return);
            compare(fake.added, ["comprar pan y abre firefox"]);
            compare(fake.said, []);
            compare(panel.draft, "");
            compare(input.text, "");
        }

        function test_the_add_button_adds_and_an_error_keeps_the_text() {
            fake.addReply = "title: 130 characters exceed the limit of 120";
            type(addInput(), "pagar la luz");
            mouseClick(named("Añadir"));
            compare(fake.added, ["pagar la luz"]);
            compare(panel.draft, "pagar la luz");
            verify(texts().indexOf("title: 130 characters exceed the limit of 120") >= 0);
        }

        function test_the_add_field_says_a_phrase_without_slot_markers() {
            compare(panel.addPlaceholder(), "Añade un pendiente…  (o di «recuérdame comprar pan hoy»)");
            fake.listing = F.todos("en");
            wait(20);
            compare(panel.addPlaceholder(), "Add a to-do…  (or say “remind me to buy bread today”)");
        }

        function test_the_add_field_hint_stays_on_one_line() {
            const hint = find(panel, it => it.text === panel.addPlaceholder() && it.visible);
            verify(hint);
            compare(hint.lineCount, 1);
        }

        // DMS's StyledText wraps: a long title must not spill over the rows below it.
        function test_a_long_title_stays_inside_its_row() {
            const long = "Llamar al banco por el cobro duplicado de la tarjeta y pedir que devuelvan la cuota de manejo de noviembre";
            const listing = F.todos("es");
            listing.items[8].label = long;
            fake.listing = listing;
            wait(20);
            const label = find(panel, it => it.text === long && it.visible);
            verify(label);
            verify(label.lineCount <= 2);
            verify(label.height <= 48);
        }

        function test_the_panel_keeps_its_height_whatever_it_lists() {
            const tall = panel.height;
            mouseClick(named("Hoy 3"));
            wait(20);
            compare(panel.tab, "today");
            compare(panel.height, tall);
            const todos = F.todos("es");
            fake.listing = Object.assign({}, todos, { id: 2, items: todos.items.slice(0, 2) });
            wait(20);
            compare(panel.height, tall);
            fake.listing = Object.assign({}, todos, { id: 3, items: todos.items.concat(todos.items.map(it => Object.assign({}, it, { n: it.n + todos.items.length }))) });
            wait(20);
            compare(panel.height, tall);
            fake.listing = F.mail();
            wait(20);
            compare(panel.height, tall);
            fake.listPanelOpen = false;
            fake.listing = Object.assign({}, todos, { items: todos.items.slice(0, 1) });
            fake.listPanelOpen = true;
            wait(50);
            compare(panel.height, tall);
        }

        function test_a_to_do_listing_emptied_stays_a_to_do_listing() {
            fake.listing = Object.assign(F.todos("es"), { id: 6, count: 0, sections: [], items: [] });
            wait(20);
            verify(texts().indexOf("Pendientes") >= 0);
            verify(texts().indexOf("Nada pendiente.") >= 0);
            verify(addInput());
            fake.listing = Object.assign(F.todos("en"), { id: 7, count: 0, sections: [], items: [] });
            wait(20);
            verify(texts().indexOf("Nothing to do.") >= 0);
        }

        function test_no_add_field_on_a_mail_listing() {
            fake.listing = F.mail();
            wait(20);
            verify(!addInput());
            verify(!named("Añadir"));
        }
    }
}
