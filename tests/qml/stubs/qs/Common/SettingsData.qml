pragma Singleton
import QtQuick
// Stands in for DMS's SettingsData: no screens filtered for the OSD, and where plugin
// settings would be, never read.
QtObject {
    readonly property string pluginSettingsPath: "/nonexistent/dms/plugin_settings.json"
    function getFilteredScreens(k) { return []; }
}
