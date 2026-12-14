Windows startup for Erdtree
==========================

LedFx starts hidden after Windows sign-in using the current-user Run entry
named LedFx Erdtree. No Windows Task Scheduler task is used.
The startup controller is D:/LedFx/scripts/windows_startup.py, launched with
D:/LedFx/.venv/Scripts/pythonw.exe with the script path and --watch.
The hidden watchdog launches a controller using --run and restarts it after
unexpected exit. A heartbeat stall must persist through a 90-second heartbeat
timeout plus a 45-second resume grace before it interrupts the controller.
Manual launches use Win32_Process through WMI with ShowWindow=0, so their
lifetime is independent of the calling chat/terminal process job. Sign-in
launches continue to use the existing current-user Run key.

LedFx stays running on http://localhost:1234. LEDs run from 08:30 inclusive
until 21:30 exclusive in Windows local time. At night all configured virtuals
send black frames so WLED cannot return to an autonomous preset. The controller
checks every five seconds, catches up after sleep, prevents duplicate
controllers with a Windows mutex, and relaunches LedFx if its process exits
and the API is unavailable. It cannot start a powered-off PC.

Settings live at %APPDATA%/.ledfx/windows-startup.json. The on/off values use
24-hour HH:MM times; day_effects preserves Erdtree independently of the
nighttime black effect. Restart only the controller after editing settings.
The installer backs up the existing LedFx configuration.

Time-of-day brightness
----------------------

The saved brightness_schedule uses Windows local time and these output levels:

* 08:30: 85%, rising gently to 100% at 10:00.
* 10:00-15:00: 100%.
* 18:00: 80%.
* 20:00: 65%.
* 21:30: 55% immediately before the existing blackout takes priority.

Levels interpolate smoothly with eased starts and stops between anchors. The
controller adjusts only the tree virtual's max_brightness, preserving the active
effect, musical notes, microphone and DDP transport. It checks every five seconds
and quantizes updates to half-percent increments to avoid unnecessary config
writes. Hardware power limits remain unchanged. Outside 08:30-21:30 the existing
black output takes priority and no brightness adjustments are sent.

Edit brightness_schedule.points in %APPDATA%/.ledfx/windows-startup.json to change
times or levels (0.0-1.0), then restart only the controller. Its virtual_ids list
currently scopes the curve to wled-d9d5ab. Set enabled to false to stop automatic
brightness adjustment; the last applied level remains until changed manually.
The controller status receipt includes the current target and whether it applied.

The offline curve check and bounded live continuity check are::

    .venv/Scripts/python.exe -m scripts.verify_time_brightness
    .venv/Scripts/python.exe -m scripts.verify_live_time_brightness

The live check briefly tries morning, midday and evening levels, then restores
the current local-time level. It verifies that the effect age and frame counter
continue, with the effect configuration and tree geometry preserved.

Pre-change snapshot: %APPDATA%/.ledfx/backups/20261017-121015-pre-astra.

Audio initially uses the default input microphone; in the RDP session this
was MME: Remote Audio. Choose another input in the LedFx interface.
Selection persists its name as well as index to handle Windows reordering.
Remote Audio requires microphone redirection in the RDP client.

Logs are in %APPDATA%/.ledfx/windows-startup.log,
windows-ledfx-console.log, and the normal rotating ledfx.log. The watchdog
adds windows-watchdog.log and retains controller tracebacks in
startup-controller-console.log. PYTHONFAULTHANDLER is enabled for the LedFx
child. Status receipts are windows-controller-status.json and
windows-watchdog-status.json; they distinguish API health, schedule state and
hardware live input. Astra telemetry now reports actual input availability,
failed open attempts and the age of the last real audio callback separately
from simulated silence notifications. Repeated identical audio-open warnings
are limited to once per minute while audio recovery still retries every five
seconds.

October 14 recovery
-------------------

At 17:14 both the LedFx server and its previous controller were absent. WLED
was reachable with live=false, running its standalone fallback. Windows had
not rebooted, and the inspected Windows crash events did not identify a Python
crash. The controller's last old log entry was October 13 at 22:32; its
standard error had been discarded, so the exact stop cause remains unknown.

The music profile was preserved and restored. Startup now runs the independent
watchdog. A controlled termination of the owned controller recovered in 4.9
seconds; an API shutdown of LedFx recovered in 15.5 seconds. Both checks
confirmed live DDP on the physical WLED and the selected music mode. Existing
08:30-21:30 local hours and the default-input microphone policy are unchanged.

The offline suites verify missing/stalled controllers, resume grace, malformed
receipts, bounded maintenance, schedule boundaries, isolated device failure
and audio reconnect. The PCM suite still detects eight quiet beats in four
seconds and ten louder music accents in five seconds.

