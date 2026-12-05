import QtQuick
import QtQuick.Controls as Controls
import qs.Commons
import qs.Ui

// A form the backend describes: settings, a quicklink, a snippet, an alias.
// Field types: section, info, text, textarea, number, toggle, choice, link.
Item {
  id: view
  objectName: "launcherFormView"
  Keys.onPressed: function(event) {
    if (overview.item && view.activeFocus && view.backtab(event)) {
      view.focusSave()
      event.accepted = true
    } else if (overview.item && (event.key === Qt.Key_F6 || (view.activeFocus && view.cursor < 0
        && (event.key === Qt.Key_Tab || event.key === Qt.Key_Down)))) {
      flick.scrollTo(0)
      overview.item.focusJump(0)
      event.accepted = true
    } else if (launcher) launcher.handleKey(event)
  }

  property var launcher: null
  readonly property var form: launcher ? launcher.form : null
  readonly property bool isSettings: form?.id === "settings"
  readonly property var fields: form ? (form.fields || []) : []
  property var values: ({})
  property int cursor: -1
  readonly property int rowH: Math.max(Style.space(40), Style.font.body + Style.spacing.controlPaddingY * 2 + Style.space(14))

  function focusable(i) {
    var f = fields[i]
    return !!f && f.type !== "section" && f.type !== "info"
  }

  function backtab(event) {
    return event.key === Qt.Key_Backtab || (isSettings && event.key === Qt.Key_Tab && (event.modifiers & Qt.ShiftModifier))
  }

  function begin() {
    var v = {}
    for (var i = 0; i < fields.length; i++) if (fields[i].key) v[fields[i].key] = fields[i].value
    values = v
    cursor = -1
    if (isSettings) {
      flick.scrollTo(0)
      forceActiveFocus()
      return
    }
    move(1)
    if (cursor < 0) forceActiveFocus()
  }

  function setValue(key, value) {
    var v = Object.assign({}, values)
    v[key] = value
    values = v
  }

  function move(delta) {
    var i = cursor
    for (var n = 0; n < fields.length; n++) {
      i += delta
      if (i < 0 || i >= fields.length) {
        if (isSettings && i < 0 && overview.item) overview.item.focusJump(-1)
        else if (isSettings) focusSave()
        return
      }
      if (focusable(i)) break
    }
    if (!focusable(i)) return
    cursor = i
    var row = repeater.itemAt(i)
    if (row) {
      reveal(row)
      row.takeFocus()
    }
  }

  function reveal(item) {
    var y = item.mapToItem(column, 0, 0).y
    if (y < flick.contentY) flick.scrollTo(y - Style.space(28))
    else if (y + item.height > flick.contentY + flick.height) flick.scrollTo(y + item.height - flick.height + Style.space(8))
  }

  function focusSave() {
    if (!saveButton.enabled) return
    saveButton.forceActiveFocus()
    reveal(saveButton)
  }

  function jumpToSection(index) {
    var heading = repeater.itemAt(index)
    if (!isSettings || !heading || heading.f.type !== "section") return
    flick.scrollTo(heading.y)
    for (var i = index + 1; i < fields.length && fields[i].type !== "section"; ++i) {
      if (!focusable(i)) continue
      var row = repeater.itemAt(i)
      row.takeFocus()
      reveal(row)
      return
    }
  }

  function submit() {
    if (!form || !launcher.opened || launcher.page !== "form" || launcher.submitting) return
    var payload = values
    if (isSettings || form.id === "sources") {
      payload = { _original: {} }
      for (var i = 0; i < fields.length; i++) {
        var f = fields[i]
        if (!f.key || !Object.prototype.hasOwnProperty.call(values, f.key) || values[f.key] === f.value) continue
        payload[f.key] = values[f.key]
        payload._original[f.key] = f.value
      }
    }
    if (!launcher.send({ op: "submit", form: form.id, values: payload }))
      launcher.showToast("Launcher is reconnecting; try again", true)
  }

  function cycle(f, delta) {
    var opts = f.options || []
    if (opts.length === 0) return
    var idx = 0
    for (var i = 0; i < opts.length; i++) if (opts[i].value === values[f.key]) idx = i
    setValue(f.key, opts[(idx + delta + opts.length) % opts.length].value)
  }

  function activate(f) {
    if (f.type === "toggle") setValue(f.key, !values[f.key])
    else if (f.type === "choice") cycle(f, 1)
    else if (f.type === "link") launcher.send({ op: "run", id: f.item, action: "default", arg: null })
    else move(1)
  }

  // Keys every field shares; text fields pass the rest on to typing.
  function navKey(event, f, multiline) {
    var ctrl = event.modifiers & Qt.ControlModifier
    var enter = event.key === Qt.Key_Return || event.key === Qt.Key_Enter
    if (event.isAutoRepeat && ((enter && (!multiline || ctrl)) || (ctrl && event.key === Qt.Key_S))) return true
    if (event.key === Qt.Key_Escape) { launcher.back(); return true }
    if (ctrl && (event.key === Qt.Key_S || enter)) { submit(); return true }
    if (backtab(event)) { move(-1); return true }
    if (event.key === Qt.Key_Tab) { move(1); return true }
    if (!multiline && event.key === Qt.Key_Down) { move(1); return true }
    if (!multiline && event.key === Qt.Key_Up) { move(-1); return true }
    if (!multiline && enter) {
      if (f.type === "text" || f.type === "number") move(1)
      else activate(f)
      return true
    }
    if (f.type === "choice" && (event.key === Qt.Key_Left || event.key === Qt.Key_Right)) {
      cycle(f, Util.readingKey(event) === Qt.Key_Left ? -1 : 1)
      return true
    }
    if ((f.type === "toggle" || f.type === "choice") && event.key === Qt.Key_Space) { activate(f); return true }
    return false
  }

  Flickable {
    id: flick
    objectName: view.isSettings ? "launcherSettingsScroll" : ""
    anchors.fill: parent
    contentWidth: width
    contentHeight: column.implicitHeight + Style.space(8)
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    function scrollTo(y) {
      cancelFlick()
      contentY = Math.max(0, Math.min(contentHeight - height, y))
    }

    Controls.ScrollBar.vertical: Controls.ScrollBar {
      id: scrollBar
      parent: view
      x: I18n.rightToLeft ? 0 : Math.max(0, view.width - width)
      width: Style.space(10)
      height: view.height
      padding: Style.space(2)
      policy: view.isSettings && flick.contentHeight > flick.height ? Controls.ScrollBar.AlwaysOn : Controls.ScrollBar.AlwaysOff
      background: null
      contentItem: Rectangle {
        radius: Style.cornerRadius
        color: Util.alpha(view.launcher.foreground, scrollBar.pressed || scrollBar.hovered ? 0.6 : 0.25)
      }
    }

    Column {
      id: column
      anchors.left: parent.left
      width: Math.max(0, flick.width - (view.isSettings ? scrollBar.width + Style.spacing.sm : 0))
      spacing: Style.spacing.xs

      Loader {
        id: overview
        width: column.width
        active: view.isSettings
        visible: active
        sourceComponent: SettingsOverview { editor: view }
      }

      Repeater {
        id: repeater
        model: view.fields

        delegate: Item {
          id: fieldRow
          required property var modelData
          required property int index
          readonly property var f: modelData
          readonly property bool current: index === view.cursor
          readonly property bool isText: f.type === "text" || f.type === "number" || f.type === "textarea"
          readonly property real mainH: view.isSettings
            ? Math.max(view.rowH, label.implicitHeight + 2 * Style.spacing.md,
                       f.type === "choice" ? choice.implicitHeight + 2 * Style.spacing.md : 0)
            : view.rowH

          width: column.width
          objectName: view.isSettings ? "launcherSettingsField:" + (f.key || f.label) : ""
          height: f.type === "section" ? (view.isSettings ? heading.implicitHeight + Style.space(25) : Style.space(30))
            : f.type === "info" ? infoText.implicitHeight + Style.space(10)
            : f.type === "textarea" ? Style.space(130) + (hintText.visible ? hintText.implicitHeight : 0)
            : mainH + (hintText.visible ? hintText.implicitHeight + Style.space(2) : 0)

          function takeFocus() {
            view.cursor = fieldRow.index
            if (f.type === "text" || f.type === "number") lineField.forceActiveFocus()
            else if (f.type === "textarea") areaField.forceActiveFocus()
            else keyTaker.forceActiveFocus()
          }

          Item {
            id: keyTaker
            Keys.onPressed: function(event) { if (view.navKey(event, fieldRow.f, false)) event.accepted = true }
          }

          // Section heading
          Rectangle {
            visible: view.isSettings && fieldRow.f.type === "section"
            anchors.left: parent.left
            anchors.right: parent.right
            y: Style.spacing.lg
            height: Style.spacing.hairline
            color: Util.alpha(view.launcher.foreground, 0.2)
          }

          Text {
            id: heading
            visible: fieldRow.f.type === "section"
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: Style.space(10)
            anchors.bottom: parent.bottom
            anchors.bottomMargin: Style.space(4)
            text: fieldRow.f.label || ""
            color: view.isSettings ? view.launcher.foreground : view.launcher.selectedText
            font.family: view.launcher.fontFamily
            font.pixelSize: view.isSettings ? Style.font.title : Style.font.caption
            font.weight: Font.Bold
            font.capitalization: view.isSettings ? Font.MixedCase : Font.AllUppercase
            wrapMode: view.isSettings ? Text.Wrap : Text.NoWrap
            Accessible.role: view.isSettings ? Accessible.Heading : Accessible.StaticText
          }

          Text {
            id: infoText
            visible: fieldRow.f.type === "info"
            textFormat: Text.PlainText
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: Style.space(10)
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            text: (fieldRow.f.label || "") + (fieldRow.f.hint ? "\n" + fieldRow.f.hint : "")
            color: view.launcher.foreground
            opacity: 0.6
            wrapMode: Text.Wrap
            font.family: view.launcher.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          // A field: highlight, label on the left, control on the right.
          Rectangle {
            id: frame
            visible: view.focusable(fieldRow.index)
            anchors.fill: parent
            radius: view.launcher.cornerRadius
            color: fieldRow.current ? view.launcher.selectedBackground : "transparent"

            MouseArea {
              anchors.fill: parent
              onClicked: {
                fieldRow.takeFocus()
                if (!fieldRow.isText) view.activate(fieldRow.f)
              }
            }

            Text {
              id: label
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.leftMargin: Style.space(10)
              y: (fieldRow.mainH - height) / 2
              width: fieldRow.f.type === "link" ? parent.width - Style.space(40)
                : view.isSettings ? Math.max(0, control.x - x - Style.spacing.md) : parent.width * 0.38
              text: (fieldRow.f.label || "") + (fieldRow.f.type === "link" ? "  ›" : "")
              color: fieldRow.current ? view.launcher.selectedText : view.launcher.foreground
              font.family: view.launcher.fontFamily
              font.pixelSize: Style.font.body
              font.weight: fieldRow.current ? Font.Medium : Font.Normal
              wrapMode: view.isSettings ? Text.Wrap : Text.NoWrap
              elide: Text.ElideRight
            }

            Text {
              id: hintText
              visible: !!fieldRow.f.hint && fieldRow.f.type !== "info"
              textFormat: Text.PlainText
              anchors.left: parent.left
              anchors.leftMargin: Style.space(10)
              anchors.right: parent.right
              anchors.rightMargin: Style.space(10)
              anchors.bottom: parent.bottom
              anchors.bottomMargin: Style.space(5)
              text: fieldRow.f.hint || ""
              color: view.launcher.foreground
              opacity: view.isSettings ? 0.72 : 0.45
              wrapMode: Text.WordWrap
              font.family: view.launcher.fontFamily
              font.pixelSize: Style.font.caption
            }

            Item {
              id: control
              anchors.right: parent.right
              anchors.rightMargin: Style.space(10)
              y: fieldRow.f.type === "textarea" ? view.rowH * 0.85 : 0
              width: fieldRow.f.type === "textarea" ? parent.width - Style.space(20)
                : view.isSettings && fieldRow.f.type === "toggle" ? toggle.implicitWidth : parent.width * 0.58
              height: fieldRow.f.type === "textarea" ? Style.space(130) - view.rowH * 0.85 - Style.space(4) : fieldRow.mainH

              TextField {
                id: lineField
                visible: fieldRow.f.type === "text" || fieldRow.f.type === "number"
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                foreground: view.launcher.foreground
                accent: view.launcher.accent
                font.family: view.launcher.fontFamily
                hasCursor: fieldRow.current
                inputMethodHints: fieldRow.f.type === "number" ? Qt.ImhDigitsOnly : Qt.ImhNone
                validator: fieldRow.f.type === "number" ? numberValidator : null
                text: fieldRow.f.key && view.values[fieldRow.f.key] !== undefined ? String(view.values[fieldRow.f.key]) : ""
                onTextEdited: view.setValue(fieldRow.f.key, fieldRow.f.type === "number" ? (parseInt(text) || 0) : text)
                onActiveFocusChanged: if (activeFocus) view.cursor = fieldRow.index
                Keys.priority: Keys.BeforeItem
                Keys.onPressed: function(event) { if (view.navKey(event, fieldRow.f, false)) event.accepted = true }
                IntValidator { id: numberValidator; bottom: fieldRow.f.min || 0; top: fieldRow.f.max || 99999 }
              }

              Controls.ScrollView {
                visible: fieldRow.f.type === "textarea"
                anchors.fill: parent

                Controls.TextArea {
                  id: areaField
                  wrapMode: TextEdit.Wrap
                  textFormat: TextEdit.PlainText
                  color: view.launcher.foreground
                  selectionColor: Util.alpha(view.launcher.accent, 0.35)
                  font.family: view.launcher.fontFamily
                  font.pixelSize: Style.font.body
                  text: fieldRow.f.key && view.values[fieldRow.f.key] !== undefined ? String(view.values[fieldRow.f.key]) : ""
                  onTextChanged: if (fieldRow.f.type === "textarea" && activeFocus) view.setValue(fieldRow.f.key, text)
                  onActiveFocusChanged: if (activeFocus) view.cursor = fieldRow.index
                  Keys.priority: Keys.BeforeItem
                  Keys.onPressed: function(event) { if (view.navKey(event, fieldRow.f, true)) event.accepted = true }
                  background: BorderSurface {
                    color: Style.controlFill(areaField.activeFocus, fieldRow.current, view.launcher.foreground, view.launcher.accent)
                    borderSpec: Border.controlSpec(areaField.activeFocus ? "focus" : "normal", view.launcher.foreground, view.launcher.accent)
                    radius: Style.cornerRadius
                  }
                }
              }

              ToggleSwitch {
                id: toggle
                visible: fieldRow.f.type === "toggle"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                checked: view.values[fieldRow.f.key] === true
                hasCursor: fieldRow.current
                foreground: view.launcher.foreground
                accent: view.launcher.accent
                onToggled: {
                  fieldRow.takeFocus()
                  view.activate(fieldRow.f)
                }
              }

              Row {
                id: choice
                visible: fieldRow.f.type === "choice"
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(10)

                Text {
                  id: prevChoice
                  textFormat: Text.PlainText
                  text: "‹"
                  color: view.launcher.foreground
                  opacity: fieldRow.current ? 0.7 : 0.25
                  font.family: view.launcher.fontFamily
                  font.pixelSize: Style.font.heading
                  MouseArea { anchors.fill: parent; anchors.margins: -6; onClicked: { fieldRow.takeFocus(); view.cycle(fieldRow.f, -1) } }
                }

                Text {
                  textFormat: Text.PlainText
                  anchors.verticalCenter: parent.verticalCenter
                  width: Math.max(0, Math.min(implicitWidth, control.width - prevChoice.width - nextChoice.width - 2 * choice.spacing))
                  elide: Text.ElideRight
                  wrapMode: view.isSettings ? Text.Wrap : Text.NoWrap
                  text: {
                    var opts = fieldRow.f.options || []
                    for (var i = 0; i < opts.length; i++) if (opts[i].value === view.values[fieldRow.f.key]) return opts[i].label
                    return String(view.values[fieldRow.f.key] || "")
                  }
                  color: fieldRow.current ? view.launcher.selectedText : view.launcher.foreground
                  font.family: view.launcher.fontFamily
                  font.pixelSize: Style.font.body
                }

                Text {
                  id: nextChoice
                  textFormat: Text.PlainText
                  text: "›"
                  color: view.launcher.foreground
                  opacity: fieldRow.current ? 0.7 : 0.25
                  font.family: view.launcher.fontFamily
                  font.pixelSize: Style.font.heading
                  MouseArea { anchors.fill: parent; anchors.margins: -6; onClicked: { fieldRow.takeFocus(); view.cycle(fieldRow.f, 1) } }
                }
              }
            }
          }
        }
      }

      Item {
        width: column.width
        height: view.rowH

        Button {
          id: saveButton
          objectName: view.isSettings ? "launcherSettingsSave" : ""
          anchors.right: parent.right
          anchors.rightMargin: Style.space(10)
          anchors.verticalCenter: parent.verticalCenter
          text: view.launcher.submitting ? "Working…" : (view.form && view.form.submit) || "Save"
          enabled: !view.launcher.submitting
          focusable: view.isSettings
          bordered: true
          foreground: view.launcher.foreground
          accent: view.launcher.accent
          onActiveFocusChanged: if (view.isSettings && activeFocus) view.cursor = view.fields.length
          onClicked: view.submit()
          Keys.onPressed: function(e) {
            if (!view.isSettings) return
            if (view.backtab(e) || e.key === Qt.Key_Up) {
              view.move(-1)
            } else if (e.key === Qt.Key_Tab || e.key === Qt.Key_Down) {
              if (overview.item) overview.item.focusJump(0)
            } else return
            e.accepted = true
          }
        }
      }
    }
  }
}
