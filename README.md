![Press Rehearsal](prbridge/logo.png)

# Press Rehearsal

Press Rehearsal is a self-hosted browser remote. Install it on a dedicated
Linux host on the same trusted network as the devices you control; it is not a
hosted service.

Control your PS5, Android TV or Google TV from a phone or desktop browser.
A Linux computer within Bluetooth range acts as the keyboard. Your browser
connects to it over your local network.

## From a cold boot to your PS5 home screen

If you repeat the same steps every time you turn on your PS5, save them as
a macro and put it on your remote. One button can wake a fully powered-off
console, wait for it to come online and replay your usual key presses.

On a compatible PS5, you can use that same button to autoload your existing
jailbreak (JB) or homebrew setup. If you use HEN, you can check whether
it’s already running and skip the startup sequence when it is.

[Set up PS5 wake and detection](docs/guide.md#ps5-startup)

## Everyday shortcuts

- Open a TV app by recording the route from the Home screen. Assign the
  recording to a button on your phone.
- Type a search or paste text into the remote keyboard instead of selecting
  letters on screen.
- Switch between your TV and PS5 from the same remote.
- Run a saved routine from [Home Assistant](prbridge/DOCS.md) or the
  [automation API](docs/guide.md#automation-api).

## Get started

1. [Install Press Rehearsal](docs/install.md) on a dedicated Linux host with
   Bluetooth Classic. For PS5 wake, have a DualSense paired with the console.
2. Open `http://<host>:8765/` on your trusted network. Sign in and choose
   Pair to connect your console or TV.
3. Open Remote and try a direction key. Then [record your first macro](docs/guide.md#record-your-first-macro).

[User guide](docs/guide.md) · [Installation and troubleshooting](docs/install.md) · [Home Assistant setup](prbridge/DOCS.md)

## What this release does (and does not do)

Press Rehearsal sends the keyboard, text, wake, check, and macro actions that
you configure in its web interface. It does not contain a jailbreak, exploit,
payload, or remote-access service. PS5 cold-boot automation can wake the
console, wait for the built-in availability signal, and replay an owner-made
sequence; any JB or HEN steps are macros you explicitly configure.

The host stores remote layout, shortcuts, badges, private checks, macros,
paired-device setup, HEN settings, payload catalog, and run history under
`PRKEY_DATA`. The browser keeps only transient view state, so another browser
on the same installation sees the same configured remote.

For clean installation, upgrade, rollback, and recovery procedures, start with
the [installation guide](docs/install.md). Do not expose the service directly
to the internet; use a trusted LAN or a secured reverse proxy/VPN.

## License

[MIT License](LICENSE) · [Third-party licenses and credits](THIRD_PARTY_LICENSES)
