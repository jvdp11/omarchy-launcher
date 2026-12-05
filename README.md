![Launcher for Omarchy](assets/readme-banner.svg)

[Install](#install) · [Keyboard shortcuts](#the-keys) · [Search sources](#what-it-finds) · [Settings](#settings) · [Privacy](#privacy)

**One search for your Omarchy desktop.** Open apps and projects, find files and
commands, pull up clipboard history, or run your own scripts. Launcher lives
inside the Omarchy Quattro shell and follows your current theme.

![Launcher home with favourites, recent picks, selected row, and clickable actions](preview.png)

*The Launcher home page with example favourites and recent results.*

## Features

- Apps, Omarchy commands, projects, windows, recent files and themes in one search
- Calculator, unit and currency conversion, world clock
- Clipboard history, emoji, snippets, quicklinks, 1Password
- Audio devices, Bluetooth, Wi-Fi, machine info (`ip`, `disk`, `battery`, `uptime`)
- Your own script commands, and *Ask Claude* in a window of its own
- Learns from what you pick; favourites and aliases
- Clickable action hints, quiet search feedback, and a keyboard-friendly Settings overview

## Requirements

Requires Omarchy Quattro (including Hyprland and Quickshell) and Python 3.10+
with no pip dependencies. These optional tools enable additional features:

| Tool | Enables |
|---|---|
| `fd` | file search (`/` and *Search files*) |
| `gio` (GLib) | opening and revealing Linux filenames that are not valid UTF-8 |
| `wl-copy`, `wl-paste` (wl-clipboard) | copying and pasting; `{clipboard}` in snippets needs wl-clipboard 2.3+ |
| `timeout` (GNU coreutils, included on Omarchy) | expiring sensitive copies and classified `{clipboard}` reads |
| `wtype` | pasting into the window you came from (snippets, clipboard, emoji) |
| `qalc` (`libqalculate`) and `bwrap` (`bubblewrap`) | sandboxed units, currencies, dates and time zones; plain sums work without either |
| `op` | 1Password (`1p`); needs the 1Password app and CLI integration |
| `claude` | *Ask Claude*; needs a signed-in Claude Code |
| `nmcli` | Wi-Fi and network connections |
| `bluetoothctl` | Bluetooth devices |
| `pactl` | audio devices |
| `az` | Azure subscriptions (`az`), only with an Azure profile in `~/.azure` |

## Install

```bash
omarchy plugin add https://github.com/jvdp11/omarchy-launcher --enable
```

Then give it a key in `~/.config/hypr/bindings.lua`:

```lua
o.bind("ALT + SPACE", "Launcher", "omarchy-shell shell toggle jvdp.launcher")
```

Hyprland tiles new windows, so the Ask Claude window needs a float rule; see
[Ask Claude](#highlights) below.

## The keys

| Key | Does |
|---|---|
| *type* | search |
| `Home` / `End` · `←` / `→` | move the caret within the search text; hold `Shift` to select |
| `↑` `↓` · `PgUp/PgDn` | move |
| `Ctrl+N` `Ctrl+P` · `Ctrl+J` (down) | move too, but only where the selected result has no action on that key (see below) |
| `Enter` | the main action (shown bottom right; also clickable) |
| `Tab` or `Ctrl+K` | every action for the result, with its shortcut |
| `Ctrl+P` | favourite / unfavourite (so it moves up only on results that cannot be favourited) |
| `Ctrl+L` | alias: type it exactly and that result comes first |
| `Ctrl+,` | open Settings, also available from the gear beside the search field |
| `Esc` | one step back, and finally close |

A key that a result's own action uses wins over moving. `Ctrl+P` is
*favourite* on most results, `Ctrl+N` is *New project in this space…* on a
herdr space, and `Ctrl+J` is *Review next meeting* on the agenda page. `Tab`
lists the shortcuts of the selected result; `↑` `↓` always move.

![Launcher’s light-theme Actions popup showing editor, folder, and copy shortcuts for an example project](assets/actions.png)

It opens on your **favourites**, **recent picks**, and a few **suggestions**
from your dock. What you pick moves up for similar searches. Recent entries
resolve against their current source; removed or disabled results are skipped.

Results appear as soon as they're ready. During a quick update, the previous
rows and footer hints stay in place but can't be activated. Only slower
searches show a small progress indicator beside the search box.

## What it finds

Just type. These are searched together:

- **Apps**, including their own actions (*New Private Window*)
- **Omarchy commands**: every row of the Omarchy menu, from *Lock* to *Install › Font*
- **Your other plugins**, when installed: see [Optional integrations](#optional-integrations)
- **Projects** (folders matching your [project globs](#your-folder-layout)), **herdr spaces** and **open windows**
- **Sums** and **conversions**: `2*(3+4)`, `5 ft to cm`, `100 usd to eur`, `today + 3 weeks`
- **World clock**: `time in tokyo`, `nyc time`, `15:00 in tokyo`, `3pm london in tokyo`
- **Recent files**, **themes**, **audio devices**, **Bluetooth**, **Wi-Fi networks**
- **This machine**: `ip` (each address, Tailscale's too), `disk` (free space), `battery`, `uptime`; Enter copies the value
- **Quicklinks** with an argument: `gh owner/repo`, `aur foo`, `yt lofi` (all defaults are listed [below](#quicklinks))
- **Snippets**, pasted where you were typing
- **Your manual**: the sections of `~/.dotfiles/README.md`, or whichever Markdown files you name

Under every search: *Search the web*, *Ask Claude* and *Search files*.

### Prefixes

Start with a prefix to search just one thing:

| Prefix | Searches |
|---|---|
| `/` | files and folders (with `fd`) |
| `=` | calculator |
| `tz` | world clock |
| `cb` | clipboard history — Enter pastes, `Ctrl+C` copies |
| `:` | emoji |
| `>` | run a shell command — `Ctrl+O` shows its output right there |
| `?` | the web |
| `1p` | 1Password — Enter copies the password, `Ctrl+U` the username, `Ctrl+O` the code |
| `ask` | Claude, answering about your setup |
| `kill` | processes, biggest first |
| `keys` | every keyboard shortcut |
| `help` | your own manual |
| `ql` · `sn` | quicklinks · snippets (create, edit, delete) |
| `hs` · `pj` · `win` · `theme` · `az` | herdr spaces · projects · windows · themes · Azure subscriptions (`hs` needs herdr, `az` needs the Azure CLI) |

Every prefix can be changed, and every source switched off or limited to its
prefix, under *Search sources*.

## Highlights

**Ask Claude.** Type a question and pick *Ask Claude*: the launcher closes and
the conversation opens in a window of its own, on top of your other windows.
The answer streams in, and you keep asking follow-ups in the same conversation.
Every answer has *Copy answer* and every code block its own *Copy*; you can
also select text. `Ctrl+Shift+C` copies the last answer, `Ctrl+N` starts over,
`Esc` closes it (the conversation stays until you start a new one).

Claude Code keeps local session transcripts by default, subject to its own
retention settings. Starting a new chat or restarting the shell does not
delete those transcripts.

It runs from a folder you choose (your home folder by default). Launcher
configures Claude Code with Read, Grep and Glob, no Bash or MCP servers,
and disables hooks, Chrome integration and auto-memory. It uses Claude's
user settings, not project or local settings. The working folder is
context, not a filesystem sandbox: Claude can read files your user can
access and can send their contents to Claude. Answers render without
remote images or raw HTML. If you configure a herdr space, `Ctrl+Enter`
focuses it and copies the question for you to paste; anything you run
there is outside Launcher's Claude tool restrictions.

Hyprland tiles new windows, so float this one in `~/.config/hypr/hyprland.lua`:

```lua
o.window({ class = "^org.quickshell$", title = "^Ask Claude$" }, { float = true, size = { 960, 720 }, center = true })
```

**1Password.** Search metadata such as item titles, vault names, URLs and
secondary labels is kept in memory. Launcher reads credential fields on
demand and only copies the requested built-in password or username, not
similarly named custom fields. Copies are marked *sensitive* so Omarchy's
clipboard history skips them. Each copy expires after 30 seconds by default, even if
Launcher exits or restarts, without clearing newer clipboard contents.
Set the timeout to `0` to keep the copy until it is replaced. Other clipboard
readers may still read it before it expires. Launcher doesn't add these
results to its own history.

**Your own commands.** Put a trusted executable in
`~/.config/omarchy/launcher/commands/` and it shows up:

```bash
#!/bin/bash
# @launcher.schemaVersion 1
# @launcher.title Public IP
# @launcher.mode compact        # silent · compact · fullOutput · inline · list
# @launcher.icon 🌐
curl -s https://ifconfig.me
```

Add `@launcher.argument1 { "type": "text", "placeholder": "Host" }` and it
asks for input first. With `@launcher.mode list` and `@launcher.prefix man`,
the script becomes a search source of its own: it gets the query as `$1` and
prints one JSON line per result,

```json
{"title": "grep(1)", "subtitle": "print lines that match patterns", "action": {"run": ["xdg-terminal-exec", "man", "grep"]}}
```

with `open`, `copy`, `paste` or `run` as the action. Both examples are in
[`commands/`](commands/).

Commands run as your desktop user. List commands receive queries and run as
you type their prefix; only install scripts you trust. Launcher also evaluates
conditions from your installed Omarchy menu extensions when refreshing the
menu. Disable the relevant source if you do not want that integration.

A script with `@launcher.needsConfirmation true` (`yes` or `1` work too, as
does the Raycast spelling) first opens a form showing its path and arguments;
choose **Run** or press `Ctrl+S`, `Esc` cancels. The confirmation expires
after five minutes and can be used once. Launcher rechecks the script before
launching it from its installed path; confirmation is not an immutable
snapshot. A list script with the flag asks before its first search and then
allows searches on that version for five minutes. It resumes the query you
were typing when it asked.

## Settings

Click **Settings** beside the search field or press `Ctrl+,`. The overview shows
the result layout, what appears before typing, and how many fallback actions are
enabled. Click a section to jump to it, or use `Tab` and `Enter`. Press `F6` from
any field to return to the section buttons. **Save** (`Ctrl+S`) applies your
changes; **Back** (`Esc`) discards unsaved edits and returns to search.

![Launcher Settings overview with summary cards and section shortcuts](assets/settings.png)

Launcher stores only changed settings in `~/.config/omarchy/omarchy-launcher.json`.

| | |
|---|---|
| **Look** | upper third or centred · width · rows · second line |
| **Search** | what shows before you type · remember the last search · the rows under every search |
| **Search sources** | each one everywhere, behind its prefix, or off · the prefixes |
| **Web** | DuckDuckGo, Google, Kagi, Startpage, Bing or your own URL · quicklinks · snippets |
| **Files & projects** | folders, what to skip, hidden files, depth, recent files · project folders and what opens them · your manual |
| **Commands** | shell commands in a terminal or the background · live exchange rates |
| **1Password** | what Enter copies · clipboard clear time · account |
| **Claude** | model · the folder it answers from · the herdr space `Ctrl+Enter` goes to |
| **Favourites and aliases** | counts and shortcut tips · reset preferences without deleting saved items |

### Quicklinks

A quicklink uses an HTTP or HTTPS URL. Add a keyword and `{query}` to make
it searchable by typing the keyword, a space and the argument. Defaults,
all editable under *Web*:

| Keyword | Opens |
|---|---|
| `gh` | a GitHub repository (`gh owner/repo`) |
| `ghs` | GitHub repository search |
| `pkg` | Arch packages |
| `aur` | AUR packages |
| `aw` | Arch Wiki search |
| `yt` | YouTube search |
| `wiki` | Wikipedia search |
| `maps` | Google Maps search |
| `tr` | DeepL translate (auto-detect to English) |

The Omarchy manual is also there, without a keyword.

### Your folder layout

Three settings describe where your things live. The defaults fit a common
layout; change them in *Files & projects* and *Claude*, or in the file:

```json
{
  "projects": { "roots": ["~/Work/*/*", "~/Projects/*"] },
  "manual":   { "files": ["~/.dotfiles/README.md", "~/.dotfiles/packages.d/README.md"] },
  "claude":   { "folder": "~/notes/setup", "space": "setup" }
}
```

| Setting | Default | What it is |
|---|---|---|
| `projects.roots` | `~/Projects/*`, `~/projects/*`, `~/Work/*`, `~/src/*`, `~/code/*` | globs: every folder they match is a project (`~/Work/*/*` for client/project) |
| `manual.files` | `~/.dotfiles/README.md` (or `$DOTFILES/README.md`) | Markdown files that `help` searches by heading; the first one is *Manual* |
| `claude.folder` | `~` | where *Ask Claude* runs; its `CLAUDE.md` is the context |
| `claude.space` | empty | the herdr space `Ctrl+Enter` hands a question to; empty hides that action |

herdr spaces come from herdr itself and from `~/.config/herdr/spaces.conf`
(one `label folder [command]` per line), when you have one.

## Troubleshooting

| Problem | Fix |
|---|---|
| The key does nothing | Check the keybind in `~/.config/hypr/bindings.lua`, then try `omarchy-shell shell toggle jvdp.launcher` from a terminal. |
| Launcher still looks like an older version | Run `omarchy-shell shell reloadPlugins`, then reopen Launcher. If it still shows the old UI after reopening, run `omarchy restart shell`. |
| File search finds nothing | Install `fd`. |
| No 1Password results | Install `op` and turn on the 1Password app's CLI integration; the launcher closes briefly when 1Password asks for approval. |
| *Ask Claude* is missing or fails | Install `claude` and sign in once in a terminal. |
| The Ask Claude window is tiled | Add the float rule from [Highlights](#highlights). |
| Pasting does nothing | Install `wtype`. |
| A result you expect is missing | Check *Search sources* in the settings: it may be off or limited to its prefix. |
| A search seems wrong | Run `bin/launcher query TEXT` from the plugin directory to inspect backend results (`LAUNCHER_WAIT=3` sets the wait in seconds; default 1.5). This uses enabled local sources but does not have the shell's desktop-app list. |

## Remove

```bash
omarchy plugin remove jvdp.launcher
```

Then delete what it leaves behind, and the lines you added:

- `~/.config/omarchy/omarchy-launcher.json`: your settings, quicklinks and snippets
- `${XDG_STATE_HOME:-$HOME/.local/state}/omarchy-launcher/`: history
- `~/.config/omarchy/launcher/commands/`: your own script commands, if you made any
- the `o.bind(... "jvdp.launcher")` line in `~/.config/hypr/bindings.lua`
- the `Ask Claude` window rule in `~/.config/hypr/hyprland.lua`

## Optional integrations

Extra rows appear only when the matching plugin or tool is installed:

- **Other plugins by the same author**, found by their id under
  `~/.config/omarchy/plugins/`: `jvdp.snag` (download a link as video, GIF or
  audio), `jvdp.awake` (stay awake for a while), `jvdp.clock` (today's agenda,
  review and join the next meeting, refresh calendars), `jvdp.weather` (forecast),
  `jvdp.netwatch` (block or unblock a domain, network monitor; it also needs
  its own system helper), `jvdp.meetings` (start or stop meeting notes) and
  Atmosphere (the `atmosphere` command or `jvdp.atmosphere`: lights, keyboard
  and case lighting effects).
- **herdr**: the `hs` prefix lists your herdr spaces and focuses them.
- **Claude Code**: *Ask Claude*, see above.

The optional Netwatch *Block* and *Unblock* actions call its installed helper
through `pkexec`, so polkit asks for authorization. Launcher itself runs as
your desktop user.

The Clock+ meeting preview shows the event, its time, and the destination
host. Choose **Open meeting link** or press `Ctrl+S` to open that specific
link. If the event or its link changed since the preview, review it again.

## How it works

```
 Alt+Space ─▶ Launcher.qml  ◀── JSON lines ──▶  bin/launcher serve
              (the overlay, in                  (Python: sources, ranking,
               the Omarchy shell)                history, settings, actions)
```

The overlay draws and handles keys; a small Python backend does the
searching. Fast sources answer at once, slow ones (files, 1Password, the
calculator) stream in a moment later. Test a search from a terminal, from the
plugin folder:

```bash
bin/launcher query time in tokyo
```

| Path | What |
|---|---|
| `Launcher.qml` | the overlay |
| `ResultRow.qml` · `ActionsPopup.qml` · `DetailView.qml` · `FormView.qml` · `KeyHint.qml` · `ResultContext.qml` · `SearchInput.qml` · `SettingsOverview.qml` | its parts |
| `ChatWindow.qml` | the Ask Claude conversation window |
| `bin/launcher` | the backend: `serve`, `query TEXT`, `open [TEXT]` |
| `launcher/providers/` | one module per kind of result |
| `commands/` | example script commands |
| `tests/` | unit tests |

If Omarchy doesn't pick up a QML edit, run `omarchy-shell shell reloadPlugins`.

## Privacy

Web searches and quicklinks open your browser when selected. *Ask Claude*
sends questions when you submit them. Calculator expressions passed to `qalc`
run in Bubblewrap without network access or access to your home directory.
The optional exchange-rate refresh is a separate command that does not
receive your search text.
Launcher only initiates that refresh for recognized currency conversions,
not for ordinary app searches.

Launcher history stores IDs, display labels and search terms for eligible
results. It skips 1Password and clipboard entries and does not store executable
actions. The launcher writes its settings and history with user-only permissions.
If you explicitly save text as a snippet, it is stored in your settings.
`{clipboard}` only expands a text offer that the clipboard tool classifies
as non-sensitive. Automatic paste starts after the launcher has dismissed.
Questions sent to Claude and text sent to `wl-copy` use stdin; third-party
list scripts, by design, receive their query as an argument.

## Develop

Clone the repo anywhere; the backend needs only Python 3. Run the tests from
the repo root:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
QT_QPA_PLATFORM=offscreen /usr/lib/qt6/bin/qmltestrunner -input tests/qml
omarchy plugin validate .
```

The QML tests use Qt Quick Test. Use a disposable home and a fake backend
for UI previews so no personal clipboard, vault, app history, or AI account
is used.

With Sway and wl-clipboard installed, run the clipboard integration tests in
a private headless Wayland session (they never use your live clipboard):

```bash
LAUNCHER_TEST_WAYLAND=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p test_wayland_clipboard.py
```

## License

MIT, see [LICENSE](LICENSE).
