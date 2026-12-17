# HandKeys ⌨️✋

![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-5271FF)
![Python](https://img.shields.io/badge/Python-3.10--3.13-5271FF)
![License](https://img.shields.io/badge/license-MIT-5271FF)
![I used a bit of AI for this](https://img.shields.io/badge/I%20used%20a%20bit%20of%20AI-for%20this-8FA2FF)

Type on your desk. No keyboard.

HandKeys watches your hands through your webcam, draws a keyboard onto your desk, and turns your finger taps into real key presses. It also does a trackpad and a numpad. It started as a "can I actually do this?" project and turned into something I use.

![Keyboard page](docs/screenshots/keyboard.png)

## What it does

- **Typing with a webcam.** Tap your fingers on the desk and the keys go to whatever app you have open.
- **Sticks to your desk.** The keyboard stays locked to the surface, so if you bump the camera or the desk it follows along. (You can turn this off.)
- **Make your own layout.** Drag a keyboard, a trackpad or a numpad onto the camera view. Move, rotate (hold Shift to snap), stretch the corners to match a printed keyboard, delete them, whatever you like.
- **Three ways to press keys:** tap, hold your finger on a key, or point and pinch.
- **Better tracking.** After a 10-second calibration it can tell when your fingertip actually touches the desk, so you can hold keys and do combos like Shift+A.
- **Trackpad.** Move the mouse with your index finger, use two fingers to scroll, and click with the Left / Right buttons along the bottom (or pinch). Movement can be inverted per trackpad if it feels backwards.
- **Any camera.** Pick your webcam by name, or use your phone as the camera (DroidCam, IP Webcam and similar apps). Just paste the stream URL.
- **Lots of settings:** key sounds, mirroring, camera choice, sensitivity, always-on-top and more. Any setting you've changed gets a little reset button next to it.

| Editor | Settings |
|---|---|
| ![Editor](docs/screenshots/editor.png) | ![Settings](docs/screenshots/settings.png) |

## Getting started

You need Windows 10/11, a webcam and [Python 3.10–3.13](https://www.python.org/downloads/). When you install Python, tick **"Add python.exe to PATH"**.

1. Download this repo (green **Code** button → **Download ZIP**) and unzip it, or:
   ```
   git clone https://github.com/YOUR-USERNAME/HandKeys.git
   ```
2. Double-click **`setup.bat`**. It sets everything up. You only need to do this once.
3. Double-click **`run.bat`**.
4. Want a shortcut? Double-click **`create_shortcut.bat`** and HandKeys shows up on your Desktop and in the Start Menu.

The first time it starts, it downloads the hand-tracking model (about 8 MB), so you need internet that once.

<details>
<summary>Prefer the terminal?</summary>

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```
</details>

## How to use it

1. **Set up the camera.** Point your webcam at your desk. It works best from across the desk looking back at you, or from straight above.
2. **Line up the keyboard** (top button). Drag the 4 corner dots so the keyboard sits where you want to type. A printed keyboard on paper makes it way easier to hit the right keys.
3. **Type.** Tap a finger down on a key. The big letter on the right shows which key it thinks you're on and how sure it is.
4. **Add more stuff** (pencil button). Drag a Trackpad or Numpad from the right panel onto the camera view.

The buttons at the top right: 👁 shows or hides the camera image, ⟳ restarts the camera and re-locks onto the desk, ✕ closes the app.

### If typing feels off

- Go to **Settings → Typing** and pick whether your camera is *in front of* or *above* your hands. This matters a lot for tap detection.
- If you're getting double presses, lower **Tap sensitivity**. If taps get missed, raise it.
- Still not reliable? Switch to **"Hold a fingertip on a key"**. It's slower, but it almost never misses.
- Good, even lighting helps a lot more than you'd think.
- The keys go to whichever window is focused. Click the app you want to type in, then start tapping.

## Make it an .exe (optional)

Double-click **`build_exe.bat`**. You'll get `dist\HandKeys\HandKeys.exe`. Zip the whole `dist\HandKeys` folder and anyone can run it without installing Python.

## Problems?

| Problem | Try this |
|---|---|
| "No camera found" | Close other apps that might be using the webcam, or pick another camera in Settings → Camera |
| Stuck on "Downloading hand model" | Check your internet connection, or download [hand_landmarker.task](https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task) yourself and put it in the `models` folder |
| Keys don't show up in other apps | Make sure "Send keys to other apps" is on, and click the app you want to type into |
| Phone camera won't connect | Phone and PC need to be on the same Wi-Fi. Use the URL the app shows (IP Webcam: `http://<ip>:8080/video`) |
| Runs slowly | Set the camera to 640 × 480 in Settings → Camera |

**Why is the folder ~500 MB after setup?** That's the `.venv` folder: Qt, MediaPipe and OpenCV are big libraries. The app itself is about 1 MB, and `.venv` isn't uploaded to GitHub.

Your settings are saved in `%APPDATA%\HandKeys\settings.json`. Delete that file if you want a totally fresh start.

## How it works (short version)

- [MediaPipe](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) finds 21 points on each hand.
- A press is a quick dip of a fingertip relative to its knuckle, so moving your whole hand around doesn't type anything.
- Desk tracking uses OpenCV optical flow on the desk around the keyboard (ignoring your hands) and works out how the surface moved.
- The UI is PySide6 (Qt) and every animation is custom painted.
- [pynput](https://github.com/moses-palmer/pynput) sends the actual keystrokes.

```
main.py              start here
handkeys/
  window.py          the app window, pages, animations, editor
  vision.py          camera, hand tracking, desk tracking
  engine.py          turns hand positions into key presses
  layouts.py         keyboard / numpad / trackpad layouts
  settings_ui.py     settings page and its controls
  config.py          default settings + saving
assets/              fonts, icons, sounds
```

## Credits

- Fonts: [Montserrat](https://github.com/JulietaUla/Montserrat) and [Major Mono Display](https://fonts.google.com/specimen/Major+Mono+Display) (SIL Open Font License)
- Icons: [Material Symbols](https://fonts.google.com/icons) by Google (Apache 2.0)
- Hand tracking: [MediaPipe](https://github.com/google-ai-edge/mediapipe)

---

*I used a bit of AI for this. The idea, the design and the testing are mine, and AI helped with chunks of the code.*

MIT License. Do what you want with it, just don't blame me if you type your password into the wrong window 🙃
