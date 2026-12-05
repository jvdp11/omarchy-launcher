import QtQuick
import qs.Commons

// A manual section, script output, the agenda, or other static content.
// Markdown arrives sanitized by the backend (no images, no HTML).
Item {
  id: view

  property var launcher: null
  readonly property var detail: launcher ? launcher.detail : null

  function scrollTop() { flick.contentY = 0 }
  function scrollBy(dy) {
    flick.contentY = Math.max(0, Math.min(Math.max(0, flick.contentHeight - flick.height), flick.contentY + dy))
  }

  Flickable {
    id: flick
    anchors.fill: parent
    anchors.leftMargin: Style.space(10)
    anchors.rightMargin: Style.space(10)
    contentWidth: width
    contentHeight: body.implicitHeight + Style.space(12)
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    TextEdit {
      id: body
      width: flick.width
      readOnly: true
      selectByMouse: true
      // Selecting text takes focus from the search input. Keep panel navigation
      // working there, without taking Ctrl+C away from a text selection.
      Keys.onPressed: function(event) {
        if (view.launcher.actionsOpen || !selectedText || !event.matches(StandardKey.Copy))
          view.launcher.handleKey(event)
      }
      wrapMode: TextEdit.Wrap
      textFormat: view.detail && view.detail.format === "markdown" ? TextEdit.MarkdownText : TextEdit.PlainText
      text: view.detail ? view.detail.text : ""
      color: view.launcher.foreground
      selectionColor: Util.alpha(view.launcher.accent, 0.35)
      selectedTextColor: view.launcher.foreground
      font.family: view.detail && view.detail.format === "markdown" ? Style.font.family : view.launcher.fontFamily
      font.pixelSize: Style.font.subtitle
      // Links are shown, never followed: the text comes from outside.
      onLinkActivated: function(link) {}
    }
  }

  Rectangle {
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.bottom: parent.bottom
    height: Style.space(24)
    visible: flick.contentHeight > flick.height && flick.contentY < flick.contentHeight - flick.height - 2
    gradient: Gradient {
      GradientStop { position: 0; color: Util.alpha(view.launcher.background, 0) }
      GradientStop { position: 1; color: view.launcher.background }
    }
  }
}
