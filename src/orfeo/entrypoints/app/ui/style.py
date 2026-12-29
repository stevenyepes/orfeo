"""The app's look (D-218): one stylesheet for the shell, every page and the quick bar.

Every colour comes from libadwaita's named colours (`--window-bg-color`,
`--accent-bg-color`, `--success-color`, …), mixed with `color-mix()`, so the app follows
whatever the desktop themes GTK with (a matugen palette from the wallpaper, stock
Adwaita dark or light) and carries no colour of its own.

Tokens, as CSS custom properties on `:root`:

* spacing `--o-space-1` … `--o-space-6`: 4, 8, 12, 16, 24, 32 px (`SPACE` here, for a
  box's `spacing` and a widget's margins);
* radii `--o-radius-sm` 6 px (argv, keycaps), `--o-radius-md` 10 px (rows, sidebar
  pills, icon wells), `--o-radius-lg` 14 px (cards, tiles, the content panel),
  `--o-radius-pill` (buttons, chips, the composer);
* type, relative to the desktop's font so its size setting holds: `--o-text-meta`
  (times, chips), `--o-text-small` (secondary lines), `--o-text-title` (a card's
  value), `--o-text-display` (the greeting); body is the desktop's own size;
* surfaces, per scheme: `--o-base` (behind the sidebar), `--o-panel` (the raised content
  panel), `--o-card` (a card on the panel), `--o-hover`, `--o-pressed`, `--o-tonal`
  (an accent-tinted surface: the user's bubble, a selected row), `--o-hairline` (every
  border: 1 px, no shadows), `--o-muted` (secondary text, ≥ 4.5:1 on each surface),
  `--o-focus` (the keyboard focus ring);
* states: `--o-good`, `--o-warn`, `--o-bad` (libadwaita's success, warning and error
  colours), `--o-off` (neither).

Components: `.panel`, `.card-o` (a hairline card), `.tile` (with `.tile-icon`,
`.tile-title`, `.tile-value`, `.tile-detail` and a `.dot`), `.badge` (risk
`.risk-green` / `.risk-yellow` / `.risk-red`, trust `.trust-local` / `.trust-lan` /
`.trust-cloud`, `.badge-neutral`, `.badge-accent`), buttons `.btn-primary`,
`.btn-tonal`, `.btn-ghost`, `.btn-danger` (pills) and `.btn-round` (an icon in a
circle), `.rows` (a Linear-style list), `.section-label`, `.empty-state`, `.banner-o`,
`.keycap`, `.mono`, `.muted`, and for every page (D-219) `.page-title`, a card's
`.card-head` / `.card-title` / `.card-section`, `.segmented` (a pill segmented control),
`.chip-row`, `.empty-title`; and the shell's, the chat's and the quick bar's own.
libadwaita's `.card`, `.boxed-list` and toasts are restyled to the same hairlines and
radii, so a page built from them takes the look as it is."""

from collections.abc import Callable, Sequence

from orfeo.entrypoints.app.ui.gtk import Adw, Gdk, Gtk

SPACE = (0, 4, 8, 12, 16, 24, 32)
"""The spacing scale in px, by step: `SPACE[2]` is `--o-space-2`."""
WIDEST = 1120
"""A page's widest, in px: past it the page stops growing and centres (D-219)."""
TWO_COLUMNS = 820
"""Below this width of the page, in px, its two columns stack (D-219)."""

TOKENS = """
:root {
  --o-space-1: 4px; --o-space-2: 8px; --o-space-3: 12px;
  --o-space-4: 16px; --o-space-5: 24px; --o-space-6: 32px;
  --o-radius-sm: 6px; --o-radius-md: 10px; --o-radius-lg: 14px; --o-radius-pill: 999px;
  --o-text-meta: 0.8em; --o-text-small: 0.9em; --o-text-title: 1.15em;
  --o-text-display: 1.9em;
  --o-good: var(--success-color); --o-warn: var(--warning-color);
  --o-bad: var(--error-color);
  --o-primary: color-mix(in oklab, var(--accent-bg-color) 78%,
    oklab(from var(--accent-fg-color) calc(1 - l) 0 0));
}
"""

