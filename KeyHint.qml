import QtQuick
import qs.Commons

// A keyboard hint that is also a mouse target; long action names elide first.
Item {
  id: hint

  property var launcher: null
  property string keys: ""
  property string label: ""

  property bool primary: false
  property var target: null
  signal activated()
  implicitWidth: cap.width + Style.spacing.sm + title.implicitWidth
  implicitHeight: cap.height
  Accessible.role: Accessible.Button
  Accessible.name: label
  Accessible.onPressAction: if (hint.visible && hint.enabled && hint.target) hint.activated()

  Rectangle {
    id: cap
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
    width: Math.max(height, capText.implicitWidth + Style.spacing.md * 2)
    height: capText.implicitHeight + Style.spacing.xs * 2
    radius: Math.min(launcher.cornerRadius, height / 3)
    color: Util.alpha(hint.primary ? launcher.accent : launcher.foreground, hit.containsMouse ? 0.25 : 0.12)

    Text {
      id: capText
      textFormat: Text.PlainText
      anchors.centerIn: parent
      text: hint.keys
      color: launcher.foreground
      opacity: 0.8
      font.family: launcher.fontFamily
      font.pixelSize: Style.font.caption
    }
  }

  Text {
    id: title
    textFormat: Text.PlainText
    anchors.verticalCenter: parent.verticalCenter
    anchors.left: cap.right
    anchors.leftMargin: Style.spacing.sm
    anchors.right: parent.right
    text: hint.label
    color: launcher.foreground
    opacity: hint.primary || hit.containsMouse ? 1 : 0.75
    font.family: launcher.fontFamily
    font.pixelSize: Style.font.bodySmall
    elide: Text.ElideRight
    maximumLineCount: 1
  }

  MouseArea {
    id: hit
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    property var pressedTarget: null
    onPressed: pressedTarget = hint.target
    onCanceled: pressedTarget = null
    onClicked: {
      if (pressedTarget && pressedTarget === hint.target) hint.activated()
      pressedTarget = null
    }
  }
}
