"""PhoneLink for Windows: pair phones, control internet access, manage devices and accounts."""
import os, sys, threading, time
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk
import ai, auth, core, startup

BG, PANEL, LINE, INK, DIM = "#0f0f0e", "#171715", "#2e2e29", "#e9e6dc", "#8a867a"
AMBER, RED, GREEN = "#ffb000", "#e5533d", "#7fd26a"
MONO, SANS = "Consolas", "Segoe UI"


def make_qr(text, size=186):
    import qrcode
    q = qrcode.QRCode(border=2, box_size=8)
    q.add_data(text); q.make(fit=True)
    img = q.make_image(fill_color="#111111", back_color="#f1eee4")
    img = img.get_image() if hasattr(img, "get_image") else img
    return img.convert("RGB").resize((size, size), Image.NEAREST)


def when(t):
    return time.strftime("%b %d  %H:%M", time.localtime(t))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PhoneLink")
        self.configure(bg=BG)
        self.geometry("560x760")
        self.minsize(540, 720)
        src = Image.open(core.res("web", "icon-192.png")).convert("RGBA")
        self._logo = ImageTk.PhotoImage(src.resize((34, 34), Image.LANCZOS))
        self._winicon = ImageTk.PhotoImage(src.resize((64, 64), Image.LANCZOS))
        self.iconphoto(True, self._winicon)
        self.S = core.State()
        core.start(self.S)
        self._qr_text = self._qr_img = None
        self._sigs = {}
        self._ai_name = None
        self._acct_busy, self._acct_result, self._acct_note, self._acct_view = False, None, "", None
        self._apply_autostart()
        threading.Thread(target=self._find_ai, daemon=True).start()
        self._style()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._poll()
        if "--minimized" in sys.argv:
            self.iconify()

    # ---------- UI ----------
    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=INK, rowheight=28,
                     borderwidth=0, font=(SANS, 10))
        st.configure("Treeview.Heading", background=LINE, foreground=DIM, relief="flat", font=(MONO, 9, "bold"))
        st.map("Treeview", background=[("selected", AMBER)], foreground=[("selected", "#14110a")])
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=PANEL, foreground=DIM, padding=(18, 7), font=(MONO, 10, "bold"))
        st.map("TNotebook.Tab", background=[("selected", AMBER)], foreground=[("selected", "#14110a")])

    def section(self, parent, num, title):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", padx=22, pady=(12, 0))
        tk.Label(f, text=f"{num}  {title.upper()}".strip(), bg=BG, fg=AMBER, font=(MONO, 9, "bold")).pack(anchor="w", pady=(0, 8))
        return f

    def label(self, parent, text="", fg=DIM, font=(SANS, 9), **kw):
        return tk.Label(parent, text=text, bg=BG, fg=fg, font=font, justify="left", **kw)

    def button(self, parent, text, cmd, danger=False):
        return tk.Button(parent, text=text, command=cmd, bg="#3a1b1b" if danger else PANEL,
                         fg="#ffb3a8" if danger else INK, relief="flat", bd=0, padx=14, pady=6,
                         font=(MONO, 9, "bold"), cursor="hand2", highlightthickness=1, highlightbackground=LINE)

    def table(self, parent, columns, height):
        t = ttk.Treeview(parent, columns=[c[0] for c in columns], show="headings", height=height, selectmode="browse")
        for col, text, width in columns:
            t.heading(col, text=text, anchor="w")
            t.column(col, width=width, anchor="w")
        t.pack(fill="x")
        return t

    def _build(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=22, pady=(16, 4))
        tk.Label(head, image=self._logo, bg=BG).pack(side="left")
        self.label(head, "PHONELINK", INK, (MONO, 16, "bold")).pack(side="left", padx=10)
        self.status = self.label(self, font=(MONO, 10, "bold"), anchor="w")
        self.status.pack(fill="x", padx=22, pady=(2, 10))

        book = ttk.Notebook(self)
        book.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        account, connect, people, setup = (tk.Frame(book, bg=BG) for _ in range(4))
        book.add(account, text="ACCOUNT")
        book.add(connect, text="CONNECT")
        book.add(people, text="PEOPLE")
        book.add(setup, text="SETUP")
        self._build_setup(setup)
        self._build_account(account)
        if self.S.account_email():
            book.select(connect)

        f = self.section(connect, "01", "Pair a phone")
        row = tk.Frame(f, bg=BG); row.pack(fill="x")
        box = tk.Frame(row, width=190, height=190, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        box.pack(side="left"); box.pack_propagate(False)
        self.qr = tk.Label(box, bg=PANEL, fg=DIM, font=(MONO, 9, "bold")); self.qr.pack(fill="both", expand=True)
        r = tk.Frame(row, bg=BG); r.pack(side="left", padx=18, fill="both", expand=True)
        self.label(r, "Open the PhoneLink app on your\niPhone and scan this code.\nAny network works.").pack(anchor="w")
        self.code_lbl = self.label(r, fg=INK, font=(MONO, 28, "bold")); self.code_lbl.pack(anchor="w", pady=(12, 0))
        self.exp_lbl = self.label(r, font=(MONO, 8)); self.exp_lbl.pack(anchor="w")
        b = tk.Frame(r, bg=BG); b.pack(anchor="w", pady=(12, 0))
        self.pair_btn = self.button(b, "", lambda: self.S.set_pairing(not self.S.pairing)); self.pair_btn.pack(side="left")
        self.button(b, "NEW CODE", self._new_code).pack(side="left", padx=8)

        f = self.section(connect, "02", "Internet access")
        row = tk.Frame(f, bg=BG); row.pack(fill="x")
        self.remote_btn = self.button(row, "", self._toggle_remote); self.remote_btn.pack(side="left")
        self.remote_lbl = self.label(row, font=(MONO, 9), wraplength=340, anchor="w"); self.remote_lbl.pack(side="left", padx=14)

        f = self.section(connect, "", "No Wi-Fi? Use the cable")
        self.label(f, "Plug the iPhone in by USB and open PhoneLink on it. No hotspot or internet needed. "
                   "This PC needs iTunes or the Apple Devices app.",
                   wraplength=490, anchor="w").pack(anchor="w")
        self.usb_lbl = self.label(f, font=(MONO, 9, "bold"), anchor="w"); self.usb_lbl.pack(anchor="w", pady=(4, 0))

        f = self.section(connect, "03", "Devices")
        self.tree = self.table(f, (("name", "DEVICE", 180), ("state", "STATUS", 90), ("user", "ACCOUNT", 110), ("seen", "LAST SEEN", 120)), 3)
        r = tk.Frame(f, bg=BG); r.pack(fill="x", pady=(10, 0))
        self.button(r, "BLOCK / ALLOW", self._toggle_allow).pack(side="left")
        self.button(r, "REMOVE", self._remove, True).pack(side="left", padx=8)

        f = self.section(people, "04", "Accounts")
        self.users = self.table(f, (("name", "ACCOUNT", 220), ("state", "STATUS", 130), ("seen", "LAST SIGN-IN", 150)), 6)
        r = tk.Frame(f, bg=BG); r.pack(fill="x", pady=(10, 0))
        self.button(r, "BLOCK / ALLOW", self._toggle_user).pack(side="left")
        self.button(r, "DELETE", self._remove_user, True).pack(side="left", padx=8)

        f = self.section(people, "05", "Who did what")
        self.log = tk.Text(f, height=14, bg=PANEL, fg=INK, font=(MONO, 9), relief="flat", wrap="word", state="disabled")
        self.log.pack(fill="x")

        f = self.section(people, "06", "System")
        self.ctl_lbl = self.label(f, wraplength=490, anchor="w"); self.ctl_lbl.pack(anchor="w")
        self.ai_lbl = self.label(f, wraplength=490, anchor="w"); self.ai_lbl.pack(anchor="w", pady=(4, 0))

        credit = tk.Frame(self, bg=BG)
        credit.pack(side="bottom", pady=(0, 8))
        tk.Label(credit, text="Steering wheel the application direccio Icon by Icons8 on ", bg=BG, fg="#6b6a60", font=(SANS, 6)).pack(side="left")
        link = tk.Label(credit, text="Icon-Icons.com", bg=BG, fg="#8c8b80", font=(SANS, 6, "underline"), cursor="hand2")
        link.pack(side="left")
        link.bind("<Button-1>", lambda e: __import__("webbrowser").open("https://icon-icons.com/authors/10-icons8"))

    def _build_account(self, parent):
        f = self.section(parent, "00", "Your account")
        self.label(f, "Sign in here and in the iPhone app with the same email and password.\n"
                   "The phone then connects by itself whenever this PC is on.", wraplength=490,
                   anchor="w").pack(anchor="w", pady=(0, 10))

        def entry(box, text, secret=False):
            row = tk.Frame(box, bg=BG); row.pack(fill="x", pady=2)
            self.label(row, text, width=20, anchor="w").pack(side="left")
            e = tk.Entry(row, bg=PANEL, fg=INK, insertbackground=INK, relief="flat", font=(SANS, 11),
                         show="*" if secret else "")
            e.pack(side="left", fill="x", expand=True, ipady=5)
            e.bind("<Return>", lambda ev: self._account_submit())
            return e

        self.acct_out = tk.Frame(f, bg=BG)
        self.email_in = entry(self.acct_out, "Email")
        self.pass_in = entry(self.acct_out, "Password (8+)", True)
        self.pass2_in = entry(self.acct_out, "Password again", True)
        self.code_box = tk.Frame(self.acct_out, bg=BG)
        self.code_in = entry(self.code_box, "Code from email")
        self.signin_btn = self.button(self.acct_out, "SIGN IN", self._account_submit)
        self.signin_btn.pack(anchor="w", pady=(8, 0))

        self.acct_in = tk.Frame(f, bg=BG)
        self.who_lbl = self.label(self.acct_in, fg=GREEN, font=(SANS, 13, "bold"), anchor="w", wraplength=490)
        self.who_lbl.pack(anchor="w", pady=(0, 10))
        self.button(self.acct_in, "SIGN OUT", self._account_out, True).pack(anchor="w")

        self.acct_lbl = self.label(f, fg=AMBER, wraplength=490, anchor="w")
        self.acct_lbl.pack(side="bottom", fill="x", pady=(10, 0))

        f = self.section(parent, "  ", "Stay available")
        self.auto_var = tk.BooleanVar(value=bool(self.S.settings.get("autostart")))
        tk.Checkbutton(f, text="Start PhoneLink when Windows starts", variable=self.auto_var, command=self._toggle_auto,
                       bg=BG, fg=INK, selectcolor=PANEL, activebackground=BG, activeforeground=INK, bd=0,
                       highlightthickness=0, state="normal" if startup.supported() else "disabled").pack(anchor="w")
        self.label(f, "The PC must be awake, signed in to Windows and online. A sleeping PC cannot be reached.",
                   wraplength=490, anchor="w").pack(anchor="w", pady=(4, 0))

    def _show_account(self):
        email = self.S.account_email()
        if email != self._acct_view:
            self._acct_view = email
            self.acct_in.pack_forget(); self.acct_out.pack_forget()
            if email:
                self.who_lbl.config(text="Signed in as " + email)
                self.acct_in.pack(fill="x")
            else:
                self.code_box.pack_forget()
                self.signin_btn.config(text="SIGN IN")
                self.acct_out.pack(fill="x")
        self.acct_lbl.config(text=self._acct_note)

    def _account_submit(self):
        if self._acct_busy or self.S.account_email():
            return
        if self.code_box.winfo_manager():
            code = self.code_in.get()
            work = lambda: self.S.account_confirm(code)
        else:
            email, password = self.email_in.get(), self.pass_in.get()
            if password != self.pass2_in.get():
                self._acct_note = "The two passwords are different."
                return
            work = lambda: self.S.account_begin(email, password)
        self._acct_busy, self._acct_note = True, "Working..."

        def go():
            try:
                self._acct_result = work()
            except Exception as e:
                self._acct_result = f"Error: {e}"
        threading.Thread(target=go, daemon=True).start()

    def _account_done(self, result):
        self._acct_busy = False
        if result == "ok":
            for box in (self.pass_in, self.pass2_in, self.code_in):
                box.delete(0, "end")
            self._acct_note = "Now sign in on the iPhone app with the same email and password."
            if self.S.settings.get("autostart") is None:
                self.auto_var.set(True)
                self._toggle_auto()
        elif result == "code":
            self.code_box.pack(fill="x", before=self.signin_btn)
            self.signin_btn.config(text="CONFIRM CODE")
            self._acct_note = "We emailed you a 6-digit code. Check spam too."
        else:
            if result == "expired":
                self.code_box.pack_forget()
                self.signin_btn.config(text="SIGN IN")
            self._acct_note = {
                "bademail": "Enter a real email address.", "badpass": "Use a password of at least 8 characters.",
                "wait": "Wait a minute before asking for another code.", "badcode": "Wrong code.",
                "mailfail": "Could not send the email. Check SETUP.", "expired": "The code expired. Sign in again.",
                "blocked": "This account is blocked (see PEOPLE)."}.get(result, result)

    def _account_out(self):
        if messagebox.askyesno("Sign out", "Sign out on this PC? Phones signed in to this account are disconnected."):
            self.S.account_sign_out()
            self._acct_note = "Signed out."

    def _apply_autostart(self):
        if startup.supported() and self.S.settings.get("autostart") is not None:
            try:
                startup.set_autostart(self.S.settings["autostart"])     # also follows a moved exe
            except OSError:
                pass

    def _toggle_auto(self):
        self.S.settings["autostart"] = bool(self.auto_var.get())
        self.S.save_settings()
        self._apply_autostart()

    def _close(self):
        if self.S.account_email():
            keep = messagebox.askyesnocancel("PhoneLink", "Keep running so your phone can still connect?\n\n"
                                             "Yes: minimize to the taskbar\nNo: quit PhoneLink")
            if keep is None:
                return
            if keep:
                self.iconify()
                return
        os._exit(0)

    def _build_setup(self, parent):
        self.fields = {}
        for num, title, note, rows in (
            ("07", "Email codes", "Optional: a code is emailed to prove an address. Needs a Gmail address and an App password.",
             (("mail_user", "Email address", False), ("mail_password", "App password", True),
              ("mail_host", "Mail server (empty = Gmail)", False))),
            ("08", "AI", "Ollama on this PC needs nothing here. Cloudflare needs your account ID and a Workers AI token.",
             (("ollama_model", "Ollama model (empty = first)", False), ("cf_account", "Cloudflare account ID", False),
              ("cf_token", "Cloudflare API token", True)))):
            f = self.section(parent, num, title)
            self.label(f, note, wraplength=490, anchor="w").pack(anchor="w", pady=(0, 4))
            for key, text, secret in rows:
                row = tk.Frame(f, bg=BG); row.pack(fill="x", pady=1)
                self.label(row, text, width=26, anchor="w").pack(side="left")
                e = tk.Entry(row, bg=PANEL, fg=INK, insertbackground=INK, relief="flat", show="*" if secret else "")
                e.insert(0, self.S.settings.get(key, ""))
                e.pack(side="left", fill="x", expand=True, ipady=3)
                self.fields[key] = e
        f = tk.Frame(parent, bg=BG); f.pack(fill="x", padx=22, pady=12)
        self.button(f, "SAVE", self._save_setup).pack(side="left")
        self.button(f, "SEND TEST EMAIL", self._test_mail).pack(side="left", padx=8)
        self._setup_note = "Saved only on this PC."
        self.setup_lbl = self.label(parent, wraplength=500, anchor="w"); self.setup_lbl.pack(fill="x", padx=22)

    def _save_setup(self):
        for key, entry in self.fields.items():
            self.S.settings[key] = entry.get().strip()
        self.S.save_settings()
        self._setup_note = "Saved. Reopen the phone app to see the new sign-in options."
        threading.Thread(target=self._find_ai, daemon=True).start()

    def _test_mail(self):
        self._save_setup()
        if not auth.methods(self.S.settings)["email"]:
            self._setup_note = "Fill in the email address and app password first."
            return
        self._setup_note = "Sending..."
        settings = dict(self.S.settings)

        def go():
            try:
                auth.send_mail(settings, settings["mail_user"], "PhoneLink test", "Email codes are working.")
                self._setup_note = "Test email sent to " + settings["mail_user"]
            except Exception as e:
                self._setup_note = f"Could not send: {e}"
        threading.Thread(target=go, daemon=True).start()

    def _find_ai(self):
        self._ai_name = ai.available(self.S.settings) or ""

    # ---------- actions ----------
    def _pick(self, tree, what):
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("PhoneLink", f"Select {what} first.")
            return None
        return sel[0]

    def _new_code(self):
        if self.S.pairing:
            self.S.new_code()
        else:
            self.S.set_pairing(True)

    def _toggle_remote(self):
        if self.S.remote_enabled:
            self.S.set_remote(False)
        elif messagebox.askokcancel("Internet access", "This makes PhoneLink reachable from the internet through a private "
                                    "Cloudflare link.\n\nControlling the PC needs your account or a paired phone. "
                                    "Turn it off any time.\n\nTurn on?"):
            self.S.set_remote(True)

    def _toggle_allow(self):
        did = self._pick(self.tree, "a device")
        if did:
            self.S.set_allowed(did, not self.S.devices.get(did, {}).get("allowed", True))

    def _remove(self):
        did = self._pick(self.tree, "a device")
        if did and messagebox.askyesno("Remove device", "Remove this phone? A phone signed in to your account can come back by "
                                   "itself: use BLOCK to keep it out."):
            self.S.remove(did)

    def _toggle_user(self):
        name = self._pick(self.users, "an account")
        if name:
            user = self.S.accounts.get(name)
            if user:
                self.S.set_account_blocked(name, not user["blocked"])

    def _remove_user(self):
        name = self._pick(self.users, "an account")
        if name and messagebox.askyesno("Delete account", f"Delete the account {name}?"):
            self.S.remove_account(name)

    # ---------- refresh ----------
    def _fill(self, tree, rows):
        if self._sigs.get(tree) == rows:
            return
        self._sigs[tree] = rows
        keep = tree.selection()
        tree.delete(*tree.get_children())
        for iid, values in rows:
            tree.insert("", "end", iid=iid, values=values)
        if keep and tree.exists(keep[0]):
            tree.selection_set(keep[0])

    def _poll(self):
        S = self.S
        S.refresh_code()
        snap = S.snapshot()
        online = [n for (_, n, a, o, _) in snap if o]
        if S.error:
            txt, color = f"SERVER ERROR: {S.error}", RED
        elif online:
            txt, color = "PAIRED  /  " + ", ".join(online).upper() + " ONLINE", GREEN
        elif S.account_email():
            txt, color = "SIGNED IN  /  WAITING FOR PHONE", AMBER
        elif snap:
            txt, color = "PAIRED  /  WAITING FOR PHONE", AMBER
        elif S.pairing:
            txt, color = "NOT PAIRED  /  READY TO PAIR", AMBER
        else:
            txt, color = "NOT PAIRED  /  PAIRING IS OFF", RED
        self.status.config(text="●  " + txt, fg=color)

        if self._acct_result is not None:
            result, self._acct_result = self._acct_result, None
            self._account_done(result)
        self._show_account()

        link = S.pair_link()
        if link:
            if link != self._qr_text:
                self._qr_text, self._qr_img = link, ImageTk.PhotoImage(make_qr(link))
            self.qr.config(image=self._qr_img, text="")
            left = max(0, int(S.code_exp - time.time()))
            self.code_lbl.config(text=f"{S.code[:3]} {S.code[3:]}", fg=INK)
            self.exp_lbl.config(text=f"NEW CODE IN {left // 60}:{left % 60:02d}")
        else:
            self._qr_text = None
            self.qr.config(image="", text="PAIRING OFF")
            self.code_lbl.config(text="--- ---", fg=LINE)
            self.exp_lbl.config(text="TURN PAIRING ON TO ADD A PHONE")
        for btn, on, name in ((self.pair_btn, S.pairing, "PAIRING"), (self.remote_btn, S.remote_enabled, "INTERNET")):
            btn.config(text=f"{name}: {'ON' if on else 'OFF'}", bg=AMBER if on else PANEL, fg="#14110a" if on else INK,
                       activebackground=AMBER if on else PANEL)
        line = S.remote_status + ("\n" + S.remote_url.replace("https://", "") if S.remote_url else "")
        self.remote_lbl.config(text=line, fg=GREEN if S.remote_url else DIM)

        text, color = {"ok": ("USB: CONNECTED", GREEN),
                       "noapp": ("USB: IPHONE FOUND. OPEN PHONELINK ON IT AND TAP TRUST", AMBER),
                       "nophone": ("USB: NO IPHONE PLUGGED IN", DIM),
                       "noapple": ("USB: INSTALL ITUNES OR APPLE DEVICES, THEN OPEN IT", AMBER)
                       }[S.usb.state if S.usb else "nophone"]
        self.usb_lbl.config(text=text, fg=color)

        self._fill(self.tree, [(did, (name, "BLOCKED" if not allowed else ("ONLINE" if onl else "OFFLINE"),
                                      S.user_of(did), "now" if onl else when(seen)))
                               for did, name, allowed, onl, seen in snap])
        active = S.users_online()
        self._fill(self.users, [(name, (name, "BLOCKED" if blocked else ("ONLINE" if name in active else "OFFLINE"), when(seen)))
                                for name, blocked, seen in S.accounts.snapshot()])
        recent = "".join(reversed(S.accounts.recent(60)))
        if recent != self._sigs.get("log"):
            self._sigs["log"] = recent
            self.log.config(state="normal")
            self.log.delete("1.0", "end")
            self.log.insert("1.0", recent or "Nothing yet.")
            self.log.config(state="disabled")

        if core.pad:
            self.ctl_lbl.config(text="Virtual Xbox controller ready for BeamNG.  Server on port 8443.", fg=DIM)
        else:
            self.ctl_lbl.config(text=f"Virtual Xbox controller unavailable ({core.PAD_ERR}). Install the ViGEmBus driver and restart. Touchpad, screen and keyboard still work.", fg=AMBER)
        self.ai_lbl.config(text="AI: checking..." if self._ai_name is None else f"AI: {self._ai_name}." if self._ai_name
                           else "AI: none set up. Only basic commands work.", fg=DIM)
        self.setup_lbl.config(text=self._setup_note)
        self.after(500, self._poll)


if __name__ == "__main__":
    if not startup.already_running():
        App().mainloop()
