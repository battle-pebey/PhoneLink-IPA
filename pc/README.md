# PhoneLink

Phone = touchpad, PC screen, gyro steering wheel (virtual Xbox controller) for BeamNG.drive, TV-style remote and AI control.

## Run on PC
1. Run PhoneLink.exe (or `build.bat` to build it yourself).
2. Open the iPhone app and scan the QR code.
3. On the phone, create an account (name + password), then sign in.

## Accounts
Accounts live only on your PC (`%APPDATA%\PhoneLink`). The PEOPLE tab shows who is online and what they did,
and lets you block or delete accounts. Anyone with a paired phone can create an account, so to remove someone
completely, also remove their device on the CONNECT tab.

## TV tab
Media keys, volume, arrows and shortcuts to streaming sites on the PC. It controls the PC, not a TV set.

## AI tab
- Basic commands need nothing: `open youtube`, `search cats`, `type hello`, `press enter`, `play`, `mute`.
- Anything else goes to Claude Code on your PC. Install it, run `claude` once and sign in yourself.
  No API key is needed with a paid Claude plan (Pro/Max/Team/Enterprise). The free plan does not include it.
  PhoneLink never sees your login.
- The AI only proposes steps. Nothing runs until you tap Run. It cannot see the screen.
- If you give PhoneLink to other people, each one uses their own Claude Code sign-in on their own PC. Check
  Anthropic's terms for apps that run Claude Code: https://code.claude.com/docs/en/legal-and-compliance

## BeamNG
- Drive tab: hold the phone like a wheel, tap Calibrate, tweak Range.
- BeamNG > Options > Controls: pick "Xbox 360 Controller".
- Allow port 8443 in Windows Firewall if prompted.
