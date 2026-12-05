import Quickshell
import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Ask Claude as a conversation: a window of its own, on top of the others,
// that stays while you work. Each question is a turn; follow-ups resume the
// same Claude session (the backend passes --resume). Answers arrive sanitized
// Markdown; code blocks get their own Copy button.
//
//   Enter          send            Ctrl+N        new conversation
//   Ctrl+Shift+C   copy last answer Esc          close (the conversation stays)
Item {
  id: chat

  property var launcher: null

  property string session: ""     // Claude's session id, once the first answer started
  property int generation: 0       // bumped by New: late events from an old conversation are ignored
  readonly property bool busy: turns.count > 0 && !turns.get(turns.count - 1).done
  property string notice: ""

  ListModel { id: turns }          // {turnId, q, text, raw, status, done}: text is sanitized for display, raw is Claude's own

  function ask(q) {
    q = String(q || "").trim().slice(0, 4096)
    if (!q) return
    chat.show()
    // A question while an answer is still coming: that answer stops, the new one starts.
    chat.stop()
    var turnId = chat.generation + "-" + turns.count
    turns.append({ turnId: turnId, q: q, text: "", raw: "", status: "Thinking…", done: false })
    launcher.send({ op: "chat", turn: turnId, q: q, session: chat.session })
    Qt.callLater(function() { input.forceActiveFocus(); list.positionViewAtEnd() })
  }

  function onBackend(msg) {
    for (var i = turns.count - 1; i >= 0; i--) {
      if (turns.get(i).turnId !== msg.turn) continue
      if (turns.get(i).done) return
      if (msg.session) chat.session = String(msg.session)
      if (msg.text !== undefined) turns.setProperty(i, "text", String(msg.text))
      if (msg.raw !== undefined) turns.setProperty(i, "raw", String(msg.raw))
      if (msg.status !== undefined) turns.setProperty(i, "status", String(msg.status))
      if (msg.done) turns.setProperty(i, "done", true)
      return
    }
  }

  // The backend started again (the shell or the backend restarted): an answer in
  // progress will never finish, so stop waiting for it.
  function backendRestarted() {
    for (var i = 0; i < turns.count; i++)
      if (!turns.get(i).done) { turns.setProperty(i, "done", true); turns.setProperty(i, "status", "") }
  }

  // The launcher closes right after asking, and Hyprland hands focus back to
  // the window from before; take it once the overlay is gone.
  function show() {
    window.visible = true
    focusTimer.restart()
  }
  Timer {
    id: focusTimer
    interval: 150
    onTriggered: {
      Quickshell.execDetached(["hyprctl", "dispatch", "hl.dsp.focus({ window = \"title:^Ask Claude$\" })"])
      input.forceActiveFocus()
    }
  }

  function newChat() {
    if (chat.busy) launcher.send({ op: "stop" })
    chat.generation += 1
    chat.session = ""
    turns.clear()
    input.text = ""
    input.forceActiveFocus()
  }

  function close() {
    window.visible = false
  }

  function stop() {
    if (!chat.busy) return
    launcher.send({ op: "stop" })
    turns.setProperty(turns.count - 1, "done", true)
    turns.setProperty(turns.count - 1, "status", "")
  }

  function copy(text, what) {
    if (!text) return
    launcher.send({ op: "copy", text: text })
    chat.notice = what + " copied"
    noticeTimer.restart()
  }

  function copyLast() {
    for (var i = turns.count - 1; i >= 0; i--)
      if (turns.get(i).text) { chat.copy(turns.get(i).raw || turns.get(i).text, "Answer"); return }
  }

  Timer { id: noticeTimer; interval: 1600; onTriggered: chat.notice = "" }

  // Prose and fenced code blocks, in order; an unclosed fence (still
  // streaming) counts as code up to the end. Fences follow CommonMark, like
  // sanitize_markdown in the backend: a closing fence uses the same character
  // and is at least as long, and a backtick fence's info string has no backtick.
  function segments(text) {
    var out = [], prose = [], code = null, fence = ""
    var lines = String(text || "").split("\n")
    for (var i = 0; i < lines.length; i++) {
      var m = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(lines[i])
      if (m && code === null && !(m[1][0] === "`" && m[2].indexOf("`") >= 0)) {
        if (prose.join("\n").trim()) out.push({ code: false, text: prose.join("\n") })
        prose = []
        code = []
        fence = m[1]
        continue
      }
      if (m && code !== null && m[1][0] === fence[0] && m[1].length >= fence.length && !m[2].trim()) {
        out.push({ code: true, text: code.join("\n") })
        code = null
        continue
      }
      if (code !== null) code.push(lines[i])
      else prose.push(lines[i])
    }
    if (code !== null) out.push({ code: true, text: code.join("\n") })
    if (prose.join("\n").trim()) out.push({ code: false, text: prose.join("\n") })
    return out
  }

  function answerSegments(text, raw) {
    var code = chat.segments(raw).filter(function(segment) { return segment.code })
    var index = 0
    return chat.segments(text).map(function(segment) {
      if (segment.code && index < code.length) return code[index++]
      return segment
    })
  }

  FloatingWindow {
    id: window
    title: "Ask Claude"
    color: chat.launcher.background
    implicitWidth: 900
    implicitHeight: 700
    minimumSize: Qt.size(520, 360)
    visible: false

    // Closed by the compositor (Super+W): stop a running answer, keep the rest.
    onVisibleChanged: if (!visible) chat.stop()

    FocusScope {
      id: scope
      anchors.fill: parent
      focus: true

      Keys.onPressed: function(event) {
        var ctrl = event.modifiers & Qt.ControlModifier
        if (event.key === Qt.Key_Escape) { chat.close(); event.accepted = true }
        else if (ctrl && event.key === Qt.Key_N) { chat.newChat(); event.accepted = true }
        else if (ctrl && (event.modifiers & Qt.ShiftModifier) && event.key === Qt.Key_C) { chat.copyLast(); event.accepted = true }
      }

      // ---- Header ---------------------------------------------------------------
      Item {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        height: chat.launcher.headerHeight
        anchors.margins: chat.launcher.contentMargin

        Text {
          id: titleText
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "󰚩  Ask Claude"
          color: chat.launcher.foreground
          font.family: chat.launcher.fontFamily
          font.pixelSize: Style.font.heading
        }

        Text {
          anchors.left: titleText.right
          anchors.leftMargin: Style.spacing.md
          anchors.right: buttons.left
          anchors.rightMargin: Style.spacing.md
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          elide: Text.ElideRight
          text: chat.notice || ("from " + chat.launcher.look("claude", "folder", "~") + " · read-only")
          color: chat.notice ? chat.launcher.accent : chat.launcher.foreground
          opacity: chat.notice ? 1 : 0.55
          font.family: chat.launcher.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        Row {
          id: buttons
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.spacing.sm

          Button {
            text: "Copy last"
            tooltipText: "Ctrl+Shift+C"
            foreground: chat.launcher.foreground
            accent: chat.launcher.accent
            fontFamily: chat.launcher.fontFamily
            bordered: true
            enabled: turns.count > 0
            onClicked: chat.copyLast()
          }
          Button {
            text: "New"
            tooltipText: "Ctrl+N"
            foreground: chat.launcher.foreground
            accent: chat.launcher.accent
            fontFamily: chat.launcher.fontFamily
            bordered: true
            onClicked: chat.newChat()
          }
          Button {
            text: "✕"
            tooltipText: "Esc"
            foreground: chat.launcher.foreground
            accent: chat.launcher.accent
            fontFamily: chat.launcher.fontFamily
            bordered: true
            onClicked: chat.close()
          }
        }
      }

      Rectangle {
        id: rule
        anchors.top: header.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: 1
        color: Util.alpha(chat.launcher.foreground, 0.12)
      }

      // ---- Conversation ---------------------------------------------------------
      ListView {
        id: list
        anchors.top: rule.bottom
        anchors.bottom: inputBox.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: chat.launcher.contentMargin
        clip: true
        spacing: Style.space(18)
        model: turns
        boundsBehavior: Flickable.StopAtBounds

        // Follow a growing answer, unless scrolled up to read.
        property bool atBottom: true
        onContentYChanged: atBottom = contentY >= contentHeight - height - Style.space(40)
        onContentHeightChanged: if (atBottom) positionViewAtEnd()

        delegate: Column {
          id: turn
          width: list.width
          spacing: Style.spacing.md

          required property int index
          required property string q
          required property string text
          required property string raw
          required property string status
          required property bool done

          // The question.
          Rectangle {
            width: Math.min(turn.width, qText.implicitWidth + Style.spacing.md * 2)
            height: qText.implicitHeight + Style.spacing.sm * 2
            radius: chat.launcher.cornerRadius
            color: Util.alpha(chat.launcher.accent, 0.14)
            Text {
              id: qText
              anchors.fill: parent
              anchors.margins: Style.spacing.sm
              anchors.leftMargin: Style.spacing.md
              textFormat: Text.PlainText
              wrapMode: Text.Wrap
              text: turn.q
              color: chat.launcher.foreground
              font.family: chat.launcher.fontFamily
              font.pixelSize: Style.font.body
            }
          }

          // The answer: prose and code blocks.
          Repeater {
            model: chat.answerSegments(turn.text, turn.raw)

            delegate: Loader {
              required property var modelData
              width: turn.width
              sourceComponent: modelData.code ? codeBlock : proseBlock
              property var seg: modelData
            }
          }

          Text {
            visible: !turn.done || turn.status !== ""
            textFormat: Text.PlainText
            text: turn.status || "…"
            color: chat.launcher.foreground
            opacity: 0.55
            font.family: chat.launcher.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          Button {
            visible: turn.done && turn.text !== ""
            text: "󰆏  Copy answer"
            foreground: chat.launcher.foreground
            accent: chat.launcher.accent
            fontFamily: chat.launcher.fontFamily
            fontSize: Style.font.bodySmall
            // Claude's own text: the displayed one has &lt; and friends escaped.
            onClicked: chat.copy(turn.raw || turn.text, "Answer")
          }
        }
      }

      Component {
        id: proseBlock
        TextEdit {
          width: parent ? parent.width : 0
          readOnly: true
          selectByMouse: true
          wrapMode: TextEdit.Wrap
          textFormat: TextEdit.MarkdownText
          text: parent ? parent.seg.text : ""
          color: chat.launcher.foreground
          selectionColor: Util.alpha(chat.launcher.accent, 0.35)
          selectedTextColor: chat.launcher.foreground
          font.family: Style.font.family
          font.pixelSize: Style.font.subtitle
          // Links are shown, never followed: the text comes from outside.
          onLinkActivated: function(link) {}
        }
      }

      Component {
        id: codeBlock
        Rectangle {
          id: codeRect
          readonly property string code: parent ? parent.seg.text : ""
          width: parent ? parent.width : 0
          height: Math.max(codeText.implicitHeight, copyCode.implicitHeight) + Style.spacing.md * 2
          radius: chat.launcher.cornerRadius
          color: Util.alpha(chat.launcher.foreground, 0.07)
          border.width: 1
          border.color: Util.alpha(chat.launcher.foreground, 0.12)

          TextEdit {
            id: codeText
            anchors.left: parent.left
            anchors.right: copyCode.left
            anchors.top: parent.top
            anchors.margins: Style.spacing.md
            readOnly: true
            selectByMouse: true
            wrapMode: TextEdit.WrapAnywhere
            textFormat: TextEdit.PlainText
            text: codeRect.code
            color: chat.launcher.foreground
            selectionColor: Util.alpha(chat.launcher.accent, 0.35)
            selectedTextColor: chat.launcher.foreground
            font.family: chat.launcher.fontFamily
            font.pixelSize: Style.font.body
          }

          Button {
            id: copyCode
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: Style.spacing.sm
            text: "Copy"
            foreground: chat.launcher.foreground
            accent: chat.launcher.accent
            fontFamily: chat.launcher.fontFamily
            fontSize: Style.font.bodySmall
            bordered: true
            onClicked: chat.copy(codeRect.code, "Code")
          }
        }
      }

      // ---- Follow-up --------------------------------------------------------------
      Item {
        id: inputBox
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: chat.launcher.contentMargin
        height: input.implicitHeight

        TextField {
          id: input
          anchors.fill: parent
          focus: true
          foreground: chat.launcher.foreground
          accent: chat.launcher.accent
          font.family: chat.launcher.fontFamily
          font.pixelSize: Style.font.body
          placeholderText: chat.busy ? "Claude is answering…" : (turns.count ? "Ask a follow-up…  (Enter)" : "Ask Claude…  (Enter)")
          onAccepted: {
            if (chat.busy) return
            var q = text
            text = ""
            chat.ask(q)
          }
        }
      }
    }
  }
}
