# Treadwell Call Recorder (Windows)

You click **Call** in the BD CRM. That's all.

This small program runs in the background on your PC. When you click Call, it records both
sides of the Phone Link call, stops when you hang up, turns the call into words on your PC,
deletes the audio, and sends only the words to the CRM. The words show up on the contact a
minute or two later.

- It records only calls you start with a Call button in the CRM, never a call you dial yourself.
- The audio never leaves your PC and is deleted as soon as the words exist.
- Incoming calls are not recorded.

## Set it up (once)

1. **Make your recorder key.** In the BD CRM, open the BD Admin page and make a recorder key
   for yourself, named after this PC (only the super admin can do this). The key is shown
   **once**: copy it. Try staging first (`https://staging.proposals.wetreadwell.com`) with a
   Test contact.
2. **Install.** Double-click **`Install Call Recorder.bat`** in this folder. The first time
   takes a few minutes. It also makes the recorder start every time you log into Windows (no
   admin rights needed).
3. **Fill in the settings.** Notepad opens the settings file. Fill in two lines and save:
   - `"crm_url"`: the CRM's address, e.g. `"https://staging.proposals.wetreadwell.com"`
   - `"recorder_key"`: the key you copied, e.g. `"twrec_..."`
4. Look for the round **T** icon by the clock (it may sit under the `^` arrow). Within a few
   seconds it turns **green**. Hover over it: it says "Connected as" and your name.
5. In the CRM, the chip at the top of every BD page turns green: **Recorder connected**. Click it to
   see the name of the PC it runs on.

The first start also downloads the speech model (about 500 MB). It needs the internet once.

## Using it

Click **Call** on This Week or on a contact. Talk. Hang up. Nothing else.

| Icon | Means |
|---|---|
| Green | Connected. Waiting for a Call click. |
| Red | Recording a call. |
| Amber | Turning a call into words or sending it, or calls waiting to be sent. |
| Grey | Not connected: offline, not set up, or the key was turned off. The CRM shows "Recorder is off" next to the Call button. |

### What the CRM shows

The chip at the top of every BD page says how your recorder is doing:

| Chip | Means |
|---|---|
| **Recorder connected** (green) | The recorder on one of your PCs checked in within the last 30 seconds. Calls you start with a Call button are recorded. |
| **Recorder not connected** (red) | You have a key, but no recorder checked in lately. It says when it was last seen, or "never connected". Start it with `Start Call Recorder.bat`, or sign out of Windows and back in on that PC. Never connected: install it on this PC and paste the key. |
| **Recorder not set up** (grey) | You have no recorder key. Ask the super admin for one. Calls still dial and the after-a-call sheet still opens. |

