# Install Press Rehearsal

Install the server on the computer that will act as your Bluetooth keyboard.
Use a phone, tablet or computer on the same network to open the remote.
If you already have a working installation, see [Upgrades](#upgrades).

## Requirements

- A dedicated Debian-family machine with systemd, Python 3.11 or newer, and a compatible Bluetooth Classic adapter. The supported Bluetooth setup modifies BlueZ system-wide; a separate adapter alone does not isolate other Bluetooth services.
- A target within Bluetooth range and a browser that can reach the host on a trusted network.
- For PS5 wake, use a compatible Broadcom or Cypress Bluetooth adapter and
  a DualSense already paired with the console. Have the console’s private
  IPv4 address ready. A USB data cable lets you read the controller address.

## 1. Install host dependencies

Sign in as the regular user who will run the service and the Bluetooth setup. This account needs `sudo` for installation.

```sh
sudo apt update
sudo apt install git python3 python3-dbus python3-gi bluez iputils-ping
/usr/bin/python3 --version
```

## 2. Install the web service

The following creates a private data directory and a token for a **new**
installation. The token command refuses to overwrite an existing environment
file, so it is safe to stop and retry before the service is started.

```sh
cd "$HOME"
git clone https://github.com/kj-crash/press-rehearsal.git press-rehearsal
cd press-rehearsal
install -d -m 0700 "$HOME/.local/share/press-rehearsal" "$HOME/.config/press-rehearsal"
(umask 077; set -C; /usr/bin/python3 -c 'import secrets; print("PRKEY_TOKEN=" + secrets.token_urlsafe(32))' > "$HOME/.config/press-rehearsal/service.env")
```

Install the example service and open it for editing.

```sh
sudo install -m 0644 press-rehearsal.service.example /etc/systemd/system/press-rehearsal.service
sudoedit /etc/systemd/system/press-rehearsal.service
```

The example uses the `your-user` account and paths under `/home/your-user/press-rehearsal`. Adjust `User`, `WorkingDirectory`, `ExecStart`, `EnvironmentFile`, and `PRKEY_DATA` to match your installation. The example binds to `0.0.0.0:8765`; choose a different port if needed, or bind to `127.0.0.1` for local access or an SSH tunnel.

The example service requires `service.env` and checks that `PRKEY_TOKEN`
is present and non-empty before opening the network port. If either is
missing, check the `EnvironmentFile` path and the token you created above.
Start the service once the paths match your installation.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now press-rehearsal.service
systemctl status press-rehearsal.service
```

If startup fails, inspect `sudo journalctl -u press-rehearsal.service -b -n 50` and check the unit's user, paths, and port.

## 3. Install the standalone Bluetooth helpers

From the project directory, install the pairing and wake helpers for the
same account you set in the service unit. Replace `your-user` if needed.
The installer refuses to overwrite existing helper files.

```sh
sudo /usr/bin/python3 -B tools/install_helpers.py --user your-user --install
```

Check that both sockets are active, have mode 600 and belong to the service
account. The pairing helper expects a dedicated `hci0` adapter. Check its
power state and alias before pairing.

```sh
systemctl is-active prkey-pair.socket prkey-wake.socket
stat -c '%a %U %G' /run/prkey-pair.sock /run/prkey-wake.sock
bluetoothctl show
```

To roll back, stop and disable those two sockets, remove only the four `prkey-*` unit files and `/usr/local/lib/press-rehearsal-helpers`, then run `systemctl daemon-reload`; preserve the service data directory and Bluetooth pairing.

## 4. Connect and pair

Open `http://<host>:8765/` using your chosen address and port. The browser
login is Basic authentication: username `prkey`, password equal to
`PRKEY_TOKEN` from the private environment file. HTTP does not encrypt the
connection; use a trusted network or a secured connection.

Open Pair and select your device type.

- **PS5** — Find the IPv4 address under Settings → Network → Connection
  Status → View Connection Status. Enter it and select Check connection.
  Continue to Controller. Connect the paired DualSense by USB and select
  Find USB controller, or hold Create + PS until it flashes and use Scan
  Bluetooth. On the PS5, open Settings → Accessories → General → Bluetooth
  Accessories.
- **Android TV or Google TV** — Continue to Keyboard and open the TV’s
  Bluetooth accessory pairing screen.

Select Start pairing in the browser, then select Press Rehearsal Keyboard
on the device. Enter the displayed code or confirm the device if prompted.
Once pairing succeeds, select Save setup. Open Remote and press a direction
key to verify that the selection moves.

### If the keyboard doesn’t appear

Check that BlueZ shows `Powered: yes` and close any other pairing window.
The helper opens its own window and expects Pairable and Discoverable to
be off beforehand. If it asks for the dedicated keyboard profile, check that
the alias is `Press Rehearsal Keyboard`. On a host with a single dedicated
adapter, set the alias with `bluetoothctl system-alias "Press Rehearsal Keyboard"`.
Choose Check keyboard in Pair before trying again.

## Upgrades

Back up the [macro library](guide.md#back-up-and-restore), the directory
named by `PRKEY_DATA` and the private environment file. Preserve BlueZ
pairing data separately. Keep the existing service account and helper
sockets. After updating the application files, restart
`press-rehearsal.service`, sign in and verify the saved device and macros.

Updating the application files leaves the installed systemd unit and private
data unchanged. Do not replace `PRKEY_DATA` or the environment file with files
from the repository.
If your unit uses `EnvironmentFile=-`, remove the dash and copy the
`ExecStartPre` check from `press-rehearsal.service.example`. Confirm that
your private environment file contains `PRKEY_TOKEN`, then run
`sudo systemctl daemon-reload` before restarting. Running the server directly
without a token allows anyone who can reach it to control your devices.

The `curl` checks below prompt for the `prkey` password; enter the token from
your private environment file. This avoids putting the token in shell history.

### Recommended upgrade procedure

Run these commands from the checkout on the host. Replace `/home/your-user` and
the checkout path if your service account is different.

```sh
cd /home/your-user/press-rehearsal &&
git fetch origin &&
sudo systemctl stop press-rehearsal.service &&
sudo tar -C /home/your-user -czf \
  "/home/your-user/press-rehearsal-before-$(date -u +%Y%m%dT%H%M%SZ).tgz" \
  press-rehearsal .local/share/press-rehearsal .config/press-rehearsal &&
git checkout --detach origin/main &&
sudo systemctl daemon-reload &&
sudo systemctl start press-rehearsal.service &&
systemctl --no-pager --full status press-rehearsal.service &&
curl -fsS --user prkey http://127.0.0.1:8765/ >/dev/null
```

The commands stop at the first failure. If the service was already stopped,
inspect the error and, if needed and available, restore the backup as described
below before restarting.

If you install from an archive instead of Git, extract the release over the
checkout while preserving `PRKEY_DATA`, `.config/press-rehearsal/service.env`,
and Bluetooth pairing. Never copy the repository's example service over a
customized unit without reviewing its paths first.

### Roll back an upgrade

Stop the service, restore the previous application checkout or archive, then
start the same unit again. Restore the data directory only if the upgrade
changed its format; normal application upgrades do not require that step.

```sh
sudo systemctl stop press-rehearsal.service
# restore the previous checkout/archive here; preserve service.env and PRKEY_DATA
sudo systemctl start press-rehearsal.service
systemctl is-active --quiet press-rehearsal.service
curl -fsS --user prkey http://127.0.0.1:8765/ >/dev/null
```

Keep at least one known-good application backup until the new version has been
opened in a browser and a harmless key, macro listing, and status check have
been verified. Do not delete the only backup before that verification.

### Health check after installation or upgrade

Confirm all of the following before pairing or running a macro:

```sh
systemctl is-active press-rehearsal.service
systemctl is-active prkey-pair.socket prkey-wake.socket
curl -fsS --user prkey http://127.0.0.1:8765/ >/dev/null
bluetoothctl show | grep -E 'Powered|Alias'
```

Then open the UI, sign in, confirm the expected device and macros are present,
press a direction key on a harmless screen, and run a non-destructive check.

## Configuration and optional integrations

| Setting | Purpose |
| --- | --- |
| `PRKEY_TOKEN` | Web login password; keep it private. |
| `PRKEY_HOST`, `PRKEY_PORT` | Listen address and port. |
| `PRKEY_DATA` | Persistent setup, macros, history, and other service state. Keep it outside the checkout. Run only one service process against each data directory; concurrent processes sharing a directory are not supported. |
| `PRKEY_PAIR_SOCKET`, `PRKEY_WAKE_SOCKET`, `PRKEY_RECOVER_SOCKET` | Override native helper socket paths. |
| `PRKEY_MQTT_HOST`, `PRKEY_MQTT_PORT` | Optional broker address and port. |
| `PRKEY_MQTT_USERNAME`, `PRKEY_MQTT_PASSWORD` | Optional broker credentials. |
| `PRKEY_INSTANCE_ID` | Stable identifier for this installation's MQTT topics. |
| `PRKEY_NOTIFY_DEVICE_ID` | Identifier for optional PS5 Home Assistant notifications. |

For Home Assistant discovery, configure its MQTT integration and Press Rehearsal to use the same broker. Add the broker settings to the private environment file, then restart the service. Use a different stable instance ID for each installation sharing a broker. MQTT is inactive when no broker is configured.

MQTT topics use `prkey/<instance>/...`. For an existing installation, keep
the broker and instance ID stable. To preserve entity names, save a map
such as `{"macro_cinema":"button.my_cinema_macro"}` in
`PRKEY_DATA/prkey-entity-ids.json`. Review retained discovery records
before switching publishers to avoid duplicate controls.

Follow the [Home Assistant app guide](../prbridge/DOCS.md) for sidebar access
or the [user guide](guide.md#home-assistant-and-notifications) for PS5 notifications.
