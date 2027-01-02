# Using Press Rehearsal

[Install and pair your device](install.md) first. Keep the device screen in view
while you try a new sequence.

## Remote

Select a saved device by tapping its name. Open keyboard input to send text
to a focused field. If a key behaves differently than you expect, open Test
and try it on its own. Test sends real inputs to the active device.

Open Remote → Customize to rename the active device, assign shortcuts or add
macro buttons. Under Device button, choose a state check for the button’s
color and a press action for what happens when you tap it.

| Press action | What happens |
| --- | --- |
| Check only | Requests a status update without sending a key or macro. |
| Saved macro | Opens the confirmation for the selected macro. |
| Remote key | Sends the selected key. |
| Choose by check | Uses the linked check to select the reachable or unavailable action. |

For example, link a TV’s network check and assign a navigation macro to
When reachable. Leave When unavailable set to No action. An unknown result
also stops the choice. The built-in PS5 check uses the latest power reading
for up to 30 seconds. If you press the button while the first reading is
still loading, it waits for that result.
A private check runs again when you press the button.

For a macro button, choose a saved macro and an icon. To make it conditional,
select a check and assign at least one branch. Until then the regular macro
remains active. Tap to review a macro before running it. Hold the device
button, a macro button or a macro shortcut for about 0.6 seconds to run
without the confirmation dialog. Ordinary macro buttons and macro shortcuts
also accept a double tap. Safety checks still apply.

## Record your first macro

1. On your TV, start on the Home screen with a familiar item highlighted.
2. Open Macros → Create, enter a name such as `open-music` and select Create macro.
3. Under Recording, leave Send recorded presses to the active device enabled
   to watch the result. Clear it to capture keys without sending them.
4. Select Start recording. Use the remote to navigate to the app, then stop
   recording and review the steps.
5. Select Save macro at the top or bottom of the editor. Return the TV to
   the same starting position and select Run in the macro library.
6. In Remote → Customize → Macro buttons, add the saved macro and choose an icon.

A completed run means the keys were sent. If the wrong app opens, check the
starting selection and increase the wait before the first missed key.

## PS5 startup

For a sequence that always starts by waking the console, open Macros, select
the macro and choose Edit. In Target and wake, select the PS5, enable Wake
before running and set how long to wait for it to come online. Extra delay
starts after the console is online. Increase it if the PS5 still shows
“Please wait” when the first key arrives.

To wake the console partway through a sequence, insert a Wake PS5 step at
that point. It waits up to 90 seconds for the console to report on or connected
via Bluetooth, then applies the step’s Wait value. Use one wake method per
startup.

If you use HEN, open Settings → HEN detection with your PS5 selected. Enable
detection, enter the service’s TCP port and select Save detection settings.
Use Check HEN status to test it. A successful check means the port accepted a
connection. It cannot tell which screen is open.

- To skip a startup routine when HEN is already running, use Choose by detection.
  Set the active branch to Skip and the inactive branch to your saved routine.
- To wait for HEN after that routine, add Delay → Until detection. Choose a
  timeout and whether to stop or continue if it expires.

## Edit a macro

Select a saved macro and choose Edit. Use Add step to build a sequence or
JSON to edit the step list. Save macro writes the steps and macro settings
together. Discard changes restores the last save and clears Undo. Run uses
the saved steps. If you change the target, wake settings or safety check,
save or discard those changes before running the macro from this browser.

| Action | When to use it |
| --- | --- |
| Tap | Press a key once or several times. Detection-aware taps can vary the count. |
| Hold and Release | Set a hold duration or leave it blank and add a matching Release. |
| Text | Enter up to 64 supported characters into the focused field. |
| Delay | Pause for a fixed time or wait for HEN detection. |
| Wake PS5 | Wake the console and wait for it to come online. |
| Connect device and Disconnect device | Open or close the keyboard connection for a saved device. |
| Choose by detection | Run a saved macro according to HEN status. |
| Choose by network check | Run a saved macro according to a private address or port check. |
| Wait for network check | Pause until a ping or TCP connection succeeds. A timeout stops the run. |

Wait normally runs before the action. Wake PS5 applies it afterward. Release
held keys before sending text, changing devices, waking the console or
branching to another macro. Keep a macro within 32 steps, 80 inputs and
180 seconds of combined waits, timed holds and check timeouts.

Under More options, Skip leaves a step in place and omits it from playback.
Halt ends playback after that step. The red Halt button in the header stops
active actions, including text sends and held keys. It also cancels a button
press that’s still waiting for a check in this browser.

### Wait for a network service

Choose Wait for network check, enter a private IPv4 address and set a timeout
of 1–180 seconds. Leave the port blank for ping or supply a TCP port to wait
for a specific service. The runner waits one second between attempts.

For a custom interval, choose Poll saved check. Select a private check and
review its address and port. For example, set Poll every to 2 seconds and
Timeout to 30 seconds to wait for a service to start. The macro continues
on the first successful check and stops if the wait expires. Intervals range
from 0.2 to 60 seconds. The step saves a copy of the address and port.
The browser that started the run updates the matching badge as results
arrive. If you change the check’s address or port, update the step too.

