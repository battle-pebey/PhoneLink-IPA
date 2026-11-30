# PhoneLink

Phone = touchpad, PC screen, gyro steering wheel (virtual Xbox controller) for BeamNG.drive, TV-style remote and AI control.

## Run on PC
1. Run PhoneLink.exe (or `build.bat` to build it yourself).
2. On the ACCOUNT tab, sign in with your email and a password (8+ characters).
3. Sign in on the iPhone app with the **same email and password**. No QR code or address needed.

Both stay signed in. The phone connects by itself whenever the PC is on, at home or away.

## Without Wi-Fi (USB cable)
1. Install iTunes (from apple.com) or the Apple Devices app on the PC, while you still have internet.
2. Plug the iPhone in and tap **Trust** if asked.
3. Open PhoneLink on the PC and the iPhone. The CONNECT tab shows `USB: CONNECTED`.

No Wi-Fi, Personal Hotspot, mobile data or internet is needed, and it works with account sign-in or the QR code.
The app has to be open on screen. (Email codes and the internet-based AI options still need internet on the PC.)

## Account
There is no account server and no password reset. The two sides turn your email and password into the same secret
key, so a typo on either side means they will not find each other: sign out and sign in again. Anyone who knows
both can control your PC, so use a long password you use nowhere else. The password itself is not saved.

For the phone to reach the PC:
- the PC is awake (not asleep), signed in to Windows and online
- PhoneLink is running (ACCOUNT tab > "Start PhoneLink when Windows starts", turned on at first sign-in)
- for use away from home, CONNECT tab > Internet is ON
- one PC per account (with two, the phone connects to whichever reported last)

SIGN OUT on the phone forgets that phone. SIGN OUT on the PC disconnects all account phones. To keep one phone out,
BLOCK it on the CONNECT tab (a removed phone that still knows the password can come back); if the password may be
known to someone else, sign out and use a new one.

**Email codes** (optional, free): to have the PC prove the address is real, turn on 2-Step Verification in your
Gmail account, create an App password (https://myaccount.google.com/apppasswords), enter both on the SETUP tab and
press SEND TEST EMAIL. Without this the address is only checked for its format. SETUP values are stored
unencrypted in `%APPDATA%\PhoneLink\settings.json`; never put them in this repo.

## QR code (other people, or without an account)
CONNECT tab > scan the QR code with the app. That phone then creates its own name or email account on the PC.
The PEOPLE tab shows who is online and lets you block or delete accounts.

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
