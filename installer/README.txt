SW Listener 1.0.1 — shortwave broadcast listener for any Hamlib radio
=====================================================================

INSTALL
  1. Unzip this folder anywhere (right-click the zip > Extract All).
  2. Double-click Install.cmd.  It copies SW Listener to
     %LOCALAPPDATA%\Programs\SW Listener and adds Start Menu and Desktop
     shortcuts.  No administrator rights are needed.
  (Or just run SWListener.exe from the unzipped folder without installing.)

  Windows SmartScreen may warn that the program is unrecognized (it isn't
  code-signed): click "More info" > "Run anyway".

FIRST START
  File > Settings opens automatically.  Pick your radio from the list (search
  e.g. "ft-891" or "ic-7300"), its COM port and baud rate, and press OK.
  Tick "Demo mode" to try the program without a radio.
  On the Listening tab, enter your Maidenhead grid to see distances and
  bearings to the transmitters.

WHAT IT DOES
  - Downloads the free EiBi shortwave schedule (eibispace.de) and lists the
    AM broadcasts on the air now.
  - Scans them and sorts the list strongest first.
  - Auto: listens to the strongest station for 30 minutes while it stays above
    listening level, then moves to the next.  Weak or faded stations are
    skipped.
  - Back / Forward step through the list; double-click a station to tune it.
  - Sets the radio to AM, AGC slow, preamp on (Settings), attenuator off; puts
    your radio back as it was when you exit.

RECEIVE ONLY
  SW Listener has no transmit or PTT command.  DTR and RTS stay off on the
  serial port by default, because some interfaces key the transmitter on them.

FILES
  Settings, schedule cache and log: %APPDATA%\SW Listener
  (Help > Open log folder).

Radio control by Hamlib (see HAMLIB-NOTICE.txt).  Schedule by EiBi.
