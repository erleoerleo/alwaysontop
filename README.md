# AlwaysOnTop

Pin any part of any window on top of everything else on Windows.

Pick a window, drag a rectangle around the part you care about (a YouTube video in Chrome, a stream, a chat, a build log) and it appears in a small borderless overlay that stays above all other windows, including games running in windowed fullscreen. The overlay is live, can be moved and resized freely, and always keeps the aspect ratio of your selection.

Built for watching videos while grinding in World of Warcraft, but it works with any window.

## Features

- **Live mirror of any window region**, not a screenshot. Video keeps playing in the overlay.
- **Always on top** of other windows and of games in borderless / windowed fullscreen.
- **Move** by dragging anywhere inside the overlay.
- **Resize** by dragging an edge or corner, or with the mouse wheel. The aspect ratio is locked to your selection.
- **Click-through mode** so your mouse clicks go straight to the game behind the overlay.
- **Adjustable opacity** (100, 90, 75, 60 or 40 percent).
- **Global hotkeys** to toggle click-through and hide the overlay without leaving your game.
- **Reselect** a different area or pick another window at any time.
- **Low overhead.** Mirroring is done by the Windows compositor on the GPU, the same technology as taskbar previews.
- **No dependencies, no installer.** One source file per edition.

## Two editions

The repository contains two functionally equivalent apps. Use whichever runs on your machine.

| | C# edition | Python edition |
|---|---|---|
| Source | `AlwaysOnTop.cs` | `AlwaysOnTop.pyw` |
| Launcher | `Start AlwaysOnTop.bat` | `Start AlwaysOnTop Python.bat` |
| Needs | .NET Framework 4.x (built into Windows 10 and 11) | Python 3 with tkinter (default on python.org installs) |
| Output | Builds `AlwaysOnTop.exe` on first launch | Runs the script directly |
| Works with Smart App Control on | No, the self-built exe is unsigned | Yes, it runs inside the signed Python runtime |
| Tray icon | Yes | No, the main window stays in the taskbar instead |

### Why two?

Windows 11 **Smart App Control** blocks every unsigned executable it does not recognise, including ones you compile yourself, and it has no per-app allow list. If Smart App Control is on, use the Python edition. If it is off, both editions work.

## Getting started

1. Download or clone this repository.
2. Double-click the launcher for the edition you want:
   - `Start AlwaysOnTop.bat` (C#). The first run compiles `AlwaysOnTop.exe` with the C# compiler that ships with Windows. After that you can start the exe directly or pin it to the taskbar.
   - `Start AlwaysOnTop Python.bat` (Python). Finds your Python installation automatically.

No command line needed.

## How to use

1. **Pick a window.** A list of open windows appears. Double-click the one you want, for example your Chrome window.
2. **Select the area.** The window is shown dimmed. Drag a rectangle around the part you want to keep. Press **Enter** to use the whole window or **Esc** to cancel.
3. **Watch.** The overlay appears in the bottom right corner of the screen. Move it, resize it and carry on with whatever you are doing.

### Controls

| Action | How |
|---|---|
| Move the overlay | Drag inside it |
| Resize (aspect ratio locked) | Drag an edge or corner, or scroll the mouse wheel over it |
| Options menu | Right-click the overlay |
| Toggle click-through | **Ctrl+Alt+T** |
| Hide / show the overlay | **Ctrl+Alt+H** |
| Original 1:1 size | Right-click menu |
| Select a different area | Right-click menu |
| Pick another window | Right-click menu |
| Exit | Right-click menu (or the tray icon / main window) |

When click-through is on, the overlay ignores the mouse entirely. Use **Ctrl+Alt+T** to turn it off again. The C# edition confirms with a tray notification; the Python edition flashes an orange (on) or blue (off) frame around the overlay.

## Tips for gaming

- **Run the game in windowed fullscreen / borderless mode.** Exclusive fullscreen draws over every window, including the overlay. In WoW: Options, Graphics, Display Mode, *Windowed (Fullscreen)*.
- **Do not minimize the source window.** Let the game cover it instead. Windows cannot mirror a minimized window.
- **Use a separate browser window for the video.** The overlay mirrors whatever that window shows, so switching tabs changes the overlay too.

### Video freezes when the browser is covered

Chromium-based browsers (Chrome, Edge, Brave) stop drawing a window that is completely covered by other windows, to save power. The overlay then shows a frozen or grey picture. To fix it, turn off native window occlusion:

1. Open `chrome://flags` (or `edge://flags`).
2. Search for **Calculate window occlusion on Windows** and set it to **Disabled**.
3. If the flag is not listed, first enable the matching **Temporarily unexpire flags** entry, relaunch, then look again.
4. Relaunch the browser.

The overlay is not the problem here. Any screen mirroring or capture tool is affected the same way.

## How it works

The overlay uses the Windows **DWM thumbnail API** (`DwmRegisterThumbnail`). Instead of copying pixels, the app asks the Desktop Window Manager to compose a cropped region of the source window directly into the overlay window. That is why the mirror is live, cheap and keeps working while the source window is behind other windows.

Other details:

- The process is per-monitor DPI aware, so selections line up correctly on scaled and mixed-DPI setups.
- Aspect ratio locking is handled while resizing (`WM_SIZING` in the C# edition, custom drag handling in the Python edition).
- Click-through uses the `WS_EX_LAYERED` and `WS_EX_TRANSPARENT` window styles.
- Hotkeys are registered with `RegisterHotKey`, so they work while the game has focus.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Smart App Control blocked this app" | Use the Python edition, or turn Smart App Control off in Windows Security, App & browser control. |
| Overlay shows a frozen or grey picture | Disable *Calculate window occlusion on Windows* in your browser flags (see above). |
| Overlay is black or says "Nothing to show" | The source window is minimized or closed. Restore it, or pick another window. |
| Video area is black but the rest of the page shows | The video is DRM protected (for example Netflix). Windows blocks mirroring of protected content. |
| Overlay is not visible over the game | Switch the game to windowed fullscreen / borderless. |
| Hotkeys do nothing | Another program (or the other edition) already uses Ctrl+Alt+T / Ctrl+Alt+H. Close it, or use the menu and buttons instead. |
| Python launcher says Python was not found | Install Python from [python.org](https://www.python.org/downloads/) and run the launcher again. |
| C# exe needs rebuilding after editing the source | Delete `AlwaysOnTop.exe` and run `Start AlwaysOnTop.bat` again. |

## Building manually

C# edition, using the compiler that ships with Windows:

```bat
%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe /optimize+ /win32icon:app.ico /out:AlwaysOnTop.exe /r:System.Windows.Forms.dll /r:System.Drawing.dll AlwaysOnTop.cs
```

Python edition, no build step:

```bat
pythonw AlwaysOnTop.pyw
```

## Project structure

```
AlwaysOnTop.cs                 C# edition (WinForms, C# 5, .NET Framework 4.x)
AlwaysOnTop.pyw                Python edition (tkinter + ctypes, standard library only)
Start AlwaysOnTop.bat          Builds the C# exe on first run, then starts it
Start AlwaysOnTop Python.bat   Finds Python and starts the Python edition
app.ico                        Application icon
```

## Requirements

- Windows 10 or Windows 11
- C# edition: .NET Framework 4.x (preinstalled)
- Python edition: Python 3.8 or newer with tkinter
