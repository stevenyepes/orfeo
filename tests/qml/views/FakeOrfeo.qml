import QtQuick
// The daemon as the list panel reads it: records each phrase said, each to-do added and each typed one undone.
QtObject {
    property var listing: null
    property int listingFocus: 0
    property var listingDone: null
    property bool listPanelOpen: false
    property var said: []
    property var added: []
    property string addReply: ""
    property int undone: 0
    function addTodo(title, done) { added = added.concat([title]); done(addReply); return true; }
    function undoTyped() { undone += 1; return true; }
    function intentPhrase(id, lang) {
        if (id === "undo")
            return lang === "en" ? "undo" : "deshaz";
        if (id === "todo_add")
            return lang === "en" ? "remind me to <title> today" : "recuérdame <title> hoy";
        return "";
    }
    function sayListed(p) { said = said.concat([p]); return true; }
    function closeListPanel() { listPanelOpen = false; }
}
