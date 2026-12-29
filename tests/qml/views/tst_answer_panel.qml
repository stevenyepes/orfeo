import QtQuick
import QtTest
import "fixtures.js" as F

Item {
    id: top
    width: 1000
    height: 1000

    QtObject {
        id: fake
        property var panel: ({})
        property bool panelOpen: false
        property bool speaking: false
        property var listing: null
        property var said: []
        // What a daemon before D-201's amendment carried: the panel must ignore it.
        property int offersSerial: 1
        function sayListed(p) { said = said.concat([p]); return true; }
        function sayIntent(id, lang) { said = said.concat(["intent:" + id]); return true; }
        function hush() {}
        function closePanel() { panelOpen = false; }
        function openLink(url, lang) {}
    }

    OrfeoAnswerPanel { id: panel; orfeo: fake }

    TestCase {
        name: "AnswerPanel"
        when: windowShown

        function init() {
            fake.said = [];
            fake.listing = F.todos("es");
            fake.panel = { intent: "todo_list", question: "pendientes", answer: "Tienes 12.", lang: "es", listing: 4,
                           offers: [{ n: 1, role: "done", text: "Hecho «Pagar el arriendo»", take: "la uno hecha", risk: "green" }],
                           offersSerial: 1 };
            fake.panelOpen = true;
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
            return null;
        }

        function button(label) {
            return find(panel, i => i.label === label && i.visible);
        }

        // Opened by voice over a fullscreen window, a Top-layer panel sits
        // unseen beneath it, asking for the keyboard.
        function test_shows_over_a_fullscreen_window() {
            verify(panel.useOverlayLayer);
        }

        function test_no_offer_pills() {
            verify(!find(panel, i => typeof i.label === "string" && i.label.indexOf("1 · ") === 0 && i.visible));
        }

        function test_a_listing_answer_opens_its_panel_with_a_focusable_button() {
            const open = button("Ver los 12");
            verify(open);
            verify(open.activeFocusOnTab);
            open.forceActiveFocus();
            keyClick(Qt.Key_Return);
            compare(fake.said, ["muéstralos todos"]);
        }

        function test_in_english_it_says_so() {
            fake.panel = Object.assign({}, fake.panel, { lang: "en" });
            wait(20);
            verify(button("See all 12"));
        }

        function test_no_button_once_another_listing_replaced_it() {
            fake.listing = F.mail();
            wait(20);
            verify(!button("Ver los 23"));
            verify(!button("Ver los 12"));
        }

        function test_no_button_for_an_answer_without_a_listing() {
            fake.panel = { intent: "ask_general", question: "q", answer: "a", lang: "es", listing: 0 };
            wait(20);
            verify(!button("Ver los 12"));
        }
    }
}