Click the chip for what to do. BD Admin lists every key as **Connected**, **Installed, not running**
(with when it was last seen), **Never connected: not installed yet** or **Turned off**, with the
name of the PC its recorder last reported. The recorder sends that name (Windows' computer name) on
every check-in; it is never written to a log.

Click the icon to see what it is doing and how your last call went. The menu has:

- **Settings**: opens the settings file in Notepad. It also writes the names of your PC's
  speakers/headsets and microphones at the bottom, so you can copy one.
- **Open log**: what the recorder did (never your key, never a word of a call).
- **Quit**: stops it until you log in again or double-click `Start Call Recorder.bat`.

### When does it stop recording?

- When the call's sound has been quiet for 4 seconds (you hung up).
- If no call sound came within 60 seconds of the click, it stops. The click is still sent, with
  no words, and the CRM files it as **No answer**. What your microphone picked up is deleted, never
  turned into words. Music or a video on your headset is not call sound.
- After 90 minutes at the latest.

Click Call again (after a ring-out, say) and it makes a second, separate recording. Click Call on
someone else before the first call made any sound and the first click is sent as **No answer**
while the new call is recorded for the person you clicked. You can call down a list: the next call
is recorded while the words of the last one are still being made. A Call click during a call is
ignored.

### Offline?

The words wait on your PC and are sent when the internet is back. The same call is never
filed twice.

## The settings file

It lives at `%LOCALAPPDATA%\Treadwell Call Recorder\config.json`. The recorder picks up a
saved change within a few seconds.

| Setting | What it does |
|---|---|
| `crm_url` | The CRM's address. Must start with `https://`. |
| `recorder_key` | Your key from the BD Admin page. Keep it to yourself. |
| `output_device` | Leave `""` to follow Windows' call device. Or copy a name from `_outputs_on_this_pc` (the headset or speakers you hear calls on). |
| `microphone` | Leave `""` to follow Windows' call microphone. Or copy a name from `_microphones_on_this_pc`. |
| `call_programs` | The program that plays a Phone Link call. `svchost.exe` (proven on Hanz's PC). |
| `advanced` | `quiet_seconds` (4), `no_call_sound_seconds` (60), `max_call_minutes` (90), `dead_air_seconds` (120), `sound_db` (-45), `poll_seconds` (3), `model` (`small`). Change only to tune it. |

## Check it works

1. Quit the recorder (tray menu, Quit).
2. Double-click **`Self-test.bat`**. It checks the settings and the CRM connection, lists your
   devices, records 3 seconds while playing a beep, and loads the speech model. The test audio
   is deleted. It should end with "Self-test passed."
3. Start the recorder again (`Start Call Recorder.bat`), then make a short test call from a
   **Test contact** on staging. Never test on a real customer.

## If something is wrong

| You see | Do this |
|---|---|
| Grey icon, "Not set up" | Settings: fill in `crm_url` and `recorder_key`, save. |
| Grey icon, "That recorder key is not valid" or "turned off" | Make a new key on the BD Admin page, paste it into Settings. |
| Grey icon, "Can't reach the CRM" | Check the internet. Calls wait and are sent later. |
| "this computer's clock is ahead" | The PC's clock is wrong. Set the time automatically in Windows Settings. The calls wait on the PC and are sent once the clock is right. |
| Last call "not sent: ..." | The CRM can never take that call. Its words are deleted; `outbox\rejected` keeps a note of it (no words) for 30 days. |
| "Couldn't record the last call" | The headset or speakers weren't found. Open Settings, check `output_device`, or leave it `""`. Run `Self-test.bat`. |
| "already running" | It is already on. Look for the icon by the clock. |

To stop it starting at login, double-click **`Remove from login.bat`**.

If this folder moves, double-click `Install Call Recorder.bat` again.

## Where things are

`%LOCALAPPDATA%\Treadwell Call Recorder\`:

- `config.json`: the settings (with your key; stays on this PC)
- `recorder.log`: the log
- `calls\`: the audio of a call being recorded or turned into words, deleted right after
- `outbox\`: calls (words only) waiting to be sent
- `models\`: the speech model

---

## For developers

- Python 3.11 (3.12 works), Windows 10/11, no admin rights. `_setup.cmd` makes `.venv` here and
  reinstalls when `requirements.txt` changes.
- `python -m treadwell_recorder [--install | --uninstall | --selftest [--no-model] | --settings | --devices]`
- The CRM side is #846; the routes and the upload's shape are in `docs/bd/api-contract.md`,
  "Call recorder (#846)". Spec #845, ticket #847.

| Module | Job | Windows-only |
|---|---|---|
| `machine.py` | The state machine: idle, recording, transcribing, uploading. Poll (the heartbeat) all the time, start on a fresh intent, decide when the call ended. | no |
| `payload.py` | The upload body, the CRM's limits, Whisper's hints. | no |
| `outbox.py` | The on-disk queue with backoff, and the recordings waiting for words. | no |
| `api.py` | The two recorder routes over HTTPS, with this PC's name on each (`X-Recorder-Computer`, #852). | no |
| `config.py`, `logs.py`, `startup.py` | Settings, the log that hides keys, the Startup shortcut. | no |
| `audio.py` | Capture (from the proven test app): WASAPI loopback + microphone, restart on device change, the call program check. | yes |
| `transcribe.py` | faster-whisper "small", int8 on the CPU. | yes |
| `tray.py`, `app.py`, `selftest.py` | The icon, the wiring, the self-test. | yes |

Tests: `python -m pytest recorder/windows/tests` from the repo root (needs only pytest). They
run without audio devices or Windows. CI runs them through
`backend/tests/test_call_recorder_logic.py`. The real capture is checked by hand with
`Self-test.bat` and a test call.
