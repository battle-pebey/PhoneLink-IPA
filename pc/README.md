# PhoneLink

Phone = touchpad, PC screen, gyro steering wheel (virtual Xbox controller) for BeamNG.drive, TV-style remote and AI control.

## Run on PC
1. Run PhoneLink.exe (or `build.bat` to build it yourself).
2. Open the iPhone app and scan the QR code.
3. On the phone, create an account (name + password), then sign in.

## Accounts
Set up at least one of these on the PC (SETUP tab), then reopen the phone app:

**Email codes** (free): in your Google account turn on 2-Step Verification, create an App password
(https://myaccount.google.com/apppasswords) and enter your Gmail address and that password. Press SEND TEST EMAIL.

**Sign in with Google** (free): at https://console.cloud.google.com create a project, set up the OAuth consent screen
(add your testers or publish it), then Credentials > Create credentials > OAuth client ID >
"TVs and Limited Input devices". Enter the client ID and secret.

Until one is set up, accounts are a plain name and password and are NOT verified.
The PEOPLE tab shows who is online and lets you block or delete accounts. Any paired phone with a real email can
create an account, so also remove the device to lock someone out. SETUP values are stored unencrypted in
`%APPDATA%\PhoneLink\settings.json`; never put them in this repo.

## TV tab
Portrait remote: media keys, volume, arrows, streaming sites and Close tab. It controls the PC, not a TV set.

## AI tab
The AI only proposes steps; nothing runs until you tap Run. It cannot see the screen. First one available is used:
1. **Ollama** (free, no account, runs on the PC): install from https://ollama.com then run `ollama pull llama3.2`.
2. **Cloudflare Workers AI** (free daily limit, needs a free account): enter account ID and API token in SETUP.
   Your requests are sent to Cloudflare.
3. **Claude Code**, if installed and signed in (needs a paid Claude plan).

Without any of these: `open youtube`, `search cats`, `type hello`, `press enter`, `close tab`, `play`, `mute`.

## BeamNG
- Drive tab: hold the phone like a wheel, tap Calibrate, tweak Range.
- BeamNG > Options > Controls: pick "Xbox 360 Controller".
- Allow port 8443 in Windows Firewall if prompted.
