import QtQml

// Only an acknowledged row from the current list can own an action reply.
QtObject {
  id: context
  property bool browsing: false
  property int query: 0
  property int shownQuery: -1
  property var candidate: null
  readonly property bool current: browsing && query === shownQuery
  readonly property var selected: current && candidate && candidate.id
    && typeof candidate.selection === "string" && candidate.selection ? candidate : null

  property int actionSeq: 0
  property var reply: null
  property var pending: null
  function matches(msg) {
    return !!(selected && msg && msg.id === selected.id && msg.selection === selected.selection)
  }
  readonly property bool ready: matches(reply)
  readonly property var actions: ready ? reply.actions : []
  readonly property var primary: actions.length && (actions[0].id === "default" || actions[0].primary === true)
    ? actions[0] : null

  function reset() {
    actionSeq++
    reply = null
    pending = null
  }
  onQueryChanged: reset()
  onSelectedChanged: if (!matches(reply) && !matches(pending)) reset()

  function request() {
    if (!selected || ready) return null
    return { op: "actions", seq: ++actionSeq, id: selected.id, selection: selected.selection }
  }
  function defer(callback) {
    if (!selected || ready) return false
    pending = { id: selected.id, selection: selected.selection, apply: callback }
    return true
  }
  function receive(msg) {
    if (msg.seq !== actionSeq || !matches(msg) || !Array.isArray(msg.actions)) return
    reply = msg
    var input = pending
    pending = null
    if (matches(input)) input.apply()
  }
}
