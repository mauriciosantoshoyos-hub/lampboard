# Lampboard

Turns the Akai APC mini mk2 into a launcher and shortcut deck, on Linux (X11) and macOS 13 or later.

What it does and why is in the spec, one folder up: `lampboard-spec.md`, with the details in `lampboard-detailed-spec.md`. Choices made while building it are in [docs/decisions.md](docs/decisions.md), along with what still has to be checked on real hardware.

## Install

**Guix**

    guix package -f guix.scm

To start it at login, use the Guix Home service in [packaging/guix/lampboard-home.scm](packaging/guix/lampboard-home.scm). For lock detection, lock the screen with `xss-lock -- lampboard-lock`. For the tray icon on i3bar, run `snixembed`.

**Mac:** build the app on a Mac with `make mac CERTIFICATE="..."`. [packaging/macos/build.sh](packaging/macos/build.sh) explains the certificate. macOS warns the first time it's opened: allow it in System Settings, under Privacy & Security.

**Other Linux:** `make install`. You need Go, the ALSA headers, Python 3.11 with PySide6 and python-xlib.

## Work on it

    guix shell -D -f guix.scm python-pytest python-pytest-qt python-hypothesis \
      python-jsonschema python-referencing python-mypy ruff
    make build     # into bin/
    make test      # every test
    make try       # run it with a pretend controller and throwaway settings

Google Drive doesn't keep the mark that makes a script runnable. After downloading, run `chmod +x tools/*.sh packaging/macos/build.sh` once.

| Folder | What's in it |
|---|---|
| `cmd/` | the programs: the Daemon, `lampboard reload` and `lampboard-lock` |
| `internal/core` | every rule of the Daemon, as one pure function over a State |
| `internal/shell`, `internal/platform` | the outer layer, and each system's code |
| `editor/` | the Editor |
| `shared/` | schemas, layout, shortcuts and translations, used by both programs |
| `packaging/` | Guix, Linux and Mac packaging |

License: MIT.
