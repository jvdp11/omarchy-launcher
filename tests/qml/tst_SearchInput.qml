import QtQuick
import QtTest
import "../.." as Launcher

Item {
  width: 400
  height: 100
  property int moves: 0

  Item {
    id: keys
    Keys.onPressed: function(event) {
      if (event.key === Qt.Key_Down) {
        moves++
        event.accepted = true
      }
    }
  }

  Launcher.SearchInput {
    id: input
    width: parent.width
    keyHandler: keys
  }

  TestCase {
    name: "SearchInput"
    when: windowShown

    function init() {
      input.text = "first second"
      input.cursorPosition = input.length
      input.forceActiveFocus()
      moves = 0
    }

    function test_homeEndAndEditingInPlace() {
      keyClick(Qt.Key_Home)
      compare(input.cursorPosition, 0)
      keyClick(Qt.Key_Delete)
      compare(input.text, "irst second")
      keyClick(Qt.Key_End)
      compare(input.cursorPosition, input.length)
      keyClick(Qt.Key_Left)
      keyClick(Qt.Key_Backspace)
      compare(input.text, "irst secod")
      compare(input.cursorPosition, input.length - 1)
    }

    function test_selectionAndLauncherNavigation() {
      keyClick(Qt.Key_Home, Qt.ShiftModifier)
      compare(input.selectedText, "first second")
      keyClick(Qt.Key_Backspace)
      compare(input.text, "")
      keyClick(Qt.Key_Down)
      compare(moves, 1)
    }
  }
}
