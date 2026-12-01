# Treadwell Call Test

A one-window Mac app that checks one thing before we build automatic call recording: can an app on
RJ's Mac hear **both** people on a call he places from his Mac on his Verizon number? Apple doesn't
document it, so we test it.

It records two short files per test call, the other person (everything the Mac plays) and RJ (his
microphone), and a log naming every program that played or recorded sound during the call. Nothing
leaves the Mac until RJ presses **Send results**.

## For RJ (about 15 minutes)

Two rounds, in this order: first the test app with a normal phone call dialled on the Mac, then the
same test with the call started from the BD CRM's **Call** button.

**Before you start:**

- Apple menu → **About This Mac**. It should say **Apple M1** or newer and **macOS 14.4** or newer
  (Sonoma or Sequoia is fine). If not, stop and tell Hanz.
- Your Mac must be able to call from your Verizon number. On your iPhone: **Settings → Apps →
  Phone → Calls on Other Devices**, switch it on and switch your Mac on. On the Mac: open
  **FaceTime → Settings** and tick **Calls from iPhone**. Keep the iPhone nearby, on the same
  Wi-Fi.
- **Close any online meeting** (Google Meet, Zoom, Teams) and anything else playing sound. The app
  records everything the Mac plays, so a meeting gets recorded instead of the call.
- Call a Treadwell colleague, never a customer.

**Set up the app (once):**

1. **Open the file Hanz sent** (`Treadwell-Call-Test.zip`). Drag **Treadwell Call Test** into
   **Applications**.
2. **Open it.** The first time, the Mac says it can't check the app. Click **Done**, then open
   **System Settings → Privacy & Security**, scroll down and click **Open Anyway**. You only do this
   once.
3. **Step 1, Allow:** click **Allow** next to *Microphone* and say yes. Then click **Allow** next to
   *The Mac's sound*. You'll hear a short chime. If the Mac asks to record its sound, say yes. If it
   shows a warning, click **Open System Settings**, switch **Treadwell Call Test** on, and click
   **Check again**.

**Round 1: the test app with a normal phone call**

A normal phone call goes out on your Verizon number through your iPhone. **Not** the **New FaceTime**
button (FaceTime only), and **not** FaceTime Audio: your colleague's phone must ring as a normal call
from your number, not say "FaceTime".

4. **Test call 1, AirPods in:** press **Start**. Open **Contacts**, click your colleague, then hold
   **Control** and click the round **Call** button under the name. Pick their **mobile number** (the
   one with the phone icon), not **FaceTime Audio**. Ask your colleague: did it ring as a normal call
   from your number? Talk for about 3 minutes, hang up, press **Stop**.
5. **Test call 2, AirPods out:** the same again on the Mac's speakers. 3 minutes, hang up, **Stop**.
6. **Step 3:** press **Send results**. Mail opens with the results attached. Send it to Hanz, and
   say what your colleague's phone showed. If you don't use the Mail app, a Finder window opens on
   the results file instead (`Treadwell-Call-Test-Results.zip`, about 10 MB). Attach it to an email
   to Hanz.

Both green bars should move during a call: *Other person* when your colleague talks, *You* when you
talk.

**Round 2: the same test from the BD CRM (after Hanz says round 1 passed)**

7. In the BD CRM, add your colleague as a contact under a company called **Treadwell (test)**.
8. Press **Start** in the test app. Open the test contact in the BD CRM and click **Call**. Chrome
   asks to open FaceTime: click **Open**. If the Mac asks to call using your iPhone, click **Call**.
9. Talk for about 3 minutes, hang up, close the **How did it go?** box with the **X** (so nothing is
   logged), and press **Stop**. Do it once with AirPods and once on the speakers, then **Send
   results** again. Archive the test contact afterwards.

## For us

- Build: pushed to the `test-kit/call-recorder` branch, `.github/workflows/call-test-mac.yml` builds
  it on a GitHub Mac (`build.sh`, plain `swiftc`, no Xcode project) and uploads the zip as the run's
  artifact. Ad-hoc signed: no Apple Developer account, hence the one-time Open Anyway.
- Needs macOS 14.4+ (Core Audio process taps and the audio process list). The plan targets macOS 26.
- Results folder: `~/Library/Application Support/Treadwell Call Test/` with `test1-them.m4a`,
  `test1-you.m4a`, `test2-*`, and `log.txt`.
- A recorder that stops mid-call is restarted within about a second into a numbered part
  (`test1-them-part2.m4a`, …), and the log says why: the sound moved to another device, the device
  changed sample rate (AirPods entering call mode), or no sound data for over 2 s. The seconds
  counts run across all parts. More than one part means the background recorder must handle that
  same switch.
- **Pass:** each test's *Other person* track has speech for most of the call (the log line "sound in
  N of M s"), and the log names the process playing call audio. That process is what the background
  recorder will watch for.
- The other person is captured from everything the Mac plays, so notification sounds during the call
  land in that track too. That's fine for the test.
