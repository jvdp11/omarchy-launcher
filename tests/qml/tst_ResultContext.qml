import QtTest
import "../.." as Launcher

TestCase {
  name: "ResultContext"
  Launcher.ResultContext { id: context }

  function init() {
    context.browsing = true
    context.query = 1
    context.shownQuery = 1
    context.candidate = { id: "apps:editor", selection: "1" }
    context.reset()
  }
  function reply(request, title) {
    context.receive(Object.assign({}, request, { actions: [{ id: "default", title: title }] }))
  }
  function test_pendingQueryHasNoTarget() {
    var request = context.request()
    context.query++
    compare(context.selected, null)
    compare(context.request(), null)
    context.shownQuery = context.query
    reply(request, "Stale")
    compare(context.actions.length, 0)
    reply(context.request(), "Fresh")
    compare(context.actions[0].title, "Fresh")
  }
  function test_changedSnapshotCannotReuseActions() {
    var first = context.request()
    reply(first, "Open")
    verify(context.ready)
    context.candidate = { id: "apps:editor", selection: "2" }
    verify(!context.ready)
    var next = context.request()
    reply(Object.assign({}, next, { selection: "1" }), "Stale")
    reply(Object.assign({}, next, { id: "apps:other" }), "Wrong row")
    compare(context.actions.length, 0)
    reply(next, "Open new version")
    compare(context.actions[0].title, "Open new version")
  }
  function test_rerankKeepsActionsForSameSnapshot() {
    reply(context.request(), "Open")
    context.candidate = { id: "apps:editor", selection: "1", score: 200 }
    verify(context.ready)
    compare(context.request(), null)
    compare(context.actions[0].title, "Open")
  }
  function test_leavingListDropsInFlightReply() {
    var request = context.request()
    context.browsing = false
    reply(request, "Late")
    compare(context.selected, null)
    compare(context.actions.length, 0)
    context.browsing = true
    reply(request, "Still late")
    verify(!context.ready)
  }
  function test_missingSelectionIsInert() {
    context.candidate = { id: "apps:editor" }
    compare(context.selected, null)
    compare(context.request(), null)
  }
  function test_deferredEnterUsesTheSpecificVisiblePrimaryAction() {
    var executed = []
    verify(context.defer(function() { executed.push(context.primary.id) }))
    var request = context.request()
    context.candidate = { id: "apps:editor", selection: "1", score: 200 }
    context.receive(Object.assign({}, request, { actions: [{ id: "username", primary: true }] }))
    compare(executed.join(","), "username")
    context.receive(Object.assign({}, request, { actions: [{ id: "username", primary: true }] }))
    compare(executed.length, 1)
  }
  function test_changedSelectionCancelsDeferredInput() {
    var executed = false
    verify(context.defer(function() { executed = true }))
    var request = context.request()
    context.candidate = { id: "apps:editor", selection: "2" }
    reply(request, "Stale")
    reply(context.request(), "Fresh")
    verify(!executed)
  }
}