DARK = """
:root {
  --o-base: color-mix(in srgb, var(--window-bg-color) 76%, black);
  --o-panel: var(--window-bg-color);
  --o-card: color-mix(in srgb, var(--window-fg-color) 4%, var(--window-bg-color));
  --o-hover: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
  --o-pressed: color-mix(in srgb, var(--window-fg-color) 10%, transparent);
  --o-tonal: color-mix(in srgb, var(--accent-bg-color) 20%, var(--window-bg-color));
  --o-hairline: color-mix(in srgb, var(--window-fg-color) 10%, transparent);
  --o-muted: color-mix(in srgb, var(--window-fg-color) 66%, transparent);
  --o-off: color-mix(in srgb, var(--window-fg-color) 45%, transparent);
  --o-focus: color-mix(in srgb, var(--accent-color) 60%, transparent);
  --o-good-ink: color-mix(in srgb, var(--success-color) 85%, white);
  --o-warn-ink: color-mix(in srgb, var(--warning-color) 85%, white);
  --o-bad-ink: color-mix(in srgb, var(--error-color) 80%, white);
  --o-accent-ink: color-mix(in srgb, var(--accent-color) 85%, white);
}
"""

LIGHT = """
:root {
  --o-base: color-mix(in srgb, var(--window-bg-color) 93%, black);
  --o-panel: var(--view-bg-color);
  --o-card: var(--window-bg-color);
  --o-hover: color-mix(in srgb, var(--window-fg-color) 5%, transparent);
  --o-pressed: color-mix(in srgb, var(--window-fg-color) 9%, transparent);
  --o-tonal: color-mix(in srgb, var(--accent-bg-color) 13%, var(--view-bg-color));
  --o-hairline: color-mix(in srgb, var(--window-fg-color) 13%, transparent);
  --o-muted: color-mix(in srgb, var(--window-fg-color) 80%, transparent);
  --o-off: color-mix(in srgb, var(--window-fg-color) 55%, transparent);
  --o-focus: color-mix(in srgb, var(--accent-color) 55%, transparent);
  --o-good-ink: color-mix(in srgb, var(--success-color) 78%, black);
  --o-warn-ink: color-mix(in srgb, var(--warning-color) 78%, black);
  --o-bad-ink: color-mix(in srgb, var(--error-color) 80%, black);
  --o-accent-ink: color-mix(in srgb, var(--accent-color) 82%, black);
}
"""

