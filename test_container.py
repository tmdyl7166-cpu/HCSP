import sys
sys.path.insert(0, r'd:\A\HCSP')

from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv)

from app.ui.main_window import MainWindow

# Test 1: MainWindow with container=None
try:
    w = MainWindow(container=None)
    print("Test 1 PASS: MainWindow(container=None) works")
    w.close()
except TypeError as e:
    print(f"Test 1 FAIL: {e}")

# Test 2: MainWindow without arguments (backward compat)
try:
    w = MainWindow()
    print("Test 2 PASS: MainWindow() works (backward compat)")
    w.close()
except TypeError as e:
    print(f"Test 2 FAIL: {e}")