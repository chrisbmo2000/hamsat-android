HamSat Desktop Monitor v1.0.0

Created by WSNS675
HamSat Desktop Monitor is a standalone, dark-themed Windows desktop overlay and portable satellite tracking suite built for amateur radio operators. It combines real-time SGP4 pass prediction, live Doppler frequency calculation, a docked polar sky plot, live AMSAT status reporting, radio memory CSV generation, ADIF 3.1.4 QSO logging with ARRL VUCC grid tracking, and live hardware telemetry for the Arduino UNO R4 WiFi.

Highlights & Features


Real-Time Orbital Tracking & Pass Prediction

• 24-Hour Clocks & 48-Hour Lookahead: Synchronized 24-hour local and UTC clocks with live AOS, MAX, and LOS timestamps, T-HH:MM:SS countdowns, topocentric Azimuth/Elevation/Range, and real-time downlink Doppler shift.
• Multi-Source TLE Engine: Automatically merges orbital elements from AMSAT (nasabare.txt and 6-digit NORAD GP KVN feeds), CelesTrak (Visual, Space Stations, and GP catalogs), SatNOGS DB, and NASA catalog mirrors.
• Docked Polar Sky Plot & Dual-Pass Radar: Displays live pass trajectories, overlapping dual-pass arcs, and real-time space weather/sky conditions (Kp, SFI, and local cloud cover %).
• Visual Pass Filter & Audio/Toast Alerts: Switch between all passes (Pass: ALL) and twilight/sunlit visual passes (Pass: VIS), with Windows Action Center toast notifications and spoken voice + chime pass alerts.

Live AMSAT OSCAR Status & Radio Programming

• Live Status Badges: Pulls recent operator reports from status.amsat.org to display [ACT] (Active), [TLM] (Telemetry/Beacon only), or [DEAD] (Not Heard) badges on each row, mode-level report tooltips, and [SSTV] event tags for the ISS.
• One-Click CHIRP & Baofeng DM-32UV CSV Export: Generates Doppler-stepped channel tables (hamsat_chirp_channels.csv and hamsat_dm32uv_channels.csv) ready for direct radio import.
• Satellite Manager (+ Add & Sats): Add any satellite by NORAD ID with automatic SatNOGS DB frequency lookup, or reorder and remove satellites from your tracked list.

ADIF QSO Logger & ARRL VUCC Satellite Grid Tracker

• Instant QSO Logging: Log contacts from the QSO toolbar button or by right-clicking any satellite row, exporting directly to standard ADIF 3.1.4 (hamsat_log.adi) compatible with LoTW, QRZ, and eQSL.
• Callsign-to-Grid Auto-Lookup: Click Lookup Grid in the QSO dialog to check your local ADIF log first and query HamDB (no API key required) to auto-fill the worked station's Maidenhead grid square, name/location, and flag * NEW VUCC GRID! alerts.
• VUCC Progress Matrix: Tracks progress toward the 100-grid ARRL VUCC Satellite Award (VUCC GRIDS: X/100) with a toggleable Show VUCC Grids alphabetical matrix in the Logbook.

Arduino UNO R4 WiFi Companion Bridge (HamSat_R4_Tracker.ino)

• Streams live newline-delimited JSON telemetry once per second over Wi-Fi UDP (port 5200) and USB Serial (115200 baud).
• Includes the ready-to-flash HamSat_R4_Tracker.ino sketch supporting a 128×64 I2C OLED display, the UNO R4's built-in 12×8 LED matrix elevation bargraph, optional Az/El pan-tilt servos (D9/D10), and an AOS alert output (D8).

What's Included in This Release

• HamSatMonitor.exe — Portable, standalone 64-bit Windows executable (no Python installation required).
• HamSat_R4_Tracker.ino — Ready-to-flash companion firmware for Arduino UNO R4 WiFi.
• README.txt — Quick-start guide, toolbar reference, wiring diagram, and JSON telemetry specification.

Installation & Quick Start

1. Download HamSatMonitor_v1.0_Win64.zip below and extract it into its own dedicated folder (for example, C:\HamSatMonitor\).
2. Launch HamSatMonitor.exe. (Note: Because the binary is unsigned, Windows SmartScreen may show a prompt on first launch—click More info → Run anyway.)
3. Click Station to enter your Callsign and 4- or 6-character Maidenhead Grid Square, click Grid -> Lat/Lon, and click Save.
4. Click + Add to enter a NORAD ID (e.g., 25544 for ISS, 27607 for SO-50, 43017 for AO-91) and click Auto-Fill Freq before adding.

Verification

Verify your download against HamSatMonitor_v1.0_SHA256.txt in PowerShell:
powershell
Get-FileHash .\HamSatMonitor_v1.0_Win64.zip -Algorithm SHA256
Use code with caution.

Credits & Acknowledgments

• Author & Developer: WSNS675
• Data Sources: Orbital elements and live operator status reports provided by AMSAT, CelesTrak, SatNOGS DB, and HamDB.
73's WSNS675!
