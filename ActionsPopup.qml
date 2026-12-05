import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The actions of the selected result (Tab or Ctrl+K), with their shortcuts.
BorderSurface {
  id: popup

  property var launcher: null
  readonly property int rowH: Math.max(Style.space(32), Style.font.body + Style.spacing.controlPaddingY * 2)

  width: Math.min(parent.width, Style.space(340))
  height: Math.min(parent.height, (list.count + 1) * rowH + contentTopInset + contentBottomInset)
  radius: launcher.cornerRadius
  color: Commons.Color.popups.background
  borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.normalBorderWidth))
  padding: Style.spacing.sm
  z: 50
  clip: true

  Text {
    id: heading
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.leftMargin: popup.contentLeftInset + Style.space(8)
    anchors.rightMargin: popup.contentRightInset + Style.space(8)
    y: popup.contentTopInset
    height: popup.rowH
    verticalAlignment: Text.AlignVCenter
    textFormat: Text.PlainText
    text: "Actions · " + (launcher.page === "detail" && launcher.detail ? launcher.detail.title
      : launcher.selected ? launcher.selected.title : "")
    color: Commons.Color.popups.text
    font.family: launcher.fontFamily
    font.pixelSize: Style.font.caption
    font.weight: Font.Medium
    elide: Text.ElideRight
    maximumLineCount: 1
  }

  ListView {
    id: list
    anchors.fill: parent
    anchors.topMargin: popup.contentTopInset + popup.rowH
    anchors.bottomMargin: popup.contentBottomInset
    anchors.leftMargin: popup.contentLeftInset
    anchors.rightMargin: popup.contentRightInset
    model: popup.launcher ? popup.launcher.actions : []
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    currentIndex: popup.launcher ? popup.launcher.actionIndex : 0
    onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)

    delegate: BorderSurface {
      id: actionRow
      required property var modelData
      required property int index
      readonly property bool current: popup.launcher && index === popup.launcher.actionIndex
      width: ListView.view.width
      height: popup.rowH
      radius: popup.launcher.cornerRadius
      color: current ? popup.launcher.selectedBackground : "transparent"
      borderSpec: current ? popup.launcher.selectedBorderSpec : Border.none()

      Text {
        id: glyph
        textFormat: Text.PlainText
        anchors.left: parent.left
        anchors.leftMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        width: Style.space(22)
        text: modelData.icon || ""
        color: current ? popup.launcher.selectedText : Commons.Color.popups.text
        font.family: popup.launcher.fontFamily
        font.pixelSize: Style.font.icon
      }

      Text {
        textFormat: Text.PlainText
        anchors.left: glyph.right
        anchors.right: keyText.left
        anchors.rightMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        text: modelData.title || ""
        color: current ? popup.launcher.selectedText : Commons.Color.popups.text
        font.family: popup.launcher.fontFamily
        font.pixelSize: Style.font.body
        elide: Text.ElideRight
      }

      Text {
        id: keyText
        textFormat: Text.PlainText
        anchors.right: parent.right
        anchors.rightMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        text: prettyKeys(modelData.shortcut || "") || (actionRow.current ? "↵" : "")
        color: actionRow.current ? popup.launcher.selectedText : Commons.Color.popups.text
        opacity: actionRow.current ? 0.85 : 0.65
        font.family: popup.launcher.fontFamily
        font.pixelSize: Style.font.caption

        function prettyKeys(sc) {
          if (!sc) return ""
          return sc.split("+").map(function(k) {
            return { ctrl: "Ctrl", shift: "Shift", alt: "Alt", enter: "↵", delete: "Del" }[k] || k.toUpperCase()
          }).join("+")
        }
      }

      MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onPositionChanged: popup.launcher.actionIndex = index
        onClicked: popup.launcher.runAction(modelData)
      }
    }
  }
}
