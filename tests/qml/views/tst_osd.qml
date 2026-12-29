import QtQuick
import QtTest

Item {
    id: top
    width: 640
    height: 700

    QtObject {
        id: fake
        signal osdShow
        signal osdHide
        property var osd: ({ kind: "list", listing: 1, quote: "q", detail: "Tienes 7.", lang: "es" })
        property var listing: ({ id: 1, count: 7, panel: "muéstralos todos", items: [
            { n: 1, label: "Uno", kind: "todo.item@orfeo", section: "over", due: "ayer 9:00", pick: "la uno", acted: null,
              actions: [ { role: "done", label: "Hecho", say: "hecho", take: "la uno hecha", risk: "green", suggested: true } ] },
            { n: 2, label: "Dos", kind: "mail.thread@x", section: "today", due: null, pick: "la dos", acted: null,
              actions: [ { role: "read", label: "Ábrelo", say: "ábrelo", take: "la dos ábrela", risk: "green", suggested: true },
                         { role: "later", label: "Mañana", say: "mañana", take: "la dos para mañana", risk: "yellow", suggested: false } ] },
            { n: 3, label: "Tres", kind: "todo.item@orfeo", origin: "mail.thread", section: "none", due: null, pick: "la tres", acted: null, actions: [] },
            { n: 4, label: "Cuatro", kind: "todo.item@orfeo", section: "none", due: null, pick: "la cuatro", acted: null, actions: [] },
            { n: 5, label: "Cinco", kind: "todo.item@orfeo", section: "none", due: null, pick: "la cinco", acted: null, actions: [] },
            { n: 6, label: "Seis", kind: "todo.item@orfeo", section: "none", due: null, pick: "la seis", acted: null, actions: [] },
            { n: 7, label: "Siete", kind: "todo.item@orfeo", section: "none", due: null, pick: "la siete", acted: null, actions: [] }
        ] })
        property int listingFocus: 0
        property var listingDone: null
        property bool osdHovered: false
        property var micLevels: []
        property int levelBars: 28
        property string thinkingLayer: ""
        property string thinkingTrust: ""
        property var layers: ({})
        property int planTotal: 0
        property real pendingTotal: 0
        property real pendingLeft: 0
        property bool pendingActive: false
        property bool speaking: false
        property var said: []
        function intentPhrase(id, lang) { return id === "undo" ? "deshaz" : ""; }
        function sayListed(p) { said = said.concat([p]); return true; }
    }

    OrfeoOsd {
        id: osd
        orfeo: fake
    }

    function find(item, pred) {
        if (pred(item))
            return item;
        for (let i = 0; i < item.children.length; i++) {
            const f = find(item.children[i], pred);
            if (f)
                return f;
        }
        return null;
    }

    function textItem(t) {
        return find(osd, i => i.text === t && i.visible);
    }

    TestCase {
        name: "OsdListCard"
        when: windowShown

        function init() {
            fake.said = [];
            fake.listingFocus = 0;
            fake.listingDone = null;
            fake.osd = { kind: "list", listing: 1, quote: "q", detail: "Tienes 7.", lang: "es" };
        }

        function test_a_red_question_with_a_long_subject_is_shown_whole() {
            const question = "¿Mandar «¿La criptografía de Bitcoin está rota? Un repaso largo del paper» a la papelera?";
            fake.osd = { kind: "confirm", tone: "error", title: question, quote: "bórralo", detail: "mail_trash: mailspring trash_threads", lang: "es" };
            const title = textItem(question);
            verify(title);
            verify(!title.truncated);
        }

        function test_clicks_only_on_a_list_card() {
            verify(osd.listShown);
            verify(osd.enableMouseInteraction);
            // Read as the shared surface does, from a var: the card's own, not DOSD's.
            const host = osd;
            compare(host.maskItem, osd.contentLoader);
            fake.osd = { kind: "answer", detail: "x" };
            verify(!osd.listShown);
            verify(!osd.enableMouseInteraction);
            compare(host.maskItem, null);
        }

        function test_a_card_off_the_surface_is_not_busy() {
            fake.osd = { kind: "thinking", busy: true };
            verify(osd.busy);
            osd.attached = false;
            verify(!osd.busy);
            osd.attached = true;
        }

        function test_five_rows_a_row_sends_its_pick() {
            compare(osd.rows.length, 5);
            verify(textItem("Cinco") !== null);
            verify(textItem("Seis") === null);
            mouseClick(textItem("Dos"));
            compare(fake.said, ["la dos"]);
        }

        function test_the_picked_row_shows_its_actions_and_a_press_sends_take() {
            verify(textItem("Ábrelo") === null);
            fake.listingFocus = 2;
            wait(50);
            const button = textItem("Mañana");
            verify(button !== null);
            verify(textItem("«ábrelo»") !== null);
            mouseClick(button);
            compare(fake.said, ["la dos para mañana"]);
        }

        function test_a_pick_past_the_rows_takes_the_last_place() {
            fake.listingFocus = 7;
            compare(osd.rows.map(r => r.n), [1, 2, 3, 4, 7]);
        }

        function test_footer_hint_and_the_panel_phrase() {
            verify(textItem("Di «la tres» o haz clic") !== null);
            mouseClick(textItem("Ver los 7"));
            compare(fake.said, ["muéstralos todos"]);
        }

        function test_done_line_undoes_with_the_undo_phrase() {
            verify(textItem("Deshacer") === null);
            fake.listingDone = { text: "Hecho", item: "Uno", undo: true };
            wait(50);
            verify(textItem("Hecho «Uno»") !== null);
            mouseClick(textItem("Deshacer"));
            compare(fake.said, ["deshaz"]);
        }

        function test_a_stale_summary_is_hidden_once_relisted() {
            verify(textItem("Tienes 7.") !== null);
            fake.osd = { kind: "list", listing: 9, quote: "q", detail: "Tienes 7.", lang: "es" };
            verify(textItem("Tienes 7.") === null);
        }

        // DMS's StyledText wraps: a long title must not spill over the rows below it.
        function test_a_long_title_stays_inside_its_row() {
            const long = "Llamar al banco por el cobro duplicado de la tarjeta y pedir que devuelvan la cuota de manejo de noviembre, y de paso preguntar por el seguro del carro que vence en enero";
            const before = fake.listing;
            const listing = Object.assign({}, before);
            listing.items = before.items.slice();
            listing.items[0] = Object.assign({}, listing.items[0], { label: long });
            fake.listing = listing;
            wait(20);
            const label = textItem(long);
            verify(label);
            verify(label.lineCount <= 2);
            verify(label.height <= 44);
            fake.listing = before;
        }

        function test_a_to_do_kept_from_a_mail_shows_the_mail_icon() {
            const icons = [];
            (function walk(item) {
                if (item.name === "mail" && item.visible)
                    icons.push(item);
                for (let i = 0; i < item.children.length; i++)
                    walk(item.children[i]);
            })(osd);
            compare(icons.length, 2);
        }
    }
}
