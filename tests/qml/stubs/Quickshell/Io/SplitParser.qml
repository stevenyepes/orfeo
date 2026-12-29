import QtQuick
// Stands in for Quickshell.Io's SplitParser: holds the line handler; tests call read() themselves.
QtObject {
    signal read(string line)
}
