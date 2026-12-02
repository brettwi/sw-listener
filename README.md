# SW Listener

<img src="swlistener.png" width="96" alt="SW Listener icon">

A receive-only shortwave broadcast listener for Windows. It works with any radio
that [Hamlib](https://hamlib.github.io/) supports (about 300 models).

- Downloads the free [EiBi](http://www.eibispace.de/) shortwave schedule and lists the AM
  broadcasts on the air right now.
- Scans them and sorts the list **strongest first**.
- **Auto**: listens to the strongest station for 30 minutes while it stays above listening
  level, then moves on. Weak or faded stations are skipped.
- **Back / Forward** step through the active stations; double-click one to tune it.
- **Search** (BBC, China, Brazil, Portuguese, Europe…) matches station, country, language,
  target area and transmitter site; the matches are scanned and listed strongest first, and
  Auto and Back / Forward then stay within them.
- Shows frequency, station, language, target area, the transmitter site with distance and
  bearing from your grid square, UTC and local time, and a live S-meter.
- Sets the radio to AM, AGC slow, preamp on (configurable) and attenuator off, and restores
  your radio's settings on exit.

## Download and install

1. Download **SWListener-Setup-1.2.1.exe** from [Releases](../../releases/latest).
2. Run it. It installs for your Windows user only (no administrator password) and adds
   Start Menu entries and, optionally, a Desktop shortcut.
3. On first start, **File > Settings** opens: choose your radio, COM port and baud rate.
   Tick *Demo mode* to try it without a radio.

The installer isn't code-signed, so Windows SmartScreen may warn about it: click
*More info* > *Run anyway*. Uninstall from Windows Settings > Apps.

## Help

A step-by-step guide with pictures is in [docs/help.html](docs/help.html). In the program,
press **F1** or choose **Help > SW Listener Help**.

## Receive only

SW Listener has no transmit or PTT command. By default it keeps DTR and RTS **off** on the
radio's serial port, because many interfaces key the transmitter on those lines.

## How it talks to the radio

SW Listener runs Hamlib's `rigctld` (bundled in the release) for the model you choose and
talks to it over a local TCP socket. It uses Hamlib's commands for frequency, mode, `STRENGTH`
(the S-meter, in dB relative to S9), `AGC`, `PREAMP`, `ATT` and `RFGAIN`. A radio that
reports no S-meter through Hamlib still works, but the list can't be sorted by strength.

## Build from source

Requires Python 3.11+, [Inno Setup 6](https://jrsoftware.org/isinfo.php) and a Hamlib 4.x `bin` folder. The build script uses a WSJT-X
installation (`C:\WSJT\wsjtx\bin`) by default.

```powershell
pip install -r requirements.txt
.\build.ps1                       # or: .\build.ps1 -HamlibDir "C:\path\to\hamlib\bin"
```

The result is `dist\SWListener-Setup-<version>.exe`.
Run `python SWListener.py` to start it from source.

## Files

Settings, the schedule cache and the log are in `%APPDATA%\SW Listener`
(*Help > Open log folder*).

## Feedback

Questions, bug reports and ideas: Brett Williams, WA6SXU, [WA6SXU@ARRL.NET](mailto:WA6SXU@ARRL.NET).

## Credits and licenses

- SW Listener by Brett Williams, WA6SXU: free software under the MIT License (see `LICENSE`), provided
  "as is", without warranty of any kind, including fitness for a particular purpose.
- Schedule data: EiBi by Eike Bierwirth, http://www.eibispace.de/
- Radio control: Hamlib, GPL/LGPL. The release bundles unmodified Hamlib 4.6.1 binaries;
  see `HAMLIB-NOTICE.txt` for the source links.
