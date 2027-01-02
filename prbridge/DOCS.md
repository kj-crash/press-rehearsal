# Connect Home Assistant to Press Rehearsal

Use the sidebar to open the remote inside Home Assistant. For buttons and
sensors you can use in automations, [set up MQTT discovery](../docs/install.md#configuration-and-optional-integrations).
You can use either feature independently.

## Add the sidebar

You’ll need a running [Press Rehearsal server](../docs/install.md), a Home
Assistant installation that supports apps and an administrator account.

1. Open the Home Assistant app store. Under Repositories, add
   `https://github.com/kj-crash/press-rehearsal`. Install Press Rehearsal.
2. Open Press Rehearsal directly in a browser. Go to Settings → Automation API
   and choose Reveal token. If you don’t have one, select Generate token.
   Generating a new token invalidates the previous one.
3. Open the app configuration in Home Assistant. Set `server_url` to the
   server address including the scheme and port, such as
   `http://192.168.1.20:8765`. Leave off any path.
4. Paste the automation token into `token`. Leave it empty only if you have
   deliberately disabled server authentication on a trusted network.
5. Save and start the app. Open its web UI and check that your devices and
   macros appear. Enable Show in sidebar for quick access.

The sidebar is restricted to administrators. The app keeps the token in its
options and sends it to the server. HTTP carries that traffic in plain text.
Use a trusted network or HTTPS with a trusted certificate.

## Troubleshooting

- If the panel won’t load, check that Home Assistant can reach the server
  address. A loopback address points back to the app itself.
- If the server rejects the token, reveal it directly on the server, update
  the app options and restart the app.
- If the panel works but entities are missing, check that the server and
  Home Assistant use the same MQTT broker. Removing the sidebar leaves
  the server and MQTT entities in place.
