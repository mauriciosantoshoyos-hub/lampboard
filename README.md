# Lampboard

Turns the Akai APC mini mk2 into a launcher and shortcut deck, on Linux (X11) and macOS 13 or later.

What it does and why is in the spec, one folder up: `lampboard-spec.md`, with the details in `lampboard-detailed-spec.md`. Choices made while building it are in [docs/decisions.md](docs/decisions.md), along with what still has to be checked on real hardware.

## Install

**Guix**

    guix package -f guix.scm

**Mac** (13 or later):

1. Run `xcode-select --install`, unless you have Xcode.
2. Install [Go](https://go.dev/dl) and [Python](https://www.python.org/downloads/macos) with their own installers. Homebrew works too, but not well on Intel Macs any more.
3. Open a new terminal here, and run `make install-mac`.

It builds the app, puts it in Applications and opens it. Turn it on under System Settings > Privacy & Security > Accessibility, or pads that send keys won't work. After an update, run `make install-mac` again, and allow it again too: [packaging/macos/build.sh](packaging/macos/build.sh) says how a certificate avoids that.

**Other Linux:** `make install`. You need Go, the ALSA headers, Python 3.11 with PySide6 and python-xlib.

## Run it

Lampboard is two programs. The **Daemon** (`lampboard-daemon`) runs in the background and does the work. The **Editor** (`lampboard-editor`) is the window where you set up the controller. You can close the Editor and the pads keep working.

**First time:** plug in the controller, then run

    lampboard-editor

It walks you through setup. Press **Start It Now** to start the Daemon, then **Scan System** to set up a few pads.

**Help:** press **Help** in the Editor, or F1. It explains the pads, colors, layers, faders and commands.

**To update, on Guix:**

    ./start.scm

It gets the newest code, installs it and restarts the Daemon. If a step fails, it stops there and says why. Then close the Editor and open it again.

**Ready-made pads, or starting over:** in the Editor, open Settings and press **Reset to Defaults**, or run `lampboard reset`. It puts your apps on the pads by kind, and gives each of them a layer of its own. i3, macOS, browsers, kitty, Alacritty, Emacs, gVim, Blender and PCManFM come with ready-made pads there, and the other layers start empty. It asks first, replaces your setup and settings, and keeps a backup. App files you added yourself go too, but start at login and the theme stay. You can also reset only the pads.

- **Drag a pad** in the Editor to move it, or drop it on another one to swap them. **Right-click** one to copy, paste, test or delete it. Then press Save, or Cancel to undo every change since the last save.
- **Drag a layer's tab** to change the order of the layers. The Default Layer always comes first, and there's nothing to save.
- **To copy, swap or clear whole rows,** right-click the swatch to a row's left. Pasting puts the row that was there on the clipboard, which is shown above the controller.
- **To color a whole row,** click the swatch to its left. Pick a color, and whether it fades left to right or right to left. The empty swatch takes the row's color away, so you can color its pads one by one. **Color Every Row** does them all. A pad also has 8 shades of its own to pick from.
- **A fader can change the volume, scroll, or be a range.** A range turns the fader into numbers, 0 to 255 or whichever you set, with decimals if you want. It types them into the box you clicked in an app, or puts them in a command in place of `{value}`.
- **The button over a fader** mutes a volume fader's output, or turns a scroll fader off and on.
- **App layers** show by themselves when that app is in front. An app you put on a pad gets one too, unless you untick the box. Take its last pad away, and the Editor asks whether its layer should go as well.
- **To send a shortcut,** click a pad and press **Record a Shortcut**. Press the keys, then Done and Save.
- **An app that's already open** comes to the front when you press its pad.
- **To open another window instead,** press **Solo** first. While its light is on, every pad that launches an app does that. Press it again to go back.
- **Stop All Clips,** the button above Shift, turns MIDI Mode on and off. While its light is on, Lampboard leaves the whole controller to your music software.
- **Shift** opens the Editor from any app.
- **To close the window in front,** give a pad the Action Type **Close Window**. On the bottom row, it works in every app.
- **Empty pads on an app's layer** are dark and do nothing. To let the Default Layer show through, pick **Same as the Default Layer** for a pad, or click a row's swatch and press **Show the Default Layer Here**. A layer with no pads at all isn't used, so the controller keeps showing the Default Layer.
- **The i3 and macOS layers** have pads for desktops and windows. The pad named i3 or macOS opens them. Press it again, or Clip Stop, to go back.
- **To switch desktops on a Mac,** turn on Switch to Desktop 1, and the others you use, in System Settings, under Keyboard > Keyboard Shortcuts > Mission Control. macOS leaves them off, and only lists desktops you already have. The Editor marks the pads that won't work until then.
- **Save Layout as PDF**, also in Settings, makes one page per layer to print.

**Control the Daemon:**

    lampboard start
    lampboard stop
    lampboard restart     # after an update
    lampboard status

`lampboard-daemon` runs it in the terminal instead, until you press Ctrl+C.

**Start it at login**, one of:

- **i3:** add `exec --no-startup-id lampboard-daemon` to your i3 config.
- **Guix Home:** use the service in [packaging/guix/lampboard-home.scm](packaging/guix/lampboard-home.scm).

### Commands

| Command | What it does |
|---|---|
| `lampboard-editor` | opens the Editor, or brings it to the front if it's already open |
| `lampboard-editor --setup-if-needed` | opens it only if setup hasn't been done |
| `lampboard-editor --version` | prints the version |
| `lampboard start`, `stop`, `restart` | starts or stops the Daemon in the background. If Guix Home or systemd looks after it, they use that |
| `lampboard status` | says how it's doing, such as "Controller not connected" |
| `lampboard doctor` | checks everything, from the controller's plug to its lights, and says what's wrong |
| `lampboard reload` | makes the Daemon read your files again, after you edit them by hand |
| `lampboard reset` | starts over with the default pads and settings, the same as Reset to Defaults. It asks first and keeps a backup. `--pads-only` keeps your settings, and `--yes` skips the question |
| `lampboard-daemon` | runs the Daemon in this terminal |
| `lampboard-daemon --simulate SOCKET` | runs it with a pretend controller, for testing |
| `lampboard-daemon --version` | prints the version |
| `lampboard-lock` | locks the screen with i3lock, so Lampboard knows not to type into it |

All but `lampboard-lock` also take `--help`.

### Files

| What | Where |
|---|---|
| Your setup | `~/.config/lampboard/apc-mini-mk2/`, one file for each app, and `default.json` |
| Backups of it | `backups/` in that folder |
| Settings | `~/.config/lampboard/settings.json` |
| Logs | `~/.local/state/lampboard/daemon.log` and `editor.log` |

### Adding or changing an app by hand

Your setup is a folder with one file for each app. To add an app, drop its file in, then run `lampboard reload`:

    cp shared/data/apps/blender.json ~/.config/lampboard/apc-mini-mk2/
    lampboard reload

Changing a file works the same way. The Editor shows the change when you switch back to it.

**If a file has a mistake,** it's still loaded, and `lampboard reload` says what's wrong. A mistake in one pad turns that pad red. Any other mistake turns all of that app's pads red.

[shared/data/apps](shared/data/apps/README.md) explains what goes in a file.

### Optional, on Linux

- **Volume:** needs `pactl`, from the `pulseaudio` package. A volume fader changes the default output, or one you pick, such as a headset.
- **Tray icon on i3bar:** install `snixembed` and run it from your i3 config.
- **Screen lock:** put `exec --no-startup-id xss-lock -- lampboard-lock` in your i3 config, in place of any other `xss-lock` line. Lampboard then does nothing while the screen is locked.

### If it doesn't work

Run `lampboard doctor`. It lights every pad, shows every shade, asks what you see, and says what to do about each problem. For more, look at the last lines of `daemon.log`.

## Work on it

    guix shell -D -f guix.scm python-pytest python-pytest-qt python-hypothesis \
      python-jsonschema python-referencing python-mypy ruff
    make build     # into bin/
    make test      # every test
    make try       # run it with a pretend controller and throwaway settings

Google Drive doesn't keep the mark that makes a script runnable. After downloading, run `chmod +x tools/*.sh packaging/macos/build.sh` once.

| Folder | What's in it |
|---|---|
| `cmd/` | the programs: the Daemon, `lampboard` and `lampboard-lock` |
| `internal/core` | every rule of the Daemon, as one pure function over a State |
| `internal/shell`, `internal/platform` | the outer layer, and each system's code |
| `editor/` | the Editor |
| `shared/` | schemas, layout and everyday shortcuts, used by both programs |
| `shared/data/apps/` | one file for each app Lampboard knows, in the same form as your own setup. [How to add one](shared/data/apps/README.md) |
| `packaging/` | Guix, Linux and Mac packaging |

License: MIT.
