# lampboard-editor

The window where controls are set up. The spec is `lampboard-detailed-spec.md`.

    python3 -m lampboard_editor      # from this folder; needs PySide6 and, on Linux, python-xlib
    QT_QPA_PLATFORM=offscreen python3 -m pytest
    mypy && ruff check .

`tests/test_real_daemon.py` runs both programs on a throwaway desktop. It needs Go, Xvfb, i3, xterm, xdotool and xprop.