## Checks and safety

In Settings → Badges, choose which indicators to show. PlayStation and TV
badge choices are saved separately. Under Private checks,
select Add check, give it a name and enter a private IPv4 address. Choose the
expected state and select Check now. Tap its badge to check again. The badge
color reflects the expected state, so green can mean offline if that’s what
you selected.

In the macro editor, use Safety check to require Available or Unavailable
before launching a macro from the panel. For example, require Available for
a shutdown sequence. Leave Run if check is unknown cleared to block an
uncertain result. Select No safety check to remove the condition, then save.

The server checks the condition before the macro wakes a device or sends
keys, including runs from the API or MQTT. If a step calls another macro,
that macro’s check runs when the branch starts. A blocked branch stops the
sequence. Earlier steps have already run.

Private safety checks save a copy of the address and port with the macro.
If the address changes, select the updated check and save again. If an older
macro asks for an address, open it in the browser where you created the
check and save the link. A missing address blocks playback even when you
allow unknown results.

The PS5 check treats standby and “off or unreachable” as unavailable.
A network failure can look like a powered-off console. Verify the screen
before relying on a shutdown sequence.

## Run history and logs

Macros → Run history shows recent outcomes, start times and durations when
available. The server keeps up to 50 named results. Use Log to investigate a
failed action. The activity log clears on restart. Keypress logging can
reveal sensitive input, so turn it off before typing passwords.

## Back up and restore

Open Settings → Backup and restore. Export saves one macro from the macro
editor. Backup downloads
the library, supported settings and payload catalog. Keep the file private
because macro steps can contain typed text and network addresses.

Before restoring, finish recording and save or discard pending edits.
Choose Add or update only to keep unrelated entries. Replace library removes
macros absent from the backup and replaces the payload catalog if supplied.
Select Restore, confirm and review the result for skipped settings.

Remote layouts, shortcuts, badge preferences and private checks are stored on
the Press Rehearsal host and are included in the host data directory. A new
browser on the same installation sees the same remote. For a host migration,
also preserve the [service data and Bluetooth pairing](install.md#upgrades).
Before downgrading to an older version, make a backup: older versions can
discard TV-specific badge choices when saving remote settings. Restore the
backup after upgrading again to recover those choices; review its contents and
restore mode because restoring settings can replace changes made since it was
created.

## Home Assistant and notifications

Use the [Home Assistant app](../prbridge/DOCS.md) for sidebar access or
[configure MQTT](install.md#configuration-and-optional-integrations) for
discovery of controls, saved macros and the latest result.

Notify PS5 requires the PS5 Home Assistant ELF, console pop-ups, a shared
MQTT broker and the twelve hexadecimal characters from the console’s
availability topic as `PRKEY_NOTIFY_DEVICE_ID`. A successful send confirms
publication to the broker. Check the console for delivery.

If you use Payload Manager, refresh the catalog before selecting an entry.
Check whether it’s already running before requesting a start.

## Automation API

Open Settings → Automation API directly on the server. Reveal the automation
token or generate one and store it in your automation’s secret store.
Generating a replacement invalidates the previous automation token. Update
any clients that use it, including the Home Assistant sidebar.

In Request builder, choose Get status first. The generated cURL command reads
the token from `PRKEY_TOKEN` in the client environment. Keep the token out of
shell history. All paths below start with `/api/v1`.

| Request | Purpose |
| --- | --- |
| `GET /status`, `GET /connection`, `GET /health` | Inspect the service, Bluetooth connection and device status. |
| `GET /keycodes`, `POST /keys`, `POST /text` | List keys or send input. |
| `GET /macros` | List saved names. |
| `GET`, `POST`, `DELETE /macros/{name}` | Read, save or delete a macro. |
| `POST /macros/{name}/run` | Start a saved macro and receive a job ID. |
| `GET /jobs/{id}`, `POST /jobs/{id}/cancel` | Inspect a job or request cancellation. |
| `POST /macros/stop` | Halt active actions. |
| `GET /macro-history` | Read recent results. |
| `GET /backup`, `POST /backup/restore` | Download or restore a backup. |
| `GET /remote-config`, `POST /remote-config` | Read or update the shared remote layout and checks. |
| `POST /power/on` | Request a PS5 wake. |
| `GET /hen`, `POST /health/check` | Check HEN or a private network address. |
| `GET /payloads`, `POST /payloads/refresh`, `POST /payloads/start` | Read, refresh or start a catalog entry. |

Use the returned job ID to check the outcome of a run. The service accepts
one keyboard operation at a time. If it reports busy, check the active job
before retrying.

To update remote settings, fetch `/remote-config`, edit the returned complete
`config` object, and include its `revision` as `_revision` in the object sent
to `POST /remote-config`. This endpoint replaces the complete configuration;
omitted fields reset to their defaults. Do not send only the fields you changed.
The response contains the saved settings and a new `_revision`. A missing
revision returns HTTP 428; a stale revision returns HTTP 409 without saving.
Reload the latest settings and reconcile changes before trying again. Older
API clients must add this precondition before updating remote settings.
