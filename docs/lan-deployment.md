# PanelSight LAN deployment

## Startup and architecture

Double-click `Start PanelSight LAN.bat` in the project root. Keep its terminal open while using the application. Open a displayed LAN URL on the tablet. Press Ctrl+C to stop the server.

The laptop runs the existing Django application on port 8000, listening on all IPv4 interfaces. Each browser uses the same backend, SQLite database and media directory on the laptop. The tablet needs only a browser. The launcher discovers connected Windows IPv4 interfaces and adds their addresses to the process's allowed hosts. It does not change `.env`, install packages, run migrations or reset data. Restart after changing networks or IP addresses.

The existing application is a trusted prototype with **no login or role-based access control**. Anyone who can reach the server can use it and access its data. Use only on an authorized, trusted LAN. HTTP traffic is unencrypted. Django's development server is intended for this limited deployment and is unsuitable for public or untrusted networks.

## Requirements and diagnostics

- The existing `.venv\Scripts\python.exe`, installed requirements, and an existing migrated database are required. The launcher checks Django configuration and migration state. If checks fail, review the terminal and the existing setup instructions in README.md.
- Connect the laptop and tablet to the same reachable Wi-Fi, Ethernet network or authorized hotspot. The displayed addresses may include VPN or virtual adapters. Try the address for the network shared with the tablet.
- Windows Firewall must allow inbound TCP port 8000 on the authorized network profile. If access fails, check the active profile and consult IT about an approved inbound rule. Do not bypass firewall or corporate policies.
- Corporate Wi-Fi may isolate clients even when both devices use the same SSID. Ask IT whether peer-to-peer access is permitted. Check that the tablet can reach the laptop's displayed address.
- The laptop needs access to the configured ABBY endpoint, valid credentials and any required corporate CA for live inference. The launcher does not call ABBY. Keep TLS verification enabled.
- For a port conflict, use `netstat -ano | findstr :8000` and identify the owning process in Task Manager. Close it only if appropriate.
- Browser live camera streaming requires a secure context. On HTTP LAN pages, Take Photo uses the device's native image picker with a camera hint where supported. Upload Image remains available. Browser and device support varies.

## Validation checklist

1. On the laptop, double-click the batch file and confirm RUNNING appears after startup. Open the local URL and a displayed LAN URL.
2. On the tablet, open the shared network's LAN URL. Confirm pages, images and existing history load.
3. Using authorized test data, create or select a project and vertical, prepare and crop an image, generate a Golden Reference, and inspect a panel. Confirm upload, native photo selection, comparison, results, history and dataset export work. Live generation and inspection require ABBY access.
4. Check that changes made from one client appear on the other. The existing application has no authentication or role system to validate.
5. Repeat on corporate Wi-Fi only with IT approval. Check for client isolation and firewall restrictions.
6. Repeat on an authorized smartphone hotspot. Verify the tablet can reach the laptop and the laptop can reach ABBY. Restart the launcher after changing networks.
7. With the server running, launch the batch file again and confirm the port-conflict message. Check that startup errors leave the terminal open.

## Implementation and validation

The launcher verifies a static HTTP response before reporting readiness. LAN mode disables Django debug error pages and serves only application static files through Django's staticfiles handler. Uploaded evidence continues to use the existing record-bound image routes. CSRF remains enabled and same-origin requests need no additional trusted origins. The existing app does not use Django sessions or authentication cookies.

Validation on the development laptop covered batch startup, connected IPv4 detection, HTTP requests to a non-loopback address, static and synthetic image responses, CSRF rejection and acceptance, port conflicts, and missing environment and database errors. The full automated suite passed all 102 tests. Physical tablet, corporate Wi-Fi, hotspot and live ABBY validation remain outstanding.

## Files

| Path | Change |
| --- | --- |
| `Start PanelSight LAN.bat` | Created the Explorer entry point and failure pause. |
| `panelsight/lan_launcher.py` | Created address discovery, validation, startup and readiness checks. |
| `panelsight/settings.py` | Disabled debug pages in the launcher's LAN mode. |
| `webapp/static/webapp/js/crop.js` | Added HTTP-compatible UUID generation and native photo selection. |
| `webapp/static/webapp/js/setup.js` | Used the compatible UUID generator. |
| `webapp/static/webapp/js/inspection.js` | Used the compatible UUID generator. |
| `webapp/tests/test_lan_launcher.py` | Added launcher failure and address tests. |
| `README.md` | Added the LAN startup instructions. |
| `docs/lan-deployment.md` | Added this deployment guide and validation record. |

No business logic, database schema, stored data or page layout was changed. Browser compatibility changes provide UUID generation and native photo selection on HTTP LAN pages.
