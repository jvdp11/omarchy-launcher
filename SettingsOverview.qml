import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Ui

// A readout of the current form draft, not of running services.
Column {
  id: overview
  objectName: "launcherSettingsOverview"
  required property Item editor
  readonly property var draft: editor.values
  readonly property var sections: editor.fields.map((f, i) => ({ field: f, index: i }))
    .filter(s => s.field.type === "section")
  readonly property var fallbacks: editor.fields.filter(f => f.type === "toggle" && f.key?.startsWith("fallback."))
  spacing: Style.spacing.lg

  function optionLabel(key) {
    const field = editor.fields.find(f => f.key === key)
    const option = field && field.options && field.options.find(o => o.value === draft[key])
    return option ? option.label : String(draft[key] ?? "—")
  }

  function focusJump(index) {
    const button = jumps.itemAt(index < 0 ? jumps.count - 1 : index)
    if (!button) return false
    button.forceActiveFocus()
    editor.reveal(button)
    return true
  }

  component Caption: Text {
    textFormat: Text.PlainText
    color: overview.editor.launcher.foreground
    opacity: 0.75
    font.family: overview.editor.launcher.fontFamily
    font.pixelSize: Style.font.caption
    font.weight: Font.DemiBold
    font.capitalization: Font.AllUppercase
  }

  Caption {
    text: "Overview"
    Accessible.role: Accessible.Heading
  }

  component Card: Rectangle {
    id: card
    required property string label
    required property string value
    required property string detail
    Layout.fillWidth: true
    Layout.fillHeight: true
    Layout.preferredWidth: 1
    Layout.minimumWidth: 0
    implicitHeight: body.implicitHeight + 2 * Style.spacing.xl
    radius: overview.editor.launcher.cornerRadius
    color: Style.normalFillFor(overview.editor.launcher.foreground, overview.editor.launcher.accent)
    border.color: Util.alpha(overview.editor.launcher.foreground, 0.16)
    border.width: Style.spacing.hairline

    Column {
      id: body
      x: Style.spacing.xl
      y: Style.spacing.xl
      width: Math.max(0, card.width - 2 * x)
      spacing: Style.spacing.xs
      RowLayout {
        width: parent.width
        spacing: Style.spacing.sm
        Rectangle {
          Layout.preferredWidth: Style.space(10)
          Layout.preferredHeight: Style.space(3)
          radius: height / 2
          color: overview.editor.launcher.accent
        }
        Caption { Layout.fillWidth: true; text: card.label; wrapMode: Text.Wrap }
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: card.value
        wrapMode: Text.Wrap
        color: overview.editor.launcher.foreground
        font.family: overview.editor.launcher.fontFamily
        font.pixelSize: Style.font.heading
        font.weight: Font.DemiBold
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: card.detail
        wrapMode: Text.Wrap
        color: overview.editor.launcher.foreground
        opacity: 0.75
        font.family: overview.editor.launcher.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }
  }

  GridLayout {
    width: parent.width
    columns: width >= Math.max(Style.space(420), 27 * Style.font.heading) ? 3 : 1
    columnSpacing: Style.spacing.md
    rowSpacing: Style.spacing.md
    Card {
      objectName: "launcherSettingsLayoutCard"
      label: "Result list"
      value: overview.draft["general.rows"] !== undefined ? overview.draft["general.rows"] + " rows" : "—"
      detail: overview.optionLabel("general.position")
        + (overview.draft["general.width"] !== undefined ? ", " + overview.draft["general.width"] + " px" : "")
    }
    Card {
      objectName: "launcherSettingsHomeCard"
      label: "Before typing"
      value: overview.optionLabel("general.home")
      detail: overview.draft["general.rememberQuery"] === undefined ? "—"
        : overview.draft["general.rememberQuery"] ? "Remembers last query" : "Starts with a fresh query"
    }
    Card {
      objectName: "launcherSettingsFallbackCard"
      label: "Fallback actions"
      value: overview.fallbacks.length ? overview.fallbacks.filter(f => overview.draft[f.key] === true).length + " of " + overview.fallbacks.length : "—"
      detail: "Enabled under searches"
    }
  }

  RowLayout {
    width: parent.width
    Caption { text: "Jump to"; Accessible.role: Accessible.Heading }
    Rectangle { Layout.fillWidth: true; height: Style.spacing.hairline; color: Util.alpha(overview.editor.launcher.foreground, 0.16) }
    Caption { text: "F6"; Accessible.name: "F6 returns to section navigation" }
  }

  Flow {
    width: parent.width
    spacing: Style.spacing.md
    Repeater {
      id: jumps
      model: overview.sections
      Button {
        required property int index
        required property var modelData
        text: modelData.field.label || ""
        objectName: "launcherSettingsJump:" + text
        width: Math.min(implicitWidth, parent.width)
        focusable: true
        bordered: true
        foreground: overview.editor.launcher.foreground
        accent: overview.editor.launcher.accent
        fontFamily: overview.editor.launcher.fontFamily
        fontSize: Style.font.bodySmall
        Accessible.role: Accessible.Button
        Accessible.name: "Jump to " + text
        Accessible.onPressAction: clicked()
        onActiveFocusChanged: if (activeFocus) overview.editor.cursor = -1
        onClicked: overview.editor.jumpToSection(modelData.index)
        Keys.forwardTo: [saveKeys]
        Keys.onPressed: function(e) {
          const key = Util.readingKey(e)
          if (overview.editor.backtab(e)) {
            if (index > 0) overview.focusJump(index - 1)
            else overview.editor.focusSave()
          } else if (key === Qt.Key_Tab || key === Qt.Key_Down || key === Qt.Key_Right) {
            if (!overview.focusJump(index + 1)) overview.editor.move(1)
          } else if (key === Qt.Key_Up || key === Qt.Key_Left) {
            overview.focusJump(Math.max(0, index - 1))
          } else return
          e.accepted = true
        }
      }
    }
  }

  // Ctrl+Enter belongs to the form, before the kit button's Return handler.
  Item {
    id: saveKeys
    Keys.onPressed: function(e) {
      if ((e.modifiers & Qt.ControlModifier) && (e.key === Qt.Key_Return || e.key === Qt.Key_Enter)) {
        overview.editor.submit()
        e.accepted = true
      }
    }
  }
}
