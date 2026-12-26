# Decisions and open checks

Choices made while building Lampboard from the spec, and what hasn't been tried yet. Milestones 1 to 4 are built. Milestone 5, the public release, isn't.

## Where this differs from the detailed spec

- **MIDI on Linux talks to the ALSA sequencer directly, not through RtMidi.** RtMidi doesn't report a controller being plugged in or out, and the spec needs that. It's also one library less to package.
- **One new Link message, `request_accessibility`.** Setup has to put Lampboard in the Mac's Accessibility list, and only the Daemon can ask for that.
- **`lampboard-daemon --login-item on|off|status`** is new, for the Mac. Only the main app may register itself to start at login, so the Editor runs this.
- **`lampboard` also has `start`, `stop`, `restart`, `status`, `reset` and `doctor`.** The spec only has `reload`.
- **Four new log events on Linux,** for when the controller can't be used: `midi.unavailable`, `controller.not_found`, `controller.busy` and `controller.send_failed`. The middle two list MIDI port names.

- **A new Action, Show Layer,** opens a layer until its Pad or Clip Stop is pressed. i3 needs it: it's never the app in front, so its layer, `i3`, can't open by itself.
- **Solo opens another window.** An app that's open comes to the front, as in the spec. While Solo's light is on, Launch App Pads start it again instead. It's the only thing that decides this, so the controller always shows what a press will do. Pads had a setting of their own for it before, `new_window`. A setup that still has it isn't refused, but it does nothing, and it's gone after the next save. A test in the Editor brings the app to the front. Solo is off again after the Daemon restarts, and can't be mapped any more, the same as the button for MIDI Mode. Some apps only ever have one window, and decide for themselves. New log events: `new_window.on` and `new_window.off`.
- **The Mac has a Layer like i3's,** `macos`, with Pads for desktops and windows. macOS gives apps no way to switch to a desktop, so the Pads send its own keyboard shortcuts. The ones that go straight to a desktop are off until the person turns them on. The Editor asks macOS which are on (`defaults export com.apple.symbolichotkeys -`) when it opens and when its window comes to the front. It marks the Pads that won't work, says what to do, and opens the right settings, but it never changes them. The Daemon doesn't check, so such a Pad is still lit on the controller. A Mac that was set up before this is offered the Layer once.
- **MIDI Mode** is new, on the button that says Stop All Clips. While it's on, Lampboard does nothing with the controller, and sends no lights but that button's own, so music software can use both. It isn't a Layer: it stays on whatever app is in front, in the Editor, and while Paused. It's off again after the Daemon restarts. That button can't be mapped any more. An Action a setup still has on it is left out, not reported as a mistake. New log events: `midi_mode.on` and `midi_mode.off`.
- **Shift by itself opens the Editor,** or brings it to the front. In the spec it's held while pressing a control, to open the Editor on that one. Held or not, it changes nothing about the other controls.
- **A new Action for Faders, Range,** turns the Fader's place into a number from `min` to `max`, 0 to 255 unless they're set, with up to 4 `decimals` for apps like Blender, where a color goes from 0 to 1. It isn't a joystick, so it has no Dead Zone, and the scroll switch and the Fader Button don't affect it. It types the number and then selects it with Shift and Left, so that the next one takes its place. It never sends Backspace, so it can't delete anything of yours. With `send_to` set to `command`, it runs `command` with `{value}` filled in, one at a time, and always ends with the newest number. Nothing is sent until the Fader moves. An import lists its commands along with the others.
- **A new Action, Close Window,** has the window manager close the window in front, the way its close button does, so an app can still ask about unsaved work. It never closes the Editor. On the Mac it presses the close button through Accessibility.
- **Run Command can have a `name`,** which is what the Pad shows. i3's Pads run `i3-msg`, so they don't depend on your own key bindings.
- **Starter Mappings** keep apps of the same kind together and can use two rows. Browsers, kitty, Alacritty, Emacs, Blender and i3 get ready-made layers. The other apps get an empty layer. Reset to Defaults puts them in place of a setup that's already there.
- **A Help window** is new, opened with Help or F1. It says what everything does, one topic at a time. The spec has none.
- **Reset to Defaults** in Settings and `lampboard reset` do the same thing, with the same code: `lampboard reset` runs `lampboard-editor --reset`, because the Editor is what knows the installed apps. It starts from an empty folder, so files you added go too, with a backup. Start at login and the theme stay.
- **Zoom is in the same place in every ready-made layer:** the fourth row, in purple. gVim is the exception, because it has no zoom keys. In Blender, Reset Zoom shows the whole scene.
- **Every app has its own file** in `shared/data/apps`, with its kind, shortcuts, translations and ready-made Pads. The spec has one `starter-apps.json` and one `translations.json` for all of them. A file only uses the everyday shortcuts and its own, so it can be changed without looking at any other. For the same reason there's no order of preference to keep up: in each kind, apps with ready-made Pads come first, then by name.
- **A setup is a folder,** `apc-mini-mk2/`, with one file for each app and `default.json`, in the same form as `shared/data/apps`. The spec has one file for the whole setup. A file can be dropped in, and works after `lampboard reload`. The Editor turns an old single file into the folder, and keeps the old one as a backup. Until then the Daemon still reads it.
- **A file with a mistake is loaded all the same,** and what's wrong with it is red. The spec turns down the whole Config. A mistake in one Pad turns that Pad red, and any other mistake turns all of the app's Pads red, because they can't be trusted. The Status Light is amber and says why. The Editor never writes to a file that it can't use, unless you press Start fresh or Restore last backup.
- **Saving only writes the files that changed,** and backs up those. Backups are in `apc-mini-mk2/backups/`.
- **The Editor looks at the files again** when its window comes to the front, unless there are unsaved changes.
- **Every Volume or Scroll Fader has its own dead zone and max speed.** The spec has one of each for all of them, and those are still what a Fader starts with: 13% either side of the middle (56 to 72) and 40 steps a second. In the setup they're `dead_zone` (2 to 50) and `max_speed` (2 to 100).
- **A Volume Fader can have its own output,** as `device`, on Linux only. Without one it changes the default output, as in the spec. While that output isn't connected, the Fader does nothing. A Bluetooth output is known by its address, because the rest of its name changes, such as during a call.
- **A Control can be dragged** to another one of the same kind, on the same Layer. If that one is set, the two swap. It's an edit like any other, so it isn't kept until Save, and several can be made before saving.
- **Every app that the Default Layer launches has its own Layer.** It's made on Save, unless the box for it is unticked, and once for a setup from before this. A Layer that's deleted doesn't come back. When an app's last Pad goes, a pop-up offers to remove its Layer too.
- **The System Row has no Mute Pad to start with.** The spec has one as the seventh. The Button over a Volume Fader does it now, so that Pad is left free. A setup that already has it keeps it.
- **The Button over a Volume Fader mutes** that Fader's output, on Linux only, and is lit while it's muted. In the spec it does nothing there. The Daemon follows the sound server with `pactl subscribe`, so the light is also right when something else mutes the output.
- **A whole row can be copied and pasted,** from the menu of its swatch. The row that was replaced goes on the clipboard, unless it was empty, so the copied row can still be pasted again. The clipboard is always shown above the controller.
- **A Control can be copied, pasted, tested and deleted** from its menu, or with the usual keys, also from one Layer to another.
- **An empty Pad on an app's Layer is off.** In the spec it does what the Default Layer says, which made Pads appear that nobody had put there, such as after moving one. An Action of its own, `default_layer`, has a Pad do what the Default Layer says. Faders, Buttons and the System Row still do that by themselves, and so does the Pad that opened the Layer, because it also closes it.
- **A Layer without any Pads isn't used for the Pads,** so an app that has only an empty Layer doesn't turn the controller dark. The Editor shows it empty.
- **Every color has 8 shades,** from the color itself to a very pale one. The spec has only the 12 colors. White has no paler ones, so its shades get darker. A shade is part of the color's name: `sky-2` to `sky-8`. Buttons can only do one color, so they have none.
- **A row's color isn't stored.** Its swatch in the Editor sets the shade of each Pad by its column, and is worked out from the Pads again when it's shown. A Pad that's added to a row like that gets the shade for its place. A row can also be set to None. The Editor remembers that in its own settings, not in the setup, because the Pads' colors don't change.
- **LibreOffice** can get Pads that launch it too, as the kind `office`.
- **Record takes over the keyboard,** so i3 can't act on a combo that's being recorded. A combo can also be pressed one key at a time. Because of that, a modifier on its own is only recorded once Done is pressed.
- **Save Layout as PDF** is new, in Settings.
- **The Layer tabs have their own row,** and scroll when there are many. All but the Default Layer's can be dragged into another order. The Editor remembers it in its own settings, not in the setup, because the Daemon doesn't need it. So it's kept at once, without Save, and Reset to Defaults leaves it alone. New Layers go last. The order is also used in the PDF and in the list of Layers for a Pad.

