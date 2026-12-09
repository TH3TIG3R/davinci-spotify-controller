# Spotify Controller for DaVinci Resolve

A small always-on-top window for Windows that controls the Spotify desktop app: play/pause, next/previous track, volume and mute.
When the Resolve timeline starts playing, the music pauses (or gets quieter), and when the timeline stops, the music plays again.

## Installation

1. You need Python 3 (3.8 or newer, 64-bit). If it isn't installed yet, get it from https://www.python.org/downloads/ and tick **Add python.exe to PATH** during setup.
2. Download or clone this repository and run **install.bat** (double-click it).
   The installer downloads the `pycaw` and `comtypes` packages, copies the controller, adds it to Resolve's menu and creates a desktop shortcut.
3. The controller opens when the installation finishes. After that, open it from the **Spotify Music Controller** desktop shortcut, or from inside Resolve through
   **Workspace › Scripts › Spotify Music Controller** (Studio version).

## How the controller knows the timeline is playing

There are two methods. In Auto mode (the default) it uses both:

| Method | Resolve edition | What you need to do |
|---|---|---|
| **Scripting API**: follows the playhead | DaVinci Resolve **Studio** | In Resolve: Preferences › System › General › **External scripting using = Local**, then restart Resolve |
| **Resolve's audio output**: notices when Resolve plays sound | Any edition, including the free one | Nothing. Just make sure Resolve outputs sound to the default Windows audio device |

> **About the free version:** since version 21.1, Blackmagic made all Python scripting Studio-only, and scripts with a window (UIManager) have needed Studio since version 19.1.
> That's why the controller is a separate program that runs next to Resolve, not inside it. In the free version, open it from the desktop shortcut; detection then works by sound. This method won't notice playback of a clip that has no sound.

The status line in the window shows which method the controller is using right now.

## Keyboard shortcuts (they work even while Resolve has focus)

| Keys | Action |
|---|---|
| Ctrl+Alt+P | Play / pause |
| Ctrl+Alt+→ / ← | Next / previous track |
| Ctrl+Alt+↑ / ↓ | Volume up / down |
| Ctrl+Alt+0 | Mute |

If a shortcut clashes with one of yours in Resolve, you can turn all shortcuts off in the settings (⚙). Shortcuts that another program already uses are marked there.

## Settings (⚙ button)

- **Resume music when playback stops**: the music plays again when the timeline stops. It only resumes if the controller paused it. If you paused it yourself, it stays paused.
- **Pause / Lower volume to X%**: pause the music, or just turn it down while the timeline plays.
- **Resume after (sec)**: how long to wait after playback stops before the music comes back. This prevents jumps when you stop and start quickly.
- **Detect playback via**: Auto / API only / audio only.
- **Hebrew titles look reversed?**: tick this if song titles in Hebrew (or other right-to-left languages) show up backwards.
- **Start with Windows**: start the controller automatically when the computer starts.

## Good to know

- The controller's volume is Spotify's volume in the Windows Volume Mixer, not the slider inside Spotify. It only applies while the controller is open: when you close it (or if it crashes), Spotify goes back to 100%, and when you open it again it restores the last volume you chose in it. The volume bar works only after Spotify has played something once.
- You need the Spotify desktop app (from the website or the Microsoft Store). The controller doesn't control the web player in a browser.
- If something doesn't work, there's a log at `%APPDATA%\ResolveSpotifyController\log.txt`.
- To uninstall: run **uninstall.bat**.