CSS = """
/* --- text ------------------------------------------------------------------- */
.muted, .dim-label, .dimmed { color: var(--o-muted); opacity: 1; }
.meta { font-size: var(--o-text-meta); color: var(--o-muted); font-feature-settings: "tnum"; }
.small { font-size: var(--o-text-small); }
.mono { font-family: "Adwaita Mono", monospace; font-size: var(--o-text-small); }
.section-label {
  font-size: var(--o-text-meta); font-weight: 700; letter-spacing: 0.08em;
  text-transform: uppercase; color: var(--o-muted);
}
.display { font-size: var(--o-text-display); font-weight: 800; letter-spacing: -0.01em; }
.problem { color: var(--o-bad); }

/* --- surfaces --------------------------------------------------------------- */
.panel { background: var(--o-panel); }
.card-o, .tile {
  background: var(--o-card); border-radius: var(--o-radius-lg);
  box-shadow: 0 0 0 1px var(--o-hairline);
}
.card, .boxed-list, .boxed-list-separate > row {
  border-radius: var(--o-radius-lg); box-shadow: 0 0 0 1px var(--o-hairline);
}
.boxed-list > row:first-child { border-top-left-radius: var(--o-radius-lg);
  border-top-right-radius: var(--o-radius-lg); }
.boxed-list > row:last-child { border-bottom-left-radius: var(--o-radius-lg);
  border-bottom-right-radius: var(--o-radius-lg); }
.boxed-list > row { border-color: var(--o-hairline); }
.banner-o {
  background: color-mix(in srgb, var(--accent-bg-color) 14%, var(--o-panel));
  border-radius: var(--o-radius-lg);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent-bg-color) 40%, transparent);
  padding: var(--o-space-3) var(--o-space-4);
}
.banner-o .banner-icon {
  background: var(--o-primary); color: var(--accent-fg-color);
  border-radius: var(--o-radius-md); min-width: 32px; min-height: 32px;
}
.empty-state { color: var(--o-muted); padding: var(--o-space-4) var(--o-space-3); }
.empty-state image { color: var(--o-off); }

/* --- pages (D-219) ------------------------------------------------------------ */
.page-title { font-size: 1.45em; font-weight: 800; letter-spacing: -0.01em; }
.card-o.padded { padding: var(--o-space-4); }
.card-head { min-height: 34px; }
.card-title { font-weight: 700; }
.card-section { padding-top: var(--o-space-2); }
.card-o .rows > row { padding: 0 var(--o-space-2); }
.empty-title { color: var(--window-fg-color); font-weight: 700; }
.segmented {
  background: var(--o-hover); border-radius: var(--o-radius-pill); padding: 3px;
  box-shadow: 0 0 0 1px var(--o-hairline);
}
.segmented > button {
  border-radius: var(--o-radius-pill); background: transparent; box-shadow: none;
  min-height: 30px; padding: 0 14px; font-weight: 600; color: var(--o-muted);
}
.segmented > button:hover { background: var(--o-hover); color: var(--window-fg-color); }
.segmented > button:checked { background: var(--o-tonal); color: var(--window-fg-color); }
.segmented > button:focus-visible { outline: 2px solid var(--o-focus); outline-offset: 1px; }
.badge-today {
  background: color-mix(in srgb, var(--accent-color) 14%, transparent);
  color: var(--o-accent-ink);
}
.composer.composer-plain { padding: 2px 4px 2px 14px; }
.rows > row:selected { background: var(--o-tonal); color: var(--window-fg-color); }
.rows > row:selected:not(:last-child) { box-shadow: none; }
.rows > row:focus-visible { outline: 2px solid var(--o-focus); outline-offset: -2px; }
.rows > row.static:hover { background: transparent; }
.rows > row.static:hover:not(:last-child) { box-shadow: inset 0 -1px var(--o-hairline); }
.rows > row.problem-row { color: var(--o-bad); }
.argv.block { padding: var(--o-space-2) var(--o-space-3); }

/* --- the list of rows (Linear) ---------------------------------------------- */
.rows { background: transparent; }
.rows > row {
  background: transparent; border-radius: var(--o-radius-md);
  padding: 0 var(--o-space-1); min-height: 44px;
}
.rows > row:hover { background: var(--o-hover); }
.rows > row:active { background: var(--o-pressed); }
.rows > row:not(:last-child) { box-shadow: inset 0 -1px var(--o-hairline); }
.rows > row:hover:not(:last-child) { box-shadow: none; }

/* --- tiles and dots --------------------------------------------------------- */
.tile { padding: var(--o-space-4); }
.tile-icon {
  background: var(--o-tonal); color: var(--accent-color);
  border-radius: var(--o-radius-md); min-width: 34px; min-height: 34px;
}
.tile-title { font-size: var(--o-text-small); color: var(--o-muted); }
.tile-value { font-size: var(--o-text-title); font-weight: 700; }
.tile-detail { font-size: var(--o-text-meta); color: var(--o-muted); }
.dot { min-width: 8px; min-height: 8px; border-radius: var(--o-radius-pill);
  background: var(--o-off); }
.dot.good {
  background: var(--o-good);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--o-good) 22%, transparent);
}
.dot.warn {
  background: var(--o-warn);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--o-warn) 22%, transparent);
}
.dot.bad {
  background: var(--o-bad);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--o-bad) 22%, transparent);
}

/* --- chips and badges ------------------------------------------------------- */
.badge, .trust-badge, .risk-chip, .inbox-badge {
  border-radius: var(--o-radius-pill); padding: 1px 8px; min-height: 18px;
  font-size: var(--o-text-meta); font-weight: 600;
}
.badge-neutral { background: var(--o-hover); color: var(--o-muted); }
.badge-warn {
  background: color-mix(in srgb, var(--o-warn) 16%, transparent);
  color: var(--o-warn-ink);
}
.badge-accent, .inbox-badge {
  background: var(--o-primary); color: var(--accent-fg-color);
  padding: 0 7px; min-width: 6px;
}
.trust-local, .risk-green {
  background: color-mix(in srgb, var(--o-good) 14%, transparent); color: var(--o-good-ink);
}
.trust-lan {
  background: color-mix(in srgb, var(--accent-color) 14%, transparent);
  color: var(--o-accent-ink);
}
.trust-cloud, .risk-yellow {
  background: color-mix(in srgb, var(--o-warn) 16%, transparent); color: var(--o-warn-ink);
}
.risk-red {
  background: color-mix(in srgb, var(--o-bad) 14%, transparent); color: var(--o-bad-ink);
}
.risk-none { background: var(--o-hover); }
.chip {
  border-radius: var(--o-radius-pill); padding: 0 0 0 10px; background: var(--o-hover);
  box-shadow: 0 0 0 1px var(--o-hairline);
}
button.trust-card {
  padding: var(--o-space-3); border-radius: var(--o-radius-md); font-weight: 400;
  background: var(--o-hover); box-shadow: 0 0 0 1px var(--o-hairline);
}
button.trust-card:hover { background: var(--o-pressed); }
button.trust-card:checked {
  background: var(--o-tonal);
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent-color) 60%, transparent);
}
button.trust-card:focus-visible { outline: 2px solid var(--o-focus); outline-offset: 2px; }
.keycap {
  font-size: var(--o-text-meta); font-weight: 600; color: var(--o-muted);
  background: var(--o-hover); border-radius: var(--o-radius-sm);
  box-shadow: inset 0 -1px var(--o-hairline), 0 0 0 1px var(--o-hairline);
  padding: 1px 6px; min-width: 10px;
}

/* --- buttons ---------------------------------------------------------------- */
button.btn-primary, button.btn-tonal, button.btn-ghost, button.btn-danger {
  border-radius: var(--o-radius-pill); padding: 6px 16px; min-height: 24px;
  font-weight: 600; box-shadow: none;
}
button.btn-large { padding: 10px 22px; min-height: 28px; }
button.btn-primary { background: var(--o-primary); color: var(--accent-fg-color); }
button.btn-primary:hover {
  background: color-mix(in srgb, var(--o-primary) 90%, var(--accent-fg-color));
}
button.btn-primary:active {
  background: color-mix(in srgb, var(--o-primary) 82%, var(--accent-fg-color));
}
button.btn-tonal { background: var(--o-tonal); color: var(--window-fg-color); }
button.btn-tonal:hover {
  background: color-mix(in srgb, var(--accent-bg-color) 28%, var(--o-panel));
}
button.btn-tonal:active {
  background: color-mix(in srgb, var(--accent-bg-color) 36%, var(--o-panel));
}
button.btn-ghost { background: transparent; color: var(--window-fg-color); }
button.btn-ghost:hover { background: var(--o-hover); }
button.btn-ghost:active, button.btn-ghost:checked { background: var(--o-pressed); }
button.btn-danger { background: var(--destructive-bg-color); color: var(--destructive-fg-color); }
button.btn-danger:hover {
  background: color-mix(in srgb, var(--destructive-bg-color) 88%, var(--destructive-fg-color));
}
button.btn-round {
  border-radius: var(--o-radius-pill); min-width: 36px; min-height: 36px; padding: 0;
  box-shadow: none;
}
button.btn-icon {
  border-radius: var(--o-radius-pill); min-width: 32px; min-height: 32px; padding: 0;
  background: transparent; color: var(--o-muted); box-shadow: none;
}
button.btn-icon:hover { background: var(--o-hover); color: var(--window-fg-color); }
menubutton.icon-menu > button {
  border-radius: var(--o-radius-pill); min-width: 32px; min-height: 32px; padding: 0;
  background: transparent; color: var(--o-muted); box-shadow: none;
}
menubutton.icon-menu > button:hover, menubutton.icon-menu > button:checked {
  background: var(--o-hover); color: var(--window-fg-color);
}
menubutton.icon-menu > button:focus-visible {
  outline: 2px solid var(--o-focus); outline-offset: 2px;
}
button.btn-primary:disabled, button.btn-danger:disabled { opacity: 0.5; }
button.btn-tonal:disabled { background: var(--o-hover); color: var(--o-muted); }
button.btn-primary:focus-visible, button.btn-tonal:focus-visible,
button.btn-ghost:focus-visible, button.btn-danger:focus-visible,
button.btn-round:focus-visible, button.btn-icon:focus-visible {
  outline: 2px solid var(--o-focus); outline-offset: 2px;
}

/* --- toasts ----------------------------------------------------------------- */
toast {
  border-radius: var(--o-radius-pill); background: var(--popover-bg-color);
  color: var(--popover-fg-color); box-shadow: 0 0 0 1px var(--o-hairline);
}

/* --- the shell (Arc) -------------------------------------------------------- */
window.orfeo-shell, window.orfeo-shell .sidebar-pane { background: var(--o-base); }
window.orfeo-shell .sidebar-pane { box-shadow: none; border: none; }
window.orfeo-shell headerbar.flat { background: transparent; box-shadow: none; }
window.orfeo-shell .content-pane { background: transparent; }
.shell-panel {
  background: var(--o-panel); border-radius: var(--o-radius-lg);
  box-shadow: 0 0 0 1px var(--o-hairline);
  margin: var(--o-space-2) var(--o-space-2) var(--o-space-2) 0;
}
.shell-panel actionbar > revealer > box {
  background: transparent; box-shadow: inset 0 1px var(--o-hairline);
}
.brand {
  background: var(--o-primary); color: var(--accent-fg-color);
  border-radius: var(--o-radius-md); min-width: 26px; min-height: 26px;
}
.brand-name { font-weight: 800; letter-spacing: -0.01em; }
.nav { background: transparent; padding: 0 var(--o-space-2); }
.nav > row {
  border-radius: var(--o-radius-md); min-height: 34px; margin: 1px 0;
  padding: 0 var(--o-space-3); color: var(--o-muted);
}
.nav > row:hover { background: var(--o-hover); color: var(--window-fg-color); }
.nav > row:selected { background: var(--o-tonal); color: var(--window-fg-color); }
.nav > row:selected image { color: var(--accent-color); }
.nav > row.nav-heading { min-height: 0; padding-top: var(--o-space-4); }
.nav > row.nav-heading:hover { background: transparent; }
.nav .soon { opacity: 0.55; }
.foot { padding: var(--o-space-3) var(--o-space-3) var(--o-space-3) var(--o-space-3); }
.foot-status { font-size: var(--o-text-small); color: var(--o-muted); }
.profile-pill {
  border-radius: var(--o-radius-pill); background: var(--o-hover);
  box-shadow: 0 0 0 1px var(--o-hairline);
}
.profile-pill > button {
  border-radius: var(--o-radius-pill); background: transparent;
  min-height: 32px; font-weight: 600;
}
.profile-pill > button:hover { background: var(--o-hover); }

/* --- Inicio ----------------------------------------------------------------- */
flowbox.grid > flowboxchild { padding: 0; background: transparent; }
.column { padding: var(--o-space-4); }
.column-head { min-height: 32px; }
checkbutton.round check { border-radius: var(--o-radius-pill); }
.said-time { font-size: var(--o-text-meta); color: var(--o-muted);
  font-feature-settings: "tnum"; min-width: 40px; }

/* --- the chat --------------------------------------------------------------- */
.thread { padding: var(--o-space-4) var(--o-space-5); }
.day-divider { margin: var(--o-space-2) 0; }
.bubble-user {
  background: var(--o-tonal); color: var(--window-fg-color);
  border-radius: 16px 16px 4px 16px; padding: 8px 14px;
}
.bubble {
  background: var(--o-card); border-radius: 4px 16px 16px 16px;
  box-shadow: 0 0 0 1px var(--o-hairline); padding: 10px 14px;
}
.action-row { padding: 2px 0; }
.state-icon {
  border-radius: var(--o-radius-pill); min-width: 22px; min-height: 22px;
  background: color-mix(in srgb, var(--o-good) 16%, transparent); color: var(--o-good);
}
.state-icon.neutral { background: var(--o-hover); color: var(--o-muted); }
.argv {
  font-family: "Adwaita Mono", monospace; font-size: var(--o-text-small);
  background: color-mix(in srgb, var(--window-fg-color) 6%, transparent);
  border-radius: var(--o-radius-sm); padding: 6px 10px;
}
.turn-card {
  background: var(--o-card); border-radius: var(--o-radius-lg);
  box-shadow: 0 0 0 1px var(--o-hairline); padding: var(--o-space-3) var(--o-space-4);
}
.question-card {
  background: color-mix(in srgb, var(--o-bad) 6%, var(--o-card));
  box-shadow: 0 0 0 1px color-mix(in srgb, var(--o-bad) 55%, transparent);
}
.question-card .question-icon { color: var(--o-bad); }
button.listing-row {
  border-radius: var(--o-radius-md); padding: 4px 6px; min-height: 32px; font-weight: 400;
}
.number {
  font-size: var(--o-text-meta); font-weight: 700; color: var(--o-muted);
  background: var(--o-hover); border-radius: var(--o-radius-sm);
  min-width: 20px; min-height: 20px;
}
button.link-chip {
  border-radius: var(--o-radius-pill); padding: 2px 10px; min-height: 28px;
  background: var(--o-hover); color: var(--o-accent-ink); font-size: var(--o-text-small);
  box-shadow: none;
}
button.link-chip:hover { background: var(--o-pressed); }
.composer {
  background: var(--o-card); border-radius: 22px; padding: 4px 4px 4px 6px;
  box-shadow: 0 0 0 1px var(--o-hairline);
}
.composer:focus-within {
  box-shadow: 0 0 0 1px var(--o-focus),
    0 0 0 3px color-mix(in srgb, var(--accent-color) 18%, transparent);
}
.composer button { font-weight: 500; }
.composer entry, .composer text {
  background: transparent; box-shadow: none; outline: none; min-height: 36px;
}
.ledger { background: transparent; border-left: 1px solid var(--o-hairline); }
.ledger-row { padding: var(--o-space-2) 0; border-bottom: 1px solid var(--o-hairline); }

/* --- the quick bar (Raycast / Linear) ---------------------------------------- */
window.quick-bar-window { background: transparent; }
.quick-bar {
  background: var(--o-panel); border-radius: 16px;
  box-shadow: 0 0 0 1px var(--o-hairline);
}
.quick-bar-entry, .quick-bar-entry text {
  font-size: 1.3em; min-height: 52px; background: transparent; box-shadow: none;
  outline: none; border-radius: 0;
}
.quick-bar-entry { padding: 0 var(--o-space-4); }
.quick-bar-entry image { color: var(--o-muted); }
.palette-body { padding: var(--o-space-2); border-top: 1px solid var(--o-hairline); }
button.palette-row {
  border-radius: var(--o-radius-md); padding: 8px 10px; min-height: 24px; font-weight: 400;
  background: transparent; box-shadow: none;
}
button.palette-row:hover { background: var(--o-hover); }
button.palette-row.selected { background: var(--o-tonal); }
.palette-match { padding: 8px 10px; }
.palette-footer {
  border-top: 1px solid var(--o-hairline); padding: 8px var(--o-space-4);
  background: color-mix(in srgb, var(--window-fg-color) 2%, transparent);
  border-radius: 0 0 16px 16px;
}
"""

