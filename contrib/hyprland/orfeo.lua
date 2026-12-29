-- Orfeo push-to-talk binds (D-051) for Hyprland's Lua config (0.57+).
-- Load with:  ln -s <this checkout>/contrib/hyprland/orfeo.lua ~/.config/hypr/lua/orfeo.lua
-- and then require("lua.orfeo") in hyprland.lua. For hyprland.conf use orfeo.conf.
--
-- Hold F13 to give a command, SHIFT+F13 to dictate; let go to finish. Double-tap
-- SHIFT+F13 to keep dictating hands free (latched dictation, D-064) until a tap of
-- either, "fin del dictado" or a pause. F13 is a key no application uses, so it is a
-- dedicated push-to-talk key (e.g. KC_F13 on a QMK board).
-- Binds match the key code (191), not the name: the stock xkb keymap calls F13
-- XF86Tools. Code 179 is XF86Tools too: a Solaar rule pressing XF86_Tools (a mouse
-- button as push-to-talk, contrib/solaar/) lands there, because Solaar takes the first
-- key code with that keysym. It is a command trigger only.
--
-- Each bind writes one request to the daemon's socket with socat: the Python CLI starts
-- too slowly for a key press. The daemon answers at once and carries on in the
-- background, so nothing here waits for transcription.

local KEY = "code:191"
local SOLAAR_KEY = "code:179"

local function send(request)
    return hl.dsp.exec_cmd(
        "printf '%s\\n' '" .. request .. "' | socat - UNIX-CONNECT:\"$XDG_RUNTIME_DIR/orfeo/orfeo.sock\""
    )
end

hl.bind(KEY, send('{"cmd":"ptt_down","mode":"command"}'),
    { description = "Orfeo: hold to give a command" })
hl.bind(SOLAAR_KEY, send('{"cmd":"ptt_down","mode":"command"}'),
    { description = "Orfeo: hold to give a command (mouse button via Solaar)" })
hl.bind("SHIFT + " .. KEY, send('{"cmd":"ptt_down","mode":"dictation"}'),
    { description = "Orfeo: hold to dictate" })

-- One release bind for both, whatever modifiers are still held: SHIFT may be let go
-- before the key, and a release bind with SHIFT would then never fire.
hl.bind(KEY, send('{"cmd":"ptt_up"}'), { release = true, ignore_mods = true })
hl.bind(SOLAAR_KEY, send('{"cmd":"ptt_up"}'), { release = true, ignore_mods = true })

-- The quick bar (D-215): `orfeo app --bar` opens it, the running app's at once (one
-- instance, over D-Bus), or `gapplication action dev.orfeo.App bar` while the app runs.
-- It is an undecorated GTK window titled "Orfeo Bar" in every language: this rule
-- floats it, centres it, keeps it on every workspace and dims what is behind it.
hl.window_rule({
    name = "orfeo-quick-bar",
    match = { class = "^(dev\\.orfeo\\.App)$", title = "^(Orfeo Bar)$" },
    float = true,
    center = true,
    pin = true,
    dim_around = true,
    border_size = 0,
})

-- Super+Space for it, if nothing else holds that key (`orfeo` on PATH, e.g. through
-- `uv tool install`): uncomment.
-- hl.bind("SUPER + space", hl.dsp.exec_cmd("gapplication action dev.orfeo.App bar || orfeo app --bar"),
--     { description = "Orfeo: quick bar" })

-- Controls on screen (D-220): Orfeo reads an app's accessibility tree, and most apps
-- (Firefox and Zen, Qt) join the accessibility bus only when it says it is enabled as
-- they start. Set at runtime, the switch is lost at the next login, so it is set at
-- every one, before the apps a session opens.
hl.on("hyprland.start", function()
    hl.exec_cmd("busctl --user set-property org.a11y.Bus /org/a11y/bus org.a11y.Status IsEnabled b true")
end)
