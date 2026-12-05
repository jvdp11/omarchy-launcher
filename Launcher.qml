import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The launcher overlay. Searching, ranking and acting live in the Python
// backend (bin/launcher serve), which this talks to over stdin/stdout; this
// file draws what it gets and handles the keyboard.
//
//   settings  ~/.config/omarchy/omarchy-launcher.json   (shared with the backend)
Item {
  id: root

  property var shell: null
  property var manifest: null

  readonly property string home: String(Quickshell.env("HOME") || "")
  readonly property string pluginDir: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, ""))
  readonly property string backendBin: pluginDir + "bin/launcher"
  readonly property var appLibrary: root.shell ? root.shell.appLibrary : null

  // ---- Look (Omarchy's menu tokens, so themes that style the menu style this) --
  property color background: Commons.Color.menu.background
  property color foreground: Commons.Color.menu.text
  property color border: Commons.Color.menu.border
  property var borderSpec: Border.surfaceSpec("menu", "border", border, Math.max(1, Style.space(2)))
  property color scrim: Commons.Color.menu.scrim
  property color selectedBackground: Commons.Color.menu.selectedBackground
  property color selectedText: Commons.Color.menu.selectedText
  property color selectedBorder: Commons.Color.menu.selectedBorder
  property var selectedBorderSpec: Border.surfaceSpec("menu", "selected-border", selectedBorder, 0)
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property int cornerRadius: Style.cornerRadius
  readonly property string fontFamily: Style.font.menuFamily
  readonly property int contentMargin: Style.spacing.panelPadding
  readonly property int headerHeight: Math.max(Style.space(38), Style.font.display + Style.spacing.controlPaddingY * 2)
  readonly property int footerHeight: Math.max(Style.space(26), Style.font.bodySmall + Style.spacing.controlPaddingY * 2)
  readonly property int rowHeight: showSubtitles
    ? Math.max(Style.space(54), Style.font.heading + Style.font.bodySmall + Style.spacing.rowPaddingX * 2)
    : Math.max(Style.space(42), Style.font.heading + Style.spacing.rowPaddingX * 2)
  readonly property int sectionHeight: Style.space(24)

  // ---- Settings ------------------------------------------------------------------
  property var settings: ({})
  function look(group, key, fallback) {
    var g = settings[group]
    return g && g[key] !== undefined && g[key] !== null ? g[key] : fallback
  }
  readonly property int cardWidthSetting: Math.max(480, Math.min(1400, Number(look("general", "width", 760)) || 760))
  readonly property int rowsSetting: Math.max(4, Math.min(20, Number(look("general", "rows", 9)) || 9))
  readonly property bool atTop: look("general", "position", "top") !== "center"
  readonly property bool showSubtitles: look("general", "showSubtitles", true) !== false
  readonly property bool rememberQuery: look("general", "rememberQuery", false) === true

  FileView {
    path: root.home + "/.config/omarchy/omarchy-launcher.json"
    printErrors: false
    watchChanges: true
    onLoaded: {
      try { root.settings = JSON.parse(text()) || {} } catch (e) { root.settings = {} }
    }
    onFileChanged: reload()
    onLoadFailed: root.settings = ({})
  }

  // ---- State ---------------------------------------------------------------------
  property bool opened: false
  property string page: "list"          // list | detail | form
  property string filterText: ""
  onFilterTextChanged: if (filterInput.text !== filterText) filterInput.text = filterText
  property var listScriptGuard: null
  property var results: []
  property int selectedIndex: 0
  property int seq: 0
  property int shownSeq: -1
  property bool searching: false
  readonly property bool searchPending: searching && resultContext.browsing
  property bool showSearchProgress: false
  onSearchPendingChanged: if (!searchPending) showSearchProgress = false
  property var resultFooter: null        // Display only; never used as an action target.
  property int viewGeneration: 0
  readonly property string currentRequest: viewGeneration + ":" + seq
  readonly property string submitRequest: currentRequest + ":submit"
  property string runRequest: ""
  property int runSerial: 0
  onCurrentRequestChanged: runRequest = ""

  // An item asking for its argument ("Search GitHub for…").
  property var argItem: null            // {item, action, title, placeholder}
  property string queryBeforeArg: ""

  // Actions of the selected result; loaded as the selection moves so their
  // shortcuts work without opening the list.
  readonly property var actions: page === "detail" && detail ? detail.actions : resultContext.actions
  property bool actionsOpen: false
  property int actionIndex: 0

  property var detail: null             // {title, text, format, actions, item, icon}
  property var form: null               // {id, title, fields, submit, icon}
  readonly property bool showingSettings: page === "form" && !!form && form.id === "settings"
  property bool submitting: false
  property string queryBeforePage: ""

  property string toastText: ""
  property bool toastError: false

  // Rows for the ListView (it needs a real model for its section headers);
  // each row's data is root.results[index].
  ListModel { id: resultModel }

  // Ask Claude's conversation window; it outlives the overlay.
  ChatWindow { id: chatWindow; launcher: root }

  ResultContext {
    id: resultContext
    browsing: root.opened && root.page === "list" && !root.argItem
    onBrowsingChanged: if (!browsing) root.resultFooter = null
    query: root.seq
    shownQuery: root.shownSeq
    candidate: root.selectedIndex >= 0 && root.selectedIndex < root.results.length ? root.results[root.selectedIndex] : null
  }
  readonly property var selected: resultContext.selected
  onSelectedChanged: {
    if (root.page === "list" && !resultContext.ready)
      root.actionsOpen = false
    actionsTimer.restart()
  }

  // ---- Lifecycle (called by the shell) ---------------------------------------------
  function open(payloadJson) {
    var payload = ({})
    try { payload = JSON.parse(payloadJson || "{}") || {} } catch (e) { payload = ({}) }
    pasteTimer.cancel()
    root.viewGeneration++
    root.resultFooter = null
    root.shownSeq = -1
    root.results = []
    resultModel.clear()
    root.page = "list"
    root.argItem = null
    root.actionsOpen = false
    root.detail = null
    root.form = null
    root.submitting = false
    root.toastText = ""
    root.opened = true
    root.sendApps()
    root.send({ op: "open" })
    if (payload.query !== undefined) root.setFilter(String(payload.query))
    else if (!root.rememberQuery) root.setFilter("")
    else root.search()
    if (root.appLibrary) root.appLibrary.refreshIcons()
    Qt.callLater(function() { filterInput.forceActiveFocus() })
  }

  function close() {
    root.opened = false
    root.viewGeneration++
    root.submitting = false
  }

  function dismiss() {
    root.close()
    if (root.shell && typeof root.shell.hide === "function")
      root.shell.hide((root.manifest && root.manifest.id) || "jvdp.launcher")
  }

  function toggle() {
    if (root.opened) root.dismiss()
    else root.open("{}")
  }

  // ---- Backend -----------------------------------------------------------------------
  function send(obj) {
    if (!backend.running) return false
    if (obj.op === "run") {
      if (root.submitting || root.runRequest) return false
      root.runRequest = root.currentRequest + ":run:" + (++root.runSerial)
      obj.request = root.runRequest
    } else if (obj.op === "submit") {
      if (root.submitting || root.runRequest) return false
      obj.request = root.submitRequest
      root.submitting = true
    }
    backend.write(JSON.stringify(obj) + "\n")
    return true
  }

  // Sent on every open as well: at shell start the app list can still be
  // empty, and an empty list here would hide every app until a change.
  function sendApps() {
    var entries = root.appLibrary ? root.appLibrary.sortedEntries("") : []
    // Omarchy's library (hidden entries filtered) when there is one, else
    // Quickshell's own list of desktop entries.
    if (!root.appLibrary) entries = DesktopEntries.applications.values || []
    entries = entries || []
    var apps = []
    for (var i = 0; i < entries.length; i++) {
      // The library hands out rows ({entry, score, …}); Quickshell, entries.
      var e = entries[i] && entries[i].entry ? entries[i].entry : entries[i]
      if (!e || !e.id || e.noDisplay) continue
      var acts = []
      try {
        for (var j = 0; j < (e.actions || []).length; j++) {
          var a = e.actions[j]
          acts.push({ id: String(a.id || ""), name: String(a.name || ""), icon: String(a.icon || "") })
        }
      } catch (err) {}
      var keywords = []
      try { if (e.keywords) for (var k = 0; k < e.keywords.length; k++) keywords.push(String(e.keywords[k])) } catch (err2) {}
      var command = []
      for (var c = 0; c < (e.command || []).length; c++) command.push(String(e.command[c]))
      apps.push({
        id: String(e.id), name: String(e.name || e.id), generic: String(e.genericName || ""),
        comment: String(e.comment || ""), icon: String(e.icon || ""), keywords: keywords,
        command: command, actions: acts
      })
    }
    root.send({ op: "apps", apps: apps })
  }

  Connections {
    target: root.appLibrary
    ignoreUnknownSignals: true
    function onAppsChanged() { appsTimer.restart() }
  }
  Connections {
    target: DesktopEntries.applications
    function onValuesChanged() { appsTimer.restart() }
  }
  Timer {
    id: appsTimer
    interval: 500
    onTriggered: {
      root.sendApps()
      if (root.opened && root.page === "list" && !root.argItem) root.search()
    }
  }

  Process {
    id: backend
    command: [root.backendBin, "serve"]
    running: true
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.onBackend(line) } }
    stderr: SplitParser { onRead: function(line) { console.warn("jvdp.launcher backend: " + line) } }
    onExited: restartTimer.restart()
  }
  // A crashed backend comes back; the overlay keeps working meanwhile.
  Timer { id: restartTimer; interval: 1500; onTriggered: backend.running = true }

  function onBackend(line) {
    var msg
    try { msg = JSON.parse(line) } catch (e) { return }
    if (!msg || !msg.op) return
    if (msg.op === "hello") {
      chatWindow.backendRestarted()
      pasteTimer.cancel()
      root.viewGeneration++
      resultContext.reset()
      root.sendApps()
      if (root.opened) {
        // Selection tokens and outstanding forms belonged to the old process.
        root.leavePage()
        if (root.argItem) {
          root.argItem = null
          root.filterText = root.queryBeforeArg
        }
        root.search()
      }
    } else if (msg.op === "results") {
      if (!resultContext.browsing || msg.seq !== root.seq) return
      if (msg.error) root.showToast(msg.error, true)
      var items = msg.items || []
      // An empty streaming acknowledgement isn't a new page. Keep the
      // previous rows in place briefly, without giving them a current token.
      if (!msg.done && items.length === 0 && msg.seq !== root.shownSeq) return
      var newPage = msg.seq !== root.shownSeq
      var keepId = !newPage && root.selected ? root.selected.id : ""
      root.results = items
      resultModel.clear()
      for (var r = 0; r < root.results.length; r++)
        resultModel.append({ section: String(root.results[r].section || "") })
      var idx = 0
      if (keepId) for (var i = 0; i < root.results.length; i++) if (root.results[i].id === keepId) { idx = i; break }
      root.selectedIndex = idx
      root.shownSeq = msg.seq
      root.searching = !msg.done
      root.updateResultFooter()
      // Getting the rows and getting their actions are separate requests.
      // Give a fresh page time to get its actions even if search used most of the grace period.
      if (newPage && root.selected && root.resultFooter && !resultContext.ready)
        footerRefreshTimer.restart()
      Qt.callLater(function() { if (resultList.count > 0) resultList.positionViewAtIndex(root.selectedIndex, ListView.Contain) })
    } else if (msg.op === "actions") {
      resultContext.receive(msg)
      root.updateResultFooter()
    } else if (msg.op === "do") {
      if (!root.opened) return
      if (root.submitting && msg.request === root.submitRequest) {
        root.submitting = false
        root.perform(msg.steps || [])
      } else if (root.runRequest && msg.request === root.runRequest) {
        root.runRequest = ""
        root.perform(msg.steps || [])
      }
    } else if (msg.op === "chat") {
      chatWindow.onBackend(msg)
    } else if (msg.op === "paste-ready") {
      if (!root.opened && pasteTimer.token && msg.token === pasteTimer.token) {
        pasteTimer.cancel()
        Quickshell.execDetached(["wtype", "-M", "shift", "-k", "Insert", "-m", "shift"])
      }
    }
  }

  // ---- Searching ---------------------------------------------------------------------
  Timer {
    interval: 200
    running: root.searchPending && !root.showSearchProgress
    onTriggered: root.showSearchProgress = true
  }

  Timer {
    id: footerRefreshTimer
    interval: 200
    running: resultContext.browsing && !!root.resultFooter && !resultContext.ready
    onTriggered: root.resultFooter = null
  }

  function updateResultFooter() {
    if (!resultContext.current) return
    if (!root.selected && !root.searching) {
      root.resultFooter = null
    } else if (resultContext.ready) {
      root.resultFooter = {
        position: root.selectedIndex + 1,
        count: root.results.length,
        subtitle: root.selected.subtitle || "",
        primary: resultContext.primary?.title || "",
        hasActions: resultContext.actions.length > 0
      }
    }
  }

  function setFilter(text, listScript) {
    root.filterText = String(text || "").slice(0, 4096)
    if (!root.argItem) {
      root.listScriptGuard = listScript || null
      root.search()
    }
  }

  function search() {
    if (!resultContext.browsing) return
    root.seq += 1
    root.actionsOpen = false
    root.searching = true
    root.send({ op: "query", seq: root.seq, q: root.filterText, listScript: root.listScriptGuard })
  }

  Timer {
    id: actionsTimer
    interval: 60
    onTriggered: root.loadActions()
  }

  function loadActions() {
    var request = resultContext.request()
    if (request) root.send(request)
  }

  function select(delta) {
    if (!resultContext.current || root.results.length === 0) return
    root.selectedIndex = Math.max(0, Math.min(root.results.length - 1, root.selectedIndex + delta))
    resultList.positionViewAtIndex(root.selectedIndex, ListView.Contain)
  }

  // ---- Acting ------------------------------------------------------------------------
  function runSelected(actionId) {
    if (!root.opened || root.page !== "list") return
    if (root.argItem) {
      root.send({ op: "run", id: root.argItem.item, action: root.argItem.action,
                  arg: root.filterText, selection: root.argItem.selection, prompt: root.argItem.prompt })
      return
    }
    var it = root.selected
    if (!it) return
    if (!actionId) {
      if (resultContext.defer(function() { root.runSelected() })) return
      var primary = resultContext.primary
      actionId = primary ? primary.id : "default"
    }
    root.send({ op: "run", id: it.id, action: actionId || "default", arg: null, selection: it.selection })
  }

  function runAction(act) {
    root.actionsOpen = false
    if (!root.opened || !act || !root.actions.some(function(a) { return a.id === act.id })) return
    if (root.page === "detail") {
      // The page's own actions; "copy" copies what is on it.
      if (act.id === "copy") {
        root.send({ op: "copy", text: root.detail ? root.detail.text : "" })
        root.showToast("Copied", false)
        return
      }
      if (root.detail && root.detail.item) root.send({ op: "run", id: root.detail.item, action: act.id,
                                                     arg: null, selection: root.detail.selection })
      return
    }
    root.runSelected(act.id)
  }

  function perform(steps) {
    for (var i = 0; i < steps.length; i++) {
      var st = steps[i]
      if (st.type === "close") {
        root.dismiss()
      } else if (st.type === "paste" && root.opened && typeof st.token === "string" && st.token) {
        root.dismiss()
        pasteTimer.token = st.token
        pasteTimer.restart()
      } else if (st.type === "toast") {
        root.showToast(st.text, st.error === true)
      } else if (st.type === "query") {
        root.leavePage()
        root.argItem = null
        root.setFilter(st.q, st.listScript)
      } else if (st.type === "arg-done" && root.argItem) {
        root.argItem = null
        root.setFilter(root.queryBeforeArg)
      } else if (st.type === "refresh") {
        if (root.page === "list") root.search()
      } else if (st.type === "chat") {
        chatWindow.ask(st.q)
      } else if (st.type === "launch-app") {
        root.launchApp(st.appId, st.name, st.action)
      } else if (st.type === "detail") {
        root.enterPage("detail")
        root.detail = { title: st.title, text: st.text || "", format: st.format || "plain",
                        actions: st.actions || [], item: st.item || "", selection: st.selection, icon: st.icon || "" }
        detailView.scrollTop()
      } else if (st.type === "form") {
        root.enterPage("form")
        root.form = st.form
        Qt.callLater(function() { if (root.opened && root.page === "form") formView.begin() })
      } else if (st.type === "arg") {
        root.viewGeneration++
        root.actionsOpen = false
        if (!root.argItem) root.queryBeforeArg = root.filterText
        root.argItem = { item: st.item, action: st.action || "default", selection: st.selection, prompt: st.prompt,
                         title: st.title || "", placeholder: st.placeholder || "" }
        root.filterText = ""
      }
    }
  }

  // Give the compositor time to return keyboard focus to the previous app.
  // A new open or a backend restart cancels this one-use ticket.
  Timer {
    id: pasteTimer
    interval: 180
    property string token: ""
    function cancel() { stop(); token = "" }
    onTriggered: {
      if (root.opened || !token || !root.send({ op: "paste", token: token })) token = ""
    }
  }

  function launchApp(appId, name, actionId) {
    var entry = DesktopEntries.byId(appId)
    if (!entry || entry.noDisplay) return
    if (actionId) {
      for (var i = 0; i < (entry.actions || []).length; i++) {
        if (String(entry.actions[i].id) === actionId) { entry.actions[i].execute(); return }
      }
      return
    }
    if (root.appLibrary) root.appLibrary.launch(appId, name)
    else Util.execArgv(["uwsm-app", "--", "gtk-launch", "--", appId.endsWith(".desktop") ? appId : appId + ".desktop"])
  }

  function enterPage(name) {
    if (root.argItem) {
      root.argItem = null
      root.filterText = root.queryBeforeArg
    }
    if (root.page === "list") root.queryBeforePage = root.filterText
    root.viewGeneration++
    root.page = name
    root.actionsOpen = false
    root.submitting = false
    // A submitted form can lead straight to a detail. Its editor must not
    // keep the keyboard (or a live submission target) behind the new page.
    if (name === "detail") {
      root.form = null
      keyCatcher.forceActiveFocus()
    }
  }

  function leavePage() {
    if (root.page !== "list") {
      root.viewGeneration++
      root.page = "list"
      root.detail = null
      root.form = null
      root.submitting = false
      root.filterText = root.queryBeforePage
      Qt.callLater(function() { filterInput.forceActiveFocus() })
    }
  }

  function back() {
    if (root.actionsOpen) { root.actionsOpen = false; return }
    if (root.page === "form" && root.form?.backToDetail && root.detail) {
      root.enterPage("detail")
      return
    }
    if (root.page !== "list") { root.leavePage(); root.search(); return }
    if (root.argItem) {
      root.argItem = null
      root.setFilter(root.queryBeforeArg)
      return
    }
    if (root.filterText) { root.setFilter(""); return }
    root.dismiss()
  }

  function showToast(text, error) {
    root.toastText = String(text || "")
    root.toastError = error
    toastTimer.restart()
  }
  Timer { id: toastTimer; interval: 2800; onTriggered: root.toastText = "" }

  // "ctrl+shift+c" for a key event, to match the actions' shortcuts.
  function shortcutOf(event) {
    var mods = []
    if (event.modifiers & Qt.ControlModifier) mods.push("ctrl")
    if (event.modifiers & Qt.ShiftModifier) mods.push("shift")
    if (event.modifiers & Qt.AltModifier) mods.push("alt")
    var key = ""
    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) key = "enter"
    else if (event.key >= Qt.Key_A && event.key <= Qt.Key_Z) key = String.fromCharCode(event.key).toLowerCase()
    else if (event.key >= Qt.Key_0 && event.key <= Qt.Key_9) key = String.fromCharCode(event.key)
    else if (event.key === Qt.Key_Comma) key = ","
    else if (event.key === Qt.Key_Delete) key = "delete"
    else return ""
    return mods.length ? mods.join("+") + "+" + key : key
  }

  function actionForShortcut(sc) {
    if (!sc || sc.indexOf("ctrl") !== 0 && sc.indexOf("alt") !== 0) return null
    for (var i = 0; i < root.actions.length; i++)
      if (root.actions[i].shortcut === sc) return root.actions[i]
    return null
  }

  function primaryTitle() {
    if (root.actionsOpen) return root.actions[root.actionIndex] ? root.actions[root.actionIndex].title : ""
    if (root.page !== "list") return ""
    if (root.argItem) return "Go"
    var primary = resultContext.primary
    return primary ? primary.title : ""
  }

  function toggleActions() {
    if (root.actionsOpen) root.actionsOpen = false
    else if (root.actions.length > 0) {
      root.actionIndex = 0
      root.actionsOpen = true
    }
  }

  function openSettings() {
    if (!root.opened || root.submitting || root.runRequest || root.showingSettings) return
    resultContext.pending = null
    root.actionsOpen = false
    if (!root.send({ op: "run", id: "launcher:settings", action: "default", arg: null }))
      root.showToast("Launcher is reconnecting; try again", true)
  }

  function handleKey(event) {
    if (event.isAutoRepeat && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter)) {
      event.accepted = true
      return
    }
    if (event.key === Qt.Key_Comma && event.modifiers === Qt.ControlModifier) {
      root.openSettings()
      event.accepted = true
      return
    }

    if (root.actionsOpen) {
      if (event.key === Qt.Key_Escape || event.key === Qt.Key_Tab || (event.key === Qt.Key_K && (event.modifiers & Qt.ControlModifier))) {
        root.toggleActions()
      } else if (event.key === Qt.Key_Up) {
        root.actionIndex = Math.max(0, root.actionIndex - 1)
      } else if (event.key === Qt.Key_Down) {
        root.actionIndex = Math.min(root.actions.length - 1, root.actionIndex + 1)
      } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
        root.runAction(root.actions[root.actionIndex])
      } else {
        var hit = root.actionForShortcut(root.shortcutOf(event))
        if (hit) root.runAction(hit)
      }
      event.accepted = true
      return
    }

    var sc = root.shortcutOf(event)
    if (event.key === Qt.Key_Escape) {
      root.back()
    } else if (event.key === Qt.Key_Tab || (event.key === Qt.Key_K && (event.modifiers & Qt.ControlModifier))) {
      if (!resultContext.defer(function() { root.toggleActions() })) root.toggleActions()
    } else if (root.page === "form") {
      if ((event.modifiers & Qt.ControlModifier) &&
          (event.key === Qt.Key_S || event.key === Qt.Key_Return || event.key === Qt.Key_Enter)) {
        if (!event.isAutoRepeat) formView.submit()
      }
      else return
    } else if (root.page === "detail") {
      var hitD = root.actionForShortcut(sc)
      if (hitD) root.runAction(hitD)
      else if (event.key === Qt.Key_Up) detailView.scrollBy(-Style.space(40))
      else if (event.key === Qt.Key_Down) detailView.scrollBy(Style.space(40))
      else if (event.key === Qt.Key_PageUp) detailView.scrollBy(-detailView.height * 0.9)
      else if (event.key === Qt.Key_PageDown) detailView.scrollBy(detailView.height * 0.9)
      else if (event.key === Qt.Key_Backspace) root.back()
      else return
    } else if (sc === "ctrl+u" || sc === "ctrl+p" || sc === "ctrl+n" || sc === "ctrl+j") {
      var key = event.key, modifiers = event.modifiers
      if (!resultContext.defer(function() { root.handleKey({ key: key, modifiers: modifiers }) })) {
        var hitList = root.actionForShortcut(sc)
        if (hitList) root.runAction(hitList)
        else if (sc === "ctrl+u") root.setFilter("")
        else root.select(sc === "ctrl+p" ? -1 : 1)
      }
    } else if (sc === "ctrl+c" && filterInput.activeFocus && filterInput.selectedText) {
      return  // A text selection owns Copy, even if the result also offers it.
    } else if (event.key === Qt.Key_Up) {
      root.select(-1)
    } else if (event.key === Qt.Key_Down) {
      root.select(1)
    } else if (event.key === Qt.Key_PageUp) {
      root.select(-root.rowsSetting + 1)
    } else if (event.key === Qt.Key_PageDown) {
      root.select(root.rowsSetting - 1)
    } else if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier))) {
      if (root.argItem || root.selected) root.runSelected()
    } else if (root.actionForShortcut(sc) && !root.argItem) {
      root.runAction(root.actionForShortcut(sc))
    } else if (event.key === Qt.Key_Backspace && !root.filterText && root.argItem) {
      root.back()
    } else {
      return
    }
    event.accepted = true
  }

  // ---- The overlay -------------------------------------------------------------------
  OverlayWindow {
    id: panel
    shown: root.opened
    WlrLayershell.namespace: "jvdp-launcher"

    Rectangle {
      anchors.fill: parent
      color: root.scrim
    }

    MouseArea {
      anchors.fill: parent
      onClicked: root.dismiss()
    }

    readonly property int cardWidth: Math.max(0, Math.min(Style.space(root.cardWidthSetting), width - Style.gapsOut * 2))
    readonly property int listHeight: Math.max(root.rowsSetting * (root.rowHeight + Style.spacing.xs),
                                               root.showingSettings ? Style.space(520) : 0)
    readonly property int cardHeight: Math.max(0, Math.min(
      root.contentMargin * 2 + card.borderTop + card.borderBottom + root.headerHeight + Style.spacing.md * 3
        + Style.spacing.hairline + listHeight + root.footerHeight,
      height - Style.gapsOut * 2))

    BorderSurface {
      id: card
      width: panel.cardWidth
      height: panel.cardHeight
      radius: root.cornerRadius
      anchors.horizontalCenter: parent.horizontalCenter
      // Upper third: the search line stays put as results come and go.
      y: root.atTop ? Math.max(Style.gapsOut, Math.min(Math.round(panel.height * 0.16), panel.height - height - Style.gapsOut))
                    : Math.round((panel.height - height) / 2)
      color: root.background
      borderSpec: root.borderSpec
      padding: root.contentMargin

      MouseArea { anchors.fill: parent; onClicked: {} }

      Item {
        id: keyCatcher
        anchors.fill: parent
        Keys.onPressed: function(event) { root.handleKey(event) }
      }

      Column {
        id: content
        anchors.fill: parent
        anchors.topMargin: card.contentTopInset
        anchors.rightMargin: card.contentRightInset
        anchors.bottomMargin: card.contentBottomInset
        anchors.leftMargin: card.contentLeftInset
        spacing: Style.spacing.md

        // Search line ---------------------------------------------------------------
        Item {
          width: parent.width
          height: root.headerHeight

          Rectangle {
            id: chip
            visible: root.page !== "list" || !!root.argItem
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            height: chipText.implicitHeight + Style.spacing.sm * 2
            width: visible ? Math.min(parent.width * 0.6, chipText.implicitWidth + Style.spacing.lg * 2) : 0
            radius: root.cornerRadius
            color: Util.alpha(root.accent, 0.16)

            Text {
              id: chipText
              textFormat: Text.PlainText
              anchors.centerIn: parent
              width: Math.max(0, Math.min(implicitWidth, parent.width - Style.spacing.lg * 2))
              text: root.page === "list" && root.argItem ? root.argItem.title
                : root.page === "detail" && root.detail ? (root.detail.icon ? root.detail.icon + "  " : "") + root.detail.title
                : root.page === "form" && root.form ? (root.form.icon ? root.form.icon + "  " : "") + root.form.title : ""
              color: root.selectedText
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              font.weight: Font.Medium
              elide: Text.ElideRight
            }
          }

          Text {
            id: searchGlyph
            visible: !chip.visible
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            text: "󰍉"
            color: root.foreground
            opacity: 0.55
            font.family: root.fontFamily
            font.pixelSize: Style.font.display * 0.75
          }

          SearchInput {
            id: filterInput
            objectName: "launcherSearchInput"
            anchors.left: chip.visible ? chip.right : searchGlyph.right
            anchors.leftMargin: Style.spacing.lg
            anchors.right: busy.left
            anchors.rightMargin: Style.spacing.md
            anchors.verticalCenter: parent.verticalCenter
            visible: root.page === "list"
            keyHandler: keyCatcher
            maximumLength: 4096
            color: root.foreground
            selectionColor: Util.alpha(root.accent, 0.35)
            selectedTextColor: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.display * 0.75
            onTextEdited: if (root.page === "list") root.setFilter(text)
          }

          Text {
            textFormat: Text.PlainText
            anchors.fill: filterInput
            verticalAlignment: Text.AlignVCenter
            visible: !root.filterText && !filterInput.preeditText && root.page === "list"
            text: root.argItem ? (root.argItem.placeholder || "…") : "Search apps, commands, files…"
            color: root.foreground
            opacity: 0.45
            font.family: root.fontFamily
            font.pixelSize: Style.font.display * 0.75
            elide: Text.ElideRight
          }

          Text {
            id: busy
            objectName: "launcherSearchProgress"
            textFormat: Text.PlainText
            anchors.right: settingsButton.visible ? settingsButton.left : parent.right
            anchors.rightMargin: settingsButton.visible ? Style.spacing.sm : 0
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(18)
            horizontalAlignment: Text.AlignRight
            text: "󰔟"
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            opacity: root.showSearchProgress || root.submitting ? 0.7 : 0
            visible: opacity > 0
            Accessible.name: root.submitting ? "Working" : "Searching"
            Behavior on opacity { NumberAnimation { duration: Style.duration(150) } }
          }

          Button {
            id: settingsButton
            objectName: root.showingSettings ? "launcherSettingsBack" : "launcherSettingsButton"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            visible: root.showingSettings || (root.page === "list" && !root.argItem)
            width: implicitWidth
            height: implicitHeight
            iconText: root.showingSettings ? "󰌑" : "󰒓"
            text: parent.width >= Style.space(440) ? (root.showingSettings ? "Back" : "Settings") : ""
            tooltipText: root.showingSettings ? "Back to search" : "Launcher settings"
            foreground: root.foreground
            accent: root.accent
            fontFamily: root.fontFamily
            Accessible.role: Accessible.Button
            Accessible.name: tooltipText
            Accessible.onPressAction: clicked()
            onClicked: root.showingSettings ? root.back() : root.openSettings()
          }
        }

        Rectangle {
          width: parent.width
          height: Style.spacing.hairline
          color: Util.alpha(root.foreground, 0.12)
        }

        // Results ------------------------------------------------------------------------
        Item {
          width: parent.width
          height: Math.max(0, content.height - root.headerHeight - root.footerHeight - Style.spacing.hairline - 3 * content.spacing)
          clip: true

          ListView {
            id: resultList
            objectName: "launcherResults"
            anchors.fill: parent
            visible: count > 0 && (resultContext.current || (root.searchPending && !root.showSearchProgress))
            enabled: resultContext.current
            model: resultModel
            clip: true
            spacing: Style.spacing.xs
            boundsBehavior: Flickable.StopAtBounds
            highlightMoveDuration: 0
            currentIndex: root.selectedIndex

            section.property: "section"
            section.criteria: ViewSection.FullString
            section.delegate: Item {
              required property string section
              width: ListView.view.width
              height: section === "Favourites" || section === "Recent" || section === "Suggested" ? root.sectionHeight : (section === "fallback" ? Style.space(9) : 0)
              visible: height > 0

              Text {
                visible: parent.section !== "fallback"
                textFormat: Text.PlainText
                anchors.left: parent.left
                anchors.leftMargin: Style.space(10)
                anchors.bottom: parent.bottom
                anchors.bottomMargin: Style.space(3)
                text: parent.section
                color: root.foreground
                opacity: 0.5
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
                font.weight: Font.Medium
                font.capitalization: Font.AllUppercase
              }

              Rectangle {
                visible: parent.section === "fallback"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(6)
                anchors.rightMargin: Style.space(6)
                height: Style.spacing.hairline
                color: Util.alpha(root.foreground, 0.12)
              }
            }

            delegate: ResultRow {
              required property int index
              entry: (index >= 0 && index < root.results.length && root.results[index]) || ({})
              width: ListView.view.width
              height: root.rowHeight
              launcher: root
              current: index === root.selectedIndex
              onHoveredRow: root.selectedIndex = index
              onActivated: {
                root.selectedIndex = index
                root.runSelected()
              }
            }
          }

          Column {
            objectName: "launcherEmptyState"
            anchors.centerIn: parent
            spacing: Style.space(8)
            width: Math.max(0, Math.min(parent.width - Style.spacing.md * 2, Style.space(460)))
            visible: root.page === "list" && (!!root.argItem
              || (resultContext.current && !root.searching && !resultList.visible))

            Text {
              textFormat: Text.PlainText
              text: root.argItem ? "↵" : "󰍉"
              color: root.accent
              font.family: root.fontFamily
              font.pixelSize: Style.font.displayLarge
              horizontalAlignment: Text.AlignHCenter
              width: parent.width
            }

            Text {
              textFormat: Text.PlainText
              text: root.argItem ? "Enter an argument"
                : root.filterText ? "No matches" : "Ready to search"
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.title
              horizontalAlignment: Text.AlignHCenter
              width: parent.width
              elide: Text.ElideRight
            }

            Text {
              textFormat: Text.PlainText
              text: root.argItem ? "Press Enter to continue or Esc to go back."
                : root.filterText ? "Try a shorter query or a different search source."
                : "Start typing an app, a command, or a calculation."
              visible: !!text
              width: parent.width
              horizontalAlignment: Text.AlignHCenter
              wrapMode: Text.Wrap
              color: root.foreground
              opacity: 0.7
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
            }
          }

          DetailView {
            id: detailView
            anchors.fill: parent
            visible: root.page === "detail"
            launcher: root
          }

          FormView {
            id: formView
            objectName: "launcherForm"
            anchors.fill: parent
            visible: root.page === "form"
            launcher: root
          }

          MouseArea {
            anchors.fill: parent
            visible: root.actionsOpen
            hoverEnabled: true
            onClicked: root.actionsOpen = false
            onWheel: function(event) { event.accepted = true }
          }

          ActionsPopup {
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            visible: root.actionsOpen
            launcher: root
          }
        }

        // Footer ---------------------------------------------------------------------------
        Item {
          id: footer
          width: parent.width
          height: root.footerHeight

          Text {
            objectName: "launcherFooterStatus"
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: hints.left
            anchors.rightMargin: Style.spacing.lg
            anchors.verticalCenter: parent.verticalCenter
            text: root.toastText ? root.toastText
              : root.actionsOpen ? "↑↓  Choose action"
              : root.page === "form" ? "Tab  Move · ←→  Change · Esc  Back"
              : root.page !== "list" || root.argItem ? "Esc  Back"
              : root.resultFooter ? root.resultFooter.position + " / " + root.resultFooter.count + "   "
                + (!root.showSubtitles && root.resultFooter.subtitle ? root.resultFooter.subtitle : "↑↓  Navigate")
              : ""
            color: root.toastText && root.toastError ? root.urgent : root.foreground
            opacity: root.toastText ? 0.95 : 0.55
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            elide: Text.ElideRight
          }

          Row {
            id: hints
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.spacing.md

            KeyHint {
              objectName: "launcherFooterActions"
              launcher: root; keys: "TAB"; label: root.actionsOpen ? "Back" : "Actions"
              target: root.page === "detail" ? root.detail : root.selected
              height: footer.height
              visible: resultContext.browsing && !root.actionsOpen ? root.resultFooter?.hasActions === true : root.actions.length > 0
              enabled: !!target && root.actions.length > 0
              onActivated: root.toggleActions()
            }
            KeyHint {
              objectName: "launcherFooterPrimary"
              launcher: root; keys: "ENTER"; primary: true
              label: resultContext.browsing && !root.actionsOpen ? (root.resultFooter?.primary || "") : root.primaryTitle()
              target: root.actionsOpen ? root.actions[root.actionIndex] : (root.argItem || resultContext.primary)
              height: footer.height
              width: Math.min(implicitWidth, footer.width * 0.45)
              visible: !!label
              enabled: !!target
              onActivated: {
                if (root.actionsOpen) root.runAction(root.actions[root.actionIndex])
                else root.runSelected()
              }
            }
            KeyHint {
              launcher: root; keys: "Ctrl+S"; label: root.submitting ? "Working…" : (root.form && root.form.submit) || "Save"; primary: true
              target: root.form
              height: footer.height
              width: Math.min(implicitWidth, footer.width * 0.6)
              visible: root.page === "form"
              enabled: !root.submitting
              onActivated: formView.submit()
            }
          }
        }
      }
    }
  }
}
