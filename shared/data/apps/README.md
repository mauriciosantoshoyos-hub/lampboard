# Apps

Every app Lampboard knows has its own file here. Your own setup, in `~/.config/lampboard/apc-mini-mk2/`, is made of the same files.

**To add an app for yourself,** copy a file that's close to it into your setup, change it, and run `lampboard reload`. It says what's wrong, if anything.

**To add one for everyone,** put it here, and check it:

    cd editor && python3 -m pytest tests/test_apps.py

No other file has to change. Good ones to copy:

- [thunar.json](thunar.json): just a pad that launches the app
- [gimp.json](gimp.json): also changes the keys of an everyday shortcut
- [blender.json](blender.json): has shortcuts and pads of its own
- [kitty.json](kitty.json): is on both Linux and Mac
- [i3.json](i3.json): has pads that run commands

## A small example

```json
{
  "name": "Zathura",
  "kind": "office",
  "linux": {
    "id": "org.pwmt.zathura.desktop",
    "shortcuts": {
      "Zathura: Contents": "Tab"
    },
    "translations": {
      "Zoom In": { "keys": "plus" },
      "Cut": { "unavailable": true }
    },
    "layer": [
      { "color": "sky", "shortcuts": ["Zathura: Contents", "Zoom In"] }
    ]
  }
}
```

## Fields

| Field | What it is |
|---|---|
| `name` | the app's name |
| `kind` | `browser`, `terminal`, `editor`, `graphics`, `office`, `files`, `mail` or `music`. Apps of one kind sit together. `window_manager` is only for i3 and macOS itself |
| `linux`, `mac` | the rest, for each system. Leave out one the app isn't on |
| `schema` | the version of this format. Leave it out, or write 1 |

In `linux` and `mac`, only `id` is needed:

| Field | What it is |
|---|---|
| `id` | on Linux, the name of its `.desktop` file. On a Mac, its bundle ID |
| `shortcuts` | shortcuts only this app has. Start each name with the app's name, as in `Blender: Move` |
| `translations` | everyday shortcuts that this app does differently: other `keys`, or `unavailable` |
| `layer` | its pads, a row at a time from the second row down: up to 6 rows of 8. Each row has a `color`, and `shortcuts` or `commands` |
| `mappings` | in place of `layer`: every pad, button and fader on its own, each with a `control`, an `action` and maybe a `color`. This is what the Editor writes when you change something |

- **The fourth row** is always purple with Zoom In, Zoom Out and Reset Zoom, in that order, in every app that can zoom. Put anything else on another row.
- **Everyday shortcuts,** such as Copy and New Tab, are in [shortcuts-linux.json](../shortcuts-linux.json) and [shortcuts-mac.json](../shortcuts-mac.json). A file can use those and its own, but not another app's.
- **Keys** are written like in Emacs: `C-` is Ctrl, `M-` is Alt, `S-` is Shift and `s-` is Super or Cmd. `C-x C-s` is two in a row. Key names are in [keysyms.json](../keysyms.json).
- **Empty pads** are off while the app is in front. In `mappings`, `"action": { "type": "default_layer" }` has a pad do what it does on the Default Layer.
- **Colors** are the ones in the Editor. Add a number from 2 to 8 for a paler shade, as in `sky-5`. The colors are listed in [the controller's layout](../layouts/apc-mini-mk2.json).

The full rules are in [app.v1.schema.json](../../schema/app.v1.schema.json).

In your own setup, `default.json` is the Default Layer. Its `id` is `default`.

## Two files for one app

Only the first by name is used, and `lampboard reload` says so.