Pre-repair snapshot: %APPDATA%/.ledfx/backups/20261014-171453-pre-astra.

Maintenance
-----------

From D:/LedFx, run the offline checks::

    .venv/Scripts/python.exe -m scripts.verify_windows_setup

To briefly exercise black output then restore the scheduled daytime state::

    .venv/Scripts/python.exe -m scripts.check_live_startup

The live check does not prove physical delivery to unreachable hardware.
To reinstall startup and choose the current default microphone::

    .venv/Scripts/python.exe scripts/windows_startup.py --install

Disable future startup by disabling LedFx Erdtree in Windows Startup Apps,
or removing only its value from
HKCU/Software/Microsoft/Windows/CurrentVersion/Run.
This does not stop a running controller.

Connection improvements
-----------------------

For speaker playback, select the corresponding WASAPI loopback input to
capture the digital feed without room noise. This checkout bundles
loopback/libportaudio64bit.dll for its loopback installation procedure;
the present setup uses the requested microphone. RDP may expose only Remote
Audio rather than physical speaker outputs.

The active tree is 560 pixels, DDP at 24 FPS, wled.local with the last verified
IP 192.168.4.31 and MAC 4cebd6d9d5ab. The old 192.168.50.45 alias is disabled.
Measured controller throughput was more consistent at 24 FPS than at higher
send rates. Wi-Fi sleep is disabled and the 1500 mA power limit is preserved.
Erdtree requires its existing 560-pixel layout.

RDP microphone recovery now refreshes the PortAudio catalog in place. A bounded
fresh-process availability probe still distinguishes an absent microphone
from stale discovery, but recovery no longer restarts LedFx or its effects.
The refresh is refused while a stream is open. Night LED hours and HKCU Run
startup remain managed by the hidden controller and watchdog.

October 17 network outage and recovery
--------------------------------------

From approximately 11:27 to 11:46 local time, the physical controller stopped
answering HTTP, ping, ARP and mDNS while LedFx and its renderer stayed alive.
The gateway remained reachable. WLED returned at the same IP with uninterrupted
uptime, so the evidence does not indicate a controller reboot or a LedFx crash.
It does not establish whether the controller's Wi-Fi stack or the access point
caused the outage. Its returned RSSI was approximately -58 to -65 dBm.

DDP uses unacknowledged UDP: a successful local send cannot prove that the tree
received it. Device status and Astra telemetry now include a fresh, independently
verified controller_health receipt. It records reachability, live input, physical
display FPS, uptime, free heap and Wi-Fi signal/BSSID/channel. Outages, return
times and observed reboots are logged; counters apply to the controller worker's
current run. Receipts older than 90 seconds are treated as unknown. Local API
recovery errors are recorded separately from a hardware connection outage.

Healthy controllers are checked every 30 seconds; unreachable controllers retry
every 10 seconds. Every candidate address must match the full configured MAC
before recovery can change anything. A changed DHCP address remains pending
through the 60-second recovery cooldown until it is applied. Healthy reconnects
preserve the transport buffer and the existing effect; controller-worker restarts
adopt correct running output instead of reposting and resetting the animation.
Morning output still replaces a leftover night blackout.

The WLED live-input timeout was increased from 2.5 to 5 seconds, with no reboot,
to prevent brief packet loss from immediately returning to a default pattern.
WLED 0.14.0 stores this value in 100 ms units, so the saved value is 50.
This cannot mask or repair a prolonged network outage. DDP remains at the measured
24 FPS, Wi-Fi sleep stays disabled, and the 1500 mA electrical limit is unchanged.

Regression checks::

    .venv/Scripts/python.exe -m scripts.verify_network_resilience
    .venv/Scripts/python.exe -m scripts.verify_startup_recovery
    .venv/Scripts/python.exe -m scripts.verify_living_recovery
    .venv/Scripts/python.exe -m scripts.verify_watchdog

The bounded live recovery check deliberately restarts only the controller worker::

    .venv/Scripts/python.exe -m scripts.verify_live_network_recovery
    .venv/Scripts/python.exe -m scripts.verify_live_astra_health

The October 17 live test preserved the animation through transport reconnect and
worker recovery: effect age increased from 37.525 to 58.441 seconds and rendered
frames increased from 907 to 1413. Sampled delivery was 24.19 FPS, with no send
gaps over 100 ms. WLED reported live DDP and 25 FPS at recovery. Numerical results
are saved in docs/_static/astra-network-recovery.json and astra-live-health.json.
These bounded observations do not prove long-term Wi-Fi reliability.

Pre-change source/configuration/hardware snapshot:
%APPDATA%/.ledfx/backups/20261017-120203-pre-astra.
