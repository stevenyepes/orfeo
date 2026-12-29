import QtQuick
// Stands in for OrfeoClient: records each request in 'sent' and answers with 'reply' when set.
Item {
    property string socket: ""
    property bool linked: true
    property bool subscribed: true
    property bool uiAccepted: true
    property var sent: []
    property var reply: null
    signal event(var message)
    signal requestsUp
    signal eventsUp
    signal eventsDown
    function request(message, callback) { sent = sent.concat([message]); if (reply && callback) callback(reply); }
}