## Where the skills and the spec disagree

The spec won each time.

- Log backups are named by timestamp, as in the spec and the `logging` skill. The older `lampboard-logging` skill numbers them (`daemon.log.001`).
- The Daemon never watches the Config for changes, and keeps no last-good copy on disk. The daemon skills ask for both.
- The Link allows 4 MiB a line, not the 64 KB in the `daemon` skill.

## Choices the spec leaves open

- **A small schema checker of our own,** once in Go and once in Python, instead of a library. The spec wants reasons in file order, without values, and lengths in bytes. The schema files are still real JSON Schema, and both checkers run on `shared/samples/cases.json`.
- **A Fader that's resting in the middle is ready at once** after it's disarmed. Otherwise a quick push right after switching apps would do nothing.
- **`C-/` can be typed with the character.** It's stored as `C-slash`.
- **Only keys that work alone or with Shift** count as on your keyboard on Linux. Ones that need AltGr don't.
- **More built-in shortcuts and translations** than the spec lists, for kitty and a few other terminals, GIMP and LibreOffice.
- **If `lampboard-lock` is stopped by a signal, it stops i3lock too.** Leaving the screen locked while saying it's unlocked would let Pads type into the password field.
- **Commands get `LAMPBOARD_COMMAND=1` in their environment,** so that after a crash a leftover one isn't mistaken for another program.
- **The held-key check on the Mac skips Caps Lock,** which reads as held for as long as it's on.
- **On Linux the Editor's own settings are in `editor.conf`,** next to the Config.

