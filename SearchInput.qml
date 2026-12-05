import QtQuick

// Keep native caret, selection and IME behavior. The launcher handles only
// its own navigation and actions before Qt processes ordinary text editing.
TextInput {
  id: input

  property Item keyHandler: null

  focus: true
  clip: true
  selectByMouse: true
  Keys.priority: Keys.BeforeItem
  Keys.forwardTo: keyHandler ? [keyHandler] : []
  Keys.onPressed: function(event) {
    if (event.modifiers & (Qt.AltModifier | Qt.MetaModifier)) event.accepted = true
  }
}