_installed: list[Gtk.CssProvider] = []


def install() -> None:
    """The stylesheet, once per process (the shell and the quick bar each open first
    sometimes), its surfaces swapped as the desktop goes dark or light."""
    display = Gdk.Display.get_default()
    if display is None or _installed:
        return
    for sheet in (TOKENS, CSS):
        provider = Gtk.CssProvider()
        provider.load_from_string(sheet)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    scheme = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(
        display, scheme, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _installed.append(scheme)
    manager = Adw.StyleManager.get_default()
    manager.connect("notify::dark", _scheme_changed)
    _scheme_changed(manager)


def _scheme_changed(manager: Adw.StyleManager, _spec: object = None) -> None:
    for provider in _installed:
        provider.load_from_string(DARK if manager.get_dark() else LIGHT)


# --- small builders the pages share ----------------------------------------------


def classed[W: Gtk.Widget](widget: W, *css: str) -> W:
    for name in css:
        widget.add_css_class(name)
    return widget


def section_label(text: str) -> Gtk.Label:
    """A section's name, small, tracked and in capitals by CSS: the words stay as
    written for a screen reader."""
    return classed(Gtk.Label(label=text, xalign=0), "section-label")


def dot(tone: str | None) -> Gtk.Widget:
    """A state dot: `good`, `warn`, `bad`, or None for off. Never the only sign: the
    words beside it say the state."""
    widget = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    widget.add_css_class("dot")
    if tone is not None:
        widget.add_css_class(tone)
    return widget


def icon_well(icon: str, *css: str) -> Gtk.Widget:
    """An icon centred in a rounded square or circle (`tile-icon`, `brand`, …): the
    image itself, its well drawn by CSS around it."""
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_halign(Gtk.Align.START)
    image.set_valign(Gtk.Align.CENTER)
    return classed(image, *css)


def badge(text: str, *css: str) -> Gtk.Label:
    label = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    return classed(label, "badge", *css)


def keycap(key: str) -> Gtk.Label:
    return classed(Gtk.Label(label=key, valign=Gtk.Align.CENTER), "keycap")


def icon_button(icon: str, tip: str) -> Gtk.Button:
    """An icon-only ghost button, named for a screen reader by its tooltip."""
    button = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
    button.add_css_class("btn-icon")
    button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    return button


def pill(label: str, kind: str, icon: str | None = None) -> Gtk.Button:
    """A pill button: `primary`, `tonal`, `ghost` or `danger`."""
    button = Gtk.Button(valign=Gtk.Align.CENTER)
    if icon is None:
        button.set_label(label)
    else:
        button.set_child(Adw.ButtonContent(icon_name=icon, label=label))
    button.add_css_class(f"btn-{kind}")
    return button


def source_chip(text: str) -> Gtk.Label:
    """Where a value comes from ("De la app · conf.d/90-ui.toml"), as a muted chip."""
    return badge(text, "badge-neutral")


# --- what every page is built from (D-219) -----------------------------------------


def page(spacing: int = SPACE[5]) -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
    """A page's scrolled body, `WIDEST` at most and centred past it, as *Inicio*'s."""
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    for side in ("bottom", "start", "end"):
        body.set_property(f"margin-{side}", SPACE[6])
    body.set_margin_top(SPACE[4])
    clamp = Adw.Clamp(child=body, maximum_size=WIDEST, tightening_threshold=WIDEST)
    scrolled = Gtk.ScrolledWindow(child=clamp, vexpand=True)
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    return scrolled, body


def page_head(title: str, subtitle: str | None = None) -> tuple[Gtk.Box, Gtk.Box]:
    """A page's title and what it is for, and a box at its end for its controls."""
    head = Gtk.Box(spacing=SPACE[4])
    words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    words.set_valign(Gtk.Align.CENTER)
    words.append(classed(Gtk.Label(label=title, xalign=0, wrap=True), "page-title"))
    if subtitle:
        words.append(classed(Gtk.Label(label=subtitle, xalign=0, wrap=True), "muted"))
    head.append(words)
    end = Gtk.Box(spacing=SPACE[2], valign=Gtk.Align.CENTER)
    head.append(end)
    return head, end


def grid_add(flow: Gtk.FlowBox, widget: Gtk.Widget) -> None:
    """A card into a grid: its cell is not a stop for the keyboard, the card's own
    controls are."""
    flow.append(widget)
    cell = widget.get_parent()
    if cell is not None:
        cell.set_focusable(False)


def grid(most: int, least: int, spacing: int) -> Gtk.FlowBox:
    """A responsive grid of equal columns: up to `most`, `least` when narrow."""
    flow = Gtk.FlowBox(
        selection_mode=Gtk.SelectionMode.NONE,
        max_children_per_line=most,
        min_children_per_line=least,
        homogeneous=True,
    )
    flow.add_css_class("grid")
    flow.set_column_spacing(spacing)
    flow.set_row_spacing(spacing)
    flow.set_valign(Gtk.Align.START)
    return flow


def card(spacing: int = SPACE[2]) -> Gtk.Box:
    """A hairline card with its padding: the surface every page's content sits on."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    return classed(box, "card-o", "padded")


def card_head(title: str, icon: str | None = None) -> tuple[Gtk.Box, Gtk.Box]:
    """A card's header: its icon in a well, its title, and a box at its end."""
    head = classed(Gtk.Box(spacing=SPACE[3]), "card-head")
    if icon is not None:
        head.append(icon_well(icon, "tile-icon"))
    name = classed(Gtk.Label(label=title, xalign=0, wrap=True, hexpand=True), "card-title")
    name.set_valign(Gtk.Align.CENTER)
    head.append(name)
    end = Gtk.Box(spacing=SPACE[2], valign=Gtk.Align.CENTER)
    head.append(end)
    return head, end


def rows(*, pick: bool = False) -> Gtk.ListBox:
    """A Linear list: rows separated by hairlines, a hover, and a picked one tinted."""
    mode = Gtk.SelectionMode.SINGLE if pick else Gtk.SelectionMode.NONE
    return classed(Gtk.ListBox(selection_mode=mode), "rows")


def still_row(child: Gtk.Widget) -> Gtk.ListBoxRow:
    """A row that is read, not picked: no hover, no focus."""
    row = Gtk.ListBoxRow(child=child, selectable=False, activatable=False, focusable=False)
    return classed(row, "static")


def empty_state(icon: str, title: str, body: str | None = None) -> Gtk.Box:
    """Nothing to show, said calmly: an icon, a line, and what would show here."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE[2])
    box.add_css_class("empty-state")
    box.set_valign(Gtk.Align.CENTER)
    box.set_halign(Gtk.Align.CENTER)
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_pixel_size(32)
    image.set_margin_bottom(SPACE[1])
    box.append(image)
    box.append(
        classed(Gtk.Label(label=title, wrap=True, justify=Gtk.Justification.CENTER), "empty-title")
    )
    if body:
        said = Gtk.Label(label=body, wrap=True, justify=Gtk.Justification.CENTER)
        said.set_max_width_chars(48)
        box.append(classed(said, "small"))
    return box


def banner(icon: str, title: str, body: str | None = None) -> tuple[Gtk.Box, Gtk.Box]:
    """An accented notice (`banner-o`), and a box at its end for its actions."""
    box = classed(Gtk.Box(spacing=SPACE[3]), "banner-o")
    box.append(icon_well(icon, "banner-icon"))
    words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, spacing=2)
    words.set_valign(Gtk.Align.CENTER)
    words.append(classed(Gtk.Label(label=title, xalign=0, wrap=True), "heading"))
    if body:
        words.append(classed(Gtk.Label(label=body, xalign=0, wrap=True), "small", "muted"))
    box.append(words)
    end = Gtk.Box(spacing=SPACE[2], valign=Gtk.Align.CENTER)
    box.append(end)
    return box, end


def composer(placeholder: str, icon: str, tip: str) -> tuple[Gtk.Box, Gtk.Entry, Gtk.Button]:
    """A pill field like the chat's: the line, and a round button that sends it."""
    box = classed(Gtk.Box(spacing=SPACE[1]), "composer", "composer-plain")
    entry = Gtk.Entry(hexpand=True, placeholder_text=placeholder)
    box.append(entry)
    button = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
    button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    box.append(classed(button, "btn-round", "btn-primary"))
    return box, entry, button


class Segmented:
    """A pill segmented control: one of a few choices, each a toggle; `picked` hears a
    choice the user made, never one set from here."""

    def __init__(self, picked: Callable[[str], None]) -> None:
        self._picked: Callable[[str], None] = picked
        self._toggles: dict[str, Gtk.ToggleButton] = {}
        self._quiet: bool = False
        self.active: str | None = None
        """The choice checked now."""
        self.root: Gtk.Box = classed(Gtk.Box(halign=Gtk.Align.START), "segmented")
        self.root.set_valign(Gtk.Align.CENTER)

    def show(self, choices: Sequence[tuple[str, str]], active: str) -> None:
        """The choices (name, label), drawn again only if they changed, and `active`
        checked."""
        if [(name, t.get_label()) for name, t in self._toggles.items()] != list(choices):
            while (child := self.root.get_first_child()) is not None:
                self.root.remove(child)
            self._toggles = {}
            first: Gtk.ToggleButton | None = None
            for name, label in choices:
                toggle = Gtk.ToggleButton(label=label)
                if first is None:
                    first = toggle
                else:
                    toggle.set_group(first)
                toggle.connect("toggled", self._toggled, name)
                self._toggles[name] = toggle
                self.root.append(toggle)
        self._quiet = True
        try:
            if (toggle := self._toggles.get(active)) is not None:
                toggle.set_active(True)
                self.active = active
        finally:
            self._quiet = False

    def _toggled(self, toggle: Gtk.ToggleButton, name: str) -> None:
        if toggle.get_active():
            self.active = name
            if not self._quiet:
                self._picked(name)


def two_columns(
    main: Gtk.Widget, side: Gtk.Widget, side_width: int
) -> tuple[Gtk.Box, Adw.Breakpoint]:
    """`main` and, beside it, `side` `side_width` px wide; the breakpoint that stacks
    them, for the page's `responsive` root."""
    box = Gtk.Box(spacing=SPACE[4])
    main.set_hexpand(True)
    # Clamped, or a box would hand it its natural width (a wrapped line unwrapped) first.
    held = Adw.Clamp(child=side, maximum_size=side_width, tightening_threshold=side_width)
    held.set_size_request(side_width, -1)
    held.set_hexpand(False)
    box.append(main)
    box.append(held)
    narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {TWO_COLUMNS}px"))
    narrow.add_setter(box, "orientation", Gtk.Orientation.VERTICAL)
    narrow.add_setter(held, "maximum-size", WIDEST)
    return box, narrow


def responsive(page_root: Gtk.Widget, *breakpoints: Adw.Breakpoint) -> Adw.BreakpointBin:
    """A page whose layout follows its own width. The page's scrolled window goes inside:
    a breakpoint bin clips what is taller than itself."""
    bin_ = Adw.BreakpointBin(child=page_root)
    bin_.set_size_request(320, 240)
    for point in breakpoints:
        bin_.add_breakpoint(point)
    return bin_