## Checked on real hardware

- **The port name on Linux** is "APC mini mk2 Control", on client "APC mini mk2". The Daemon connects to it in both directions.
- **Nothing is sent before the lights.** The detailed spec has the Daemon send a grid-mode message on every connect. On a real controller, that and Akai's introduction message together kept every Pad dark until it was plugged in again. Which of the two is to blame isn't known: the grid-mode one is the likelier, because Akai's document doesn't list it. Lights and presses work without either, so neither is sent.
  - **Shift with the 6th or 7th Button on the right** leaves the controller in its Drum or Note mode until it's pressed again. The Daemon then sends every light again.
  - **Fader positions aren't known until a Fader is moved,** because the controller only gives them in answer to the introduction. A Fader has to pass the middle once before it does anything.

## Not tried yet

Little here has been tried on a Mac, and little has been confirmed on the real controller.

- **The macOS Layer.** Whether the shortcuts are on, and the keys for them, follow what's known about macOS's settings file, not a test on a Mac. Keys that a real keyboard sends with the Fn flag, such as the arrows, now get it too, because macOS ignores Control and an arrow without it.
- **MIDI Mode with real music software.** Sharing the controller works through ALSA's sequencer. Software that opens it directly may find it busy.
- **Lights that go missing.** On a real controller, a Pad or two sometimes stayed dark after switching layers. The likely cause is messages it dropped, because it never says what it missed. Lights now go out 8 messages at a time instead of 24, and everything is sent twice more after a change, after 0.3 and 1.5 seconds. If a Pad still stays dark, the cause is something else.
- **Shades on the real controller.** They go out as Akai's RGB message (`F0 47 7F 4F 24`), because its built-in colors don't have them. Akai's document for the APC Key 25 mk2, which works alike, says to send the introduction first. That isn't done here, because it may be what kept the Pads dark. The plain color is sent just before each shade, so a Pad shows that if the shade is ignored. The message is only sent for Pads that have a shade. `lampboard doctor` checks this.

**The controller.** The numbers come from Akai's protocol document, except the one marked *.

- Every Pad, Button and Fader, and every color.
- The dim level: channel 1, which is 25%.
- \* The message the controller sends when its mode changes. It comes from other people's write-ups.

If a value is wrong, change `tools/make_data.py`, then run `make data` and rebuild.

**The Mac.** The Mac code was written on Linux. It builds and opens on an Intel MacBook Pro from 2018, with Xcode 15.4. What it does there hasn't been checked yet: go through the hands-on list in the detailed spec, and check these:

- Whether a self-signed app can register to start at login.
- Whether checking for held keys needs a permission of its own.
- Whether Shut Down and Reboot ask for permission.

**Guix.** `guix.scm` builds and installs on a real Guix machine. The Home service hasn't been tried yet. The package names were checked against Guix's source from December 9, 2026. Guix has no `github.com/jezek/xgb`, so `guix.scm` defines it. The code builds and passes its tests offline, the way Guix's Go build system does it.

**Linux.** These were tested against stand-ins only: real suspend, `xss-lock` with elogind, the tray on i3bar with `snixembed`, starting from Shepherd and systemd, and the 24-hour soak. A 6-minute soak passed, with no growth in memory or open files.
