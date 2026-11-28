"""Why a winget install or update failed, in plain words (Program Updater and App Hangar).

- winget's own return codes (the official table, doc/windows/package-manager/winget/returnCodes.md in
  microsoft/winget-cli) and the installer's exit code that winget passes through ("Installer failed with exit
  code: 1603", in the Windows display language) become one translated sentence, never a bare hex number.
- When winget names the installer's log ("Installer log is available at: <path>"), the log is read once, cheaply
  (a few MB at most, any encoding MSI writes): the custom action that failed, the processes that held files in use
  and MSI's "Error NNNN" numbers add a hint ("close X and try again") and a "Close X and retry" button.
- The technical part (codes, the failed step, the log path) travels in `info` for the row's Details; the sentence
  shown in the row never holds a path.
Read-only, except close_held() (closes only processes the log named, after the user confirmed in the UI) and
open_log() (Notepad on a winget log)."""
import os
import re
import subprocess
import time

from ..i18n import tr

# ---------------------------------------------------------------- winget return codes
# installed: a restart finishes it / Windows will restart by itself
WINGET_REBOOT_OK = {"0x8A150109", "0x8A15010B"}
# the installer itself failed: its exit code and its log say more than winget does
INSTALLER_FAILED = {"0x8A150006", "0x8A150049", "0x8A150052", "0x8A150108", "0x8A150115"}

_DOWNLOAD = "The download failed. Check the internet connection and try again."
_DAMAGED = "The downloaded installer is damaged or incomplete. Try again so it downloads again."
_POLICY = "Your organization's policies block this installation."
_CANCELLED = "The installation was cancelled."
_UNSUPPORTED = "This app doesn't support this version of Windows or this processor."
_REINSTALL = "This installer can't update the version you have. Uninstall it first, then install it again."
_COMPONENT = "A component it needs couldn't be installed."
_SECURITY = "Windows' security check blocked the installer."
_CATALOG = "winget couldn't open its catalog. Check the internet connection and try again."
_ADMIN = "This needs administrator rights. Open StellarHub as administrator and try again."
_BUSY = "Another installation is running. Try again when it finishes."

# English keys, translated with tr() where they are shown (tests check every language has them)
WINGET_CODES = {
    "0x8A150005": _CANCELLED,
    "0x8A150008": _DOWNLOAD,
    "0x8A150010": "No installer fits this PC (architecture or Windows version).",
    "0x8A150011": "The downloaded installer didn't match its expected hash, so it wasn't run.",
    "0x8A150014": "winget can't find this package anymore.",
    "0x8A150017": "winget can't find this package anymore.",
    "0x8A150019": _ADMIN,
    "0x8A15001B": _POLICY,
    "0x8A15001C": _POLICY,
    "0x8A15002B": "There's no newer version to install anymore.",
    "0x8A15002D": _SECURITY,
    "0x8A15002E": _DOWNLOAD,
    "0x8A15003A": _POLICY,
    "0x8A150045": _CATALOG,
    "0x8A15004B": _CATALOG,
    "0x8A15004F": "The available version isn't newer than the installed one.",
    "0x8A150056": "This installer refuses to run as administrator. Open StellarHub in normal mode to update it.",
    "0x8A15005B": _DAMAGED,
    "0x8A15005C": _DAMAGED,
    "0x8A150060": _SECURITY,
    "0x8A150061": "This version is already installed.",
    "0x8A150068": "This app is pinned to its current version in winget.",
    "0x8A15006A": _CANCELLED,
    "0x8A15006B": _COMPONENT,
    "0x8A15006D": "A service it needs is busy. Try again in a few minutes.",
    "0x8A150077": "The sign-in was cancelled.",
    "0x8A150086": _DOWNLOAD,
    "0x8A15008E": _REINSTALL,
    "0x8A150101": "The program is open: close it and try again.",
    "0x8A150102": _BUSY,
    "0x8A150103": "Some of its files are in use: close the program and try again.",
    "0x8A150104": "It needs a component that's missing on this PC.",
    "0x8A150105": "There isn't enough free disk space.",
    "0x8A150106": "There isn't enough free memory: close some apps and try again.",
    "0x8A150107": "It needs an internet connection.",
    "0x8A150108": "The installer failed. The publisher's support may help.",
    "0x8A15010A": "Restart the PC, then try again.",
    "0x8A15010C": _CANCELLED,
    "0x8A15010D": "Another version of this app is already installed.",
    "0x8A15010E": "A newer version is already installed.",
    "0x8A15010F": _POLICY,
    "0x8A150110": _COMPONENT,
    "0x8A150111": "Another app is using it: close that app and try again.",
    "0x8A150113": _UNSUPPORTED,
    "0x8A150114": _REINSTALL,
    "0x80073D02": "The app is open: close it and try again.",
}
# codes where opening the installer itself (winget --interactive) is worth a try
_INTERACTIVE_OK = INSTALLER_FAILED | {"0x8A150101", "0x8A150103"}

# ---------------------------------------------------------------- the installer's own exit codes (MSI)
INSTALLER_REBOOT_OK = {3010, 1641}   # ERROR_SUCCESS_REBOOT_REQUIRED, ERROR_SUCCESS_REBOOT_INITIATED
INSTALLER_CODES = {
    1601: "Windows Installer isn't responding. Restart the PC and try again.",
    1602: _CANCELLED,
    1612: "Windows couldn't remove the version that's installed now: its original installer is missing.",
    1618: _BUSY,
    1619: _DAMAGED,
    1620: _DAMAGED,
    1625: _POLICY,
    1633: _UNSUPPORTED,
    1638: "Another version of this app is already installed.",
}
# MSI "Error NNNN" numbers in the log (the first one that is here wins)
_LOG_ERRORS = {
    1925: "admin", 2503: "admin", 2502: "admin",
    1612: "oldversion", 1714: "oldversion", 1706: "oldversion",
    1305: "damaged", 1311: "damaged", 1335: "damaged", 1334: "damaged",
    1500: "busy", 1618: "busy",
    1920: "service", 1921: "service", 1923: "service",
    1935: "component",
}

# ---------------------------------------------------------------- sentences
STEP_TEXT = {
    "pdfprinter": "{name}'s own installer failed while setting up its PDF printer and undid the changes.",
    "printer": "{name}'s own installer failed while setting up its printer and undid the changes.",
    "driver": "{name}'s own installer failed while installing a driver and undid the changes.",
    "service": "{name}'s own installer failed while setting up one of its services and undid the changes.",
    "component": "{name}'s own installer failed while installing a component it needs and undid the changes.",
    "other": "{name}'s own installer failed during one of its setup steps and undid the changes.",
}
MSI_FAILED = "{name}'s own installer failed and undid the changes."
EXE_FAILED = "{name}'s own installer stopped with an error."
HINT_HELD = "Close {name} and {procs}, then try again. Restarting the PC can also help."
HINT_HELD_SAME = "Close {procs}, then try again. Restarting the PC can also help."
HINT_CLOSE = "Close {name} if it's open and try again. Restarting the PC can also help."
HINT_OPEN = "Try again, or open the installer to see what it says."
HINT_ADMIN = "Open StellarHub as administrator and try again."
HINT_UNINSTALL = "Uninstall it with Program Remover, then install it again."
ADMIN_TEXT = "{name}'s installer needs administrator rights."
APP = "the app"   # when neither the queue nor the log names it (a sentence that starts with it gets a capital)

# every English key above, for the translation test
ALL_TEXT = sorted({*WINGET_CODES.values(), *INSTALLER_CODES.values(), *STEP_TEXT.values(), MSI_FAILED, EXE_FAILED,
                   HINT_HELD, HINT_HELD_SAME, HINT_CLOSE, HINT_OPEN, HINT_ADMIN, HINT_UNINSTALL, ADMIN_TEXT, APP})


def hexcode(code):
    """winget's exit code as 0x8A15XXXX (it is negative as a signed int), "?" when there is none."""
    return f"0x{code & 0xFFFFFFFF:08X}" if isinstance(code, int) else "?"


# ---------------------------------------------------------------- winget's output
# "Installer failed with exit code: 1603" in the languages winget prints (it follows the Windows display language)
_EXIT_WORDS = re.compile(r"exit code|c[oó]digo|code de sortie|codice|exit-code|exitcode|退出代码|終了コード|代码|コード|код", re.I)
_EXIT_NUM = re.compile(r"[:：]\s*(-?\d{1,10}|0x[0-9A-Fa-f]{1,8})\s*\.?\s*$")
_LOG_PATH = re.compile(r"([A-Za-z]:\\[^\r\n<>\"|?*]*?\.(?:log|txt))\s*\.?\s*$", re.I)


def parse_output(text):
    """{log, icode}: the installer's log path and the exit code winget saw the installer return (or None)."""
    log, icode = None, None
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        m = _LOG_PATH.search(s)
        if m:
            log = m.group(1)
            continue
        if _EXIT_WORDS.search(s):
            m = _EXIT_NUM.search(s)
            if m:
                v = m.group(1)
                try:
                    n = int(v, 16) if v.lower().startswith("0x") else int(v)
                except ValueError:
                    continue
                icode = n - (1 << 32) if n >= 1 << 31 else n
    return {"log": log, "icode": icode}


# ---------------------------------------------------------------- the installer's log
MAX_LOG = 8 * 1024 * 1024


def read_log(path, limit=MAX_LOG):
    """The log's text (UTF-16 as MSI writes it, UTF-8 or the ANSI code page), '' when it can't be read. A huge
    verbose log is read only at its start and its end, where the failure and the summary are."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(min(size, limit))
            if size <= limit:
                return decode(head)
            head = head[:min(512 * 1024, limit // 4)]
            enc = _encoding(head)
            fh.seek((size - (limit - len(head))) & ~1)   # an even offset: UTF-16 stays aligned
            tail = fh.read()
    except (OSError, TypeError, ValueError):
        return ""
    return decode(head, enc, cut=True) + "\n" + decode(tail, enc, cut=True)


def _encoding(raw):
    if raw[:2] == b"\xff\xfe" or (len(raw) > 64 and raw[1:64:2].count(0) > 24):
        return "utf-16-le"
    if raw[:2] == b"\xfe\xff":
        return "utf-16-be"
    return "utf-8"


def decode(raw, enc=None, cut=False):
    """Text of a log's bytes. cut=True for a piece of a bigger log (its start and end may fall inside a character)."""
    enc = enc or _encoding(raw)
    if enc.startswith("utf-16"):
        if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            raw = raw[2:]
        return raw[: len(raw) // 2 * 2].decode(enc, "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        raw = raw[3:]
    # the tail of a huge log starts (and its head ends) in the middle of a character: those few bytes are skipped
    import codecs
    start = 0
    while cut and start < 3 and start < len(raw) and 0x80 <= raw[start] <= 0xBF:
        start += 1
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(raw[start:], final=not cut)
    except UnicodeDecodeError:
        pass
    # not UTF-8: Windows' ANSI code page (cp1251 on a Russian Windows, cp1252 on a Western one, ...), not always cp1252
    try:
        return raw.decode(_ansi(), "replace")
    except LookupError:  # not Windows
        return raw.decode("cp1252", "replace")


def _ansi():
    return "mbcs"


# "Info 1603. The file C:\...\X.exe is being held in use by the following process: Name: X, Id: 5400, Window Title:
# '...'. Close that application and retry." Windows writes it in its own language ("Información 1603. ... nombre: X,
# id.: 5400"): the shape is the same, a name and a number after two colons, so the words are not needed.
_HELD = re.compile(r"[:：]\s*([^\s,，:：\\][^,，:：\\]{0,80}?)\s*[,，]\s*[^,，:：\d\\]{1,16}[:：]\s*(\d{1,7})\b")
_RM_HELD = re.compile(r"RESTART MANAGER: Detected that application with id (\d+), friendly name '([^']+)'", re.I)
_CA_FAIL = re.compile(r"CustomAction (\S+) returned actual error code (-?\d+)", re.I)
_RET3 = re.compile(r"\d{1,2}:\d{2}:\d{2}\s*[:：]\s*([A-Za-z_][\w.\-]*?)\.\s+\S[^\r\n]*?\b3\s*\.?\s*$")
_RET_WORDS = re.compile(r"return value|valor devuelto|valeur de retour|valore restituito|valor de retorno|valor retornado|"
                        r"返回值|戻り値|возвращ\w* значени|rückgabewert", re.I)
_ERRNUM = re.compile(r"(?:^|[\s:\]])(?:Error|Erreur|Errore|Erro|Fehler|Ошибка|错误|エラー)\s+(\d{4})\b")
# "Product: X -- Installation failed." in the Windows language (MSI writes this summary line localized)
_PRODUCT = re.compile(r"(?:Product|Producto|Produit|Prodotto|Produto|Produkt|Продукт|产品|製品)\s*[:：]\s*(.+?)\s+--\s", re.I)
_GUID_TAIL = re.compile(r"\.[0-9A-F]{8}(?:_[0-9A-F]{4}){3}_[0-9A-F]{12}$", re.I)
# the top of the sequence: they end with 3 because a step inside them did
_SEQUENCE = {"install", "installfinalize", "installexecute", "installexecuteagain", "executeaction", "admin",
             "advertise", "installuisequence", "installexecutesequence"}
_NOT_HOLDERS = {"msiexec", "msiexec.exe", "system", "explorer", "explorer.exe"}


def clean_action(name):
    """"InstallPDFPrinterWin8.0D75A8F9_7D69_45B2_8FCA_D8FCA48808A3" -> "InstallPDFPrinterWin8" (InstallShield
    appends the feature's GUID)."""
    return _GUID_TAIL.sub("", name or "")


def step_kind(action):
    """What a custom action was doing, from its name: pdfprinter, printer, driver, service, component or other."""
    a = (action or "").lower()
    if not a:
        return None
    if re.search(r"pdf_?printer|printer.*pdf|pdfprint", a):
        return "pdfprinter"
    if re.search(r"print|spool", a):
        return "printer"
    if re.search(r"driver|\binf\b|pnp|drvinst", a):
        return "driver"
    if re.search(r"service|svc", a):
        return "service"
    if re.search(r"vc_?redist|vcruntime|dotnet|netfx|\.net|directx|webview|runtime|prereq", a):
        return "component"
    return "other"


def parse_msi_log(text):
    """{product, action, held: [{name, pid}], errors: [n], failed}. Works on the short log winget asks MSI for and on
    a verbose one (/l*v)."""
    out = {"product": None, "action": None, "held": [], "errors": [], "failed": False}
    seen = set()
    ret3 = None
    for ln in (text or "").splitlines():
        if "1603" in ln and ("held" in ln or ":" in ln) and re.search(r"(?:^|\s)\S+\s+1603[.。]", ln):
            m = _HELD.search(ln.split("1603", 1)[1]) if not re.search(r"Return value|returned", ln) else None
            if m:
                name = m.group(1).strip().strip("'\"")
                if name and name.lower() not in _NOT_HOLDERS and name.lower() not in seen:
                    seen.add(name.lower())
                    out["held"].append({"name": name, "pid": int(m.group(2))})
                continue
        m = _RM_HELD.search(ln)
        if m:
            name = m.group(2).strip()
            if name.lower() not in _NOT_HOLDERS and name.lower() not in seen:
                seen.add(name.lower())
                out["held"].append({"name": name, "pid": int(m.group(1))})
            continue
        m = _CA_FAIL.search(ln)
        if m:
            if "translated to success" not in ln and m.group(2) != "0" and not out["action"]:
                out["action"] = clean_action(m.group(1))
                out["failed"] = True
            continue
        if _RET_WORDS.search(ln):
            m = _RET3.search(ln)
            if m:
                out["failed"] = True
                a = clean_action(m.group(1))
                if ret3 is None and a.lower() not in _SEQUENCE:
                    ret3 = a
            continue
        m = _ERRNUM.search(ln)
        if m:
            n = int(m.group(1))
            if 1300 <= n <= 2999 and n not in out["errors"]:
                out["errors"].append(n)
        if out["product"] is None:
            m = _PRODUCT.search(ln)
            if m:
                out["product"] = m.group(1).strip()
                if re.search(r"fail|error|fall[oó]|échou|non riusc|falhou|fehler|ошибк|сбой|не удал|失败|失敗", ln, re.I):
                    out["failed"] = True
    if not out["action"] and ret3:
        out["action"] = ret3
    return out


# ---------------------------------------------------------------- the sentence
def _cap(s):
    return s[:1].upper() + s[1:] if s and not s.startswith("winget") else s


def describe(code, out, name="", interactive_ok=True, log_ok=None):
    """What to show for a failed winget install: {msg, hint, text, code, icode, log, step, held, errors,
    interactive, reboot}. `text` is the row's 1-2 sentences (msg + hint, no path); the rest is for Details.
    reboot=True means it really is installed and a restart finishes it (an MSI 3010 that winget did not map)."""
    hexc = hexcode(code)
    o = parse_output(out)
    icode = o["icode"]
    log = o["log"] if o["log"] and (log_ok or allowed_log)(o["log"]) else None
    info = {"code": hexc, "icode": icode, "log": log, "step": None, "held": [], "errors": [], "interactive": False,
            "reboot": False}
    if icode in INSTALLER_REBOOT_OK and hexc not in WINGET_CODES:
        info.update(reboot=True, msg=tr("Installed. Restart the PC to finish."), hint="")
        info["text"] = info["msg"]
        return info
    parsed = parse_msi_log(read_log(log)) if log else {}
    held = [h["name"] for h in parsed.get("held") or []]
    step = parsed.get("action")
    errors = parsed.get("errors") or []
    info.update(step=step, held=held[:4], errors=errors[:6])
    app = (name or parsed.get("product") or "").strip() or tr(APP)
    procs = ", ".join(held[:4])
    is_msi = hexc == "0x8A150049" or (isinstance(icode, int) and 1600 <= icode <= 1699) or bool(parsed.get("failed"))
    kind = next((_LOG_ERRORS[e] for e in errors if e in _LOG_ERRORS), None)
    msg = hint = None
    if hexc in WINGET_CODES and hexc not in INSTALLER_FAILED:
        msg = tr(WINGET_CODES[hexc])          # winget knew exactly what happened
    elif kind == "admin":
        msg, hint = tr(ADMIN_TEXT, name=app), tr(HINT_ADMIN)
    elif kind == "oldversion" or icode == 1612:
        msg, hint = tr(INSTALLER_CODES[1612]), tr(HINT_UNINSTALL)
    elif kind == "damaged":
        msg = tr(_DAMAGED)
    elif kind == "busy":
        msg = tr(_BUSY)
    elif icode in INSTALLER_CODES:
        msg = tr(INSTALLER_CODES[icode])
    elif step or kind in ("service", "component"):
        msg = tr(STEP_TEXT[step_kind(step) or kind or "other"], name=app)
    elif is_msi:
        msg = tr(MSI_FAILED, name=app)
    elif hexc == "0x8A150108":
        msg = tr(WINGET_CODES[hexc])
    else:
        msg = tr(EXE_FAILED, name=app)
    retry_kind = hexc in _INTERACTIVE_OK or hexc not in WINGET_CODES
    # the installer's own failure (not one winget or MSI named): the generic hints apply
    own_fault = ((hexc in INSTALLER_FAILED or hexc not in WINGET_CODES) and icode not in INSTALLER_CODES
                 and kind not in ("admin", "oldversion", "damaged", "busy"))
    if hint is None:
        if held:
            same = any(re.sub(r"[^a-z0-9]", "", h.lower()) == re.sub(r"[^a-z0-9]", "", app.lower()) for h in held)
            hint = tr(HINT_HELD_SAME, procs=procs) if same else tr(HINT_HELD, name=app, procs=procs)
        elif own_fault and (is_msi or step):
            hint = tr(HINT_CLOSE, name=app)
        elif own_fault and interactive_ok:
            hint = tr(HINT_OPEN)
        else:
            hint = ""
    info["interactive"] = bool(interactive_ok and retry_kind and icode not in (1602, 1618, 1625, 1633)
                               and kind not in ("busy", "admin"))
    msg, hint = _cap(msg), _cap(hint)
    info.update(msg=msg, hint=hint, text=(msg + (" " + hint if hint else "")).strip())
    return info


# ---------------------------------------------------------------- what the user can do about it
def _roots():
    """Folders winget writes installer logs to: its own diagnostics folder (the Store's App Installer, or an
    unpackaged winget) and the temp folder."""
    local = os.environ.get("LOCALAPPDATA") or ""
    out = [os.path.join(local, "Microsoft", "WinGet")] if local else []
    try:
        pk = os.path.join(local, "Packages")
        out += [os.path.join(pk, d) for d in os.listdir(pk) if d.lower().startswith("microsoft.desktopappinstaller_")]
    except OSError:
        pass
    import tempfile
    for t in {os.environ.get("TEMP"), os.environ.get("TMP"), tempfile.gettempdir()}:
        if t:
            out.append(t)
    return out


def _real(p):
    try:
        return os.path.normcase(os.path.realpath(p))
    except (OSError, ValueError):
        return ""


def allowed_log(path):
    """True for a .log/.txt file inside a folder winget writes its logs to (the path comes from the page)."""
    if not isinstance(path, str) or not path or len(path) > 1024 or not re.search(r"\.(log|txt)$", path, re.I):
        return False
    rp = _real(path)
    if not rp or not os.path.isfile(rp):
        return False
    for r in _roots():
        rr = _real(r)
        if rr and (rp.startswith(rr.rstrip("\\") + "\\")):
            return True
    return False


def open_log(path, folder=False):
    """Opens a winget installer log in Notepad (or shows it in its folder). False when it isn't one."""
    if not allowed_log(path):
        return False
    p = os.path.realpath(path)
    try:
        if folder:
            subprocess.Popen(["explorer.exe", "/select,", p])
        else:
            subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "notepad.exe"), p])
        return True
    except OSError:
        return False


# Never closed, whatever a log says: Windows' own processes (anything under the Windows folder is refused too) and
# security software (the cleaner's list of processes it never inspects).
_NEVER = {"system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "lsaiso", "svchost",
          "dwm", "explorer", "msiexec", "taskmgr", "sihost", "fontdrvhost", "conhost", "ctfmon", "spoolsv",
          "audiodg", "searchhost", "startmenuexperiencehost", "runtimebroker", "winget", "appinstallercli",
          "windowspackagemanagerserver", "consent", "trustedinstaller", "tiworker", "stellarhub", "python", "pythonw"}


def _stem(name):
    n = (name or "").strip().lower()
    return n[:-4] if n.endswith(".exe") else n


def closable(proc, held, own_pids=(), sys_root=None, self_dirs=(), log_time=None):
    """Whether a process may be closed because the log said it held the installer's files. proc: {pid, name, exe,
    created}; held: [{name, pid}] from the log. Matched by name, or by the pid the log gave if that same process
    was already running when the log was written. Refused: no path (Windows hides it: protected or not ours),
    under the Windows folder, Windows' or security processes, StellarHub itself and its own folders."""
    from .removal.cleaner import NOT_INSPECTED
    pid, stem = proc.get("pid"), _stem(proc.get("name"))
    if not pid or pid in (0, 4) or pid in own_pids or not stem:
        return False
    by_name = any(_stem(h.get("name")) == stem for h in held)
    by_pid = any(h.get("pid") == pid for h in held) and log_time is not None and (proc.get("created") or 9e18) <= log_time
    if not (by_name or by_pid):
        return False
    if stem in _NEVER or (stem + ".exe") in NOT_INSPECTED or stem in NOT_INSPECTED:
        return False
    exe = os.path.normcase(proc.get("exe") or "")
    if not exe:
        return False
    root = os.path.normcase(sys_root or os.environ.get("SystemRoot", r"C:\Windows")).rstrip("\\") + "\\"
    if exe.startswith(root):
        return False
    if any(d and exe.startswith(os.path.normcase(d).rstrip("\\") + "\\") for d in self_dirs):
        return False
    return True


def _own_pids():
    out = {os.getpid()}
    try:
        import psutil
        me = psutil.Process()
        out |= {p.pid for p in me.parents()}
    except Exception:
        pass
    return out


def _self_dirs():
    try:
        from .removal import paths
        return [d for d in paths.self_paths() if d]
    except Exception:
        return []


def _admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def close_held(log, names=None):
    """Closes the processes the installer's log says held its files (only those; `names`, from the page, can only
    narrow the list). A service is stopped the way Windows stops it, a program is asked to end (then ended).
    {closed: [names], denied: [names], gone: [names], admin}."""
    res = {"closed": [], "denied": [], "gone": [], "admin": _admin()}
    if not allowed_log(log):
        return res
    held = parse_msi_log(read_log(log)).get("held") or []
    if names:
        want = {_stem(n) for n in names if isinstance(n, str)}
        held = [h for h in held if _stem(h["name"]) in want]
    if not held:
        return res
    import psutil
    try:
        log_time = os.path.getmtime(log)
    except OSError:
        log_time = None
    own, root, mine = _own_pids(), os.environ.get("SystemRoot", r"C:\Windows"), _self_dirs()
    found = set()
    targets = []
    for p in psutil.process_iter(["pid", "name", "exe", "create_time"]):
        info = {"pid": p.info["pid"], "name": p.info.get("name") or "", "exe": p.info.get("exe") or "",
                "created": p.info.get("create_time")}
        stem = _stem(info["name"])
        hit = next((h for h in held if _stem(h["name"]) == stem or h.get("pid") == info["pid"]), None)
        if not hit:
            continue
        if closable(info, held, own, root, mine, log_time):
            targets.append((p, info, hit))
            found.add(_stem(hit["name"]))
        elif _stem(hit["name"]) == stem:
            found.add(stem)
            res["denied"].append(hit["name"])
    services = {}   # pid -> service name, for the processes about to be closed (only asked when there are some)
    if targets and res["admin"]:
        pids = {info["pid"] for _, info, _ in targets}
        try:
            for s in psutil.win_service_iter():
                try:
                    sp = s.pid()
                    if sp in pids:
                        services[sp] = s.name()
                except Exception:
                    pass
        except Exception:
            pass
    for p, info, hit in targets:
        ok = False
        svc = services.get(info["pid"])
        if svc and res["admin"]:
            try:
                subprocess.run([os.path.join(root, "System32", "sc.exe"), "stop", svc], capture_output=True, timeout=20,
                               creationflags=0x08000000)   # CREATE_NO_WINDOW
                p.wait(timeout=15)
                ok = True
            except Exception:
                ok = not p.is_running()
        if not ok:
            try:
                p.terminate()
                try:
                    p.wait(timeout=6)
                except psutil.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=4)
                ok = True
            except psutil.NoSuchProcess:
                ok = True
            except (psutil.Error, OSError):
                ok = False
        (res["closed"] if ok else res["denied"]).append(hit["name"])
    res["gone"] = [h["name"] for h in held if _stem(h["name"]) not in found]
    for k in ("closed", "denied", "gone"):
        res[k] = sorted(set(res[k]), key=str.lower)
    res["denied"] = [n for n in res["denied"] if n not in res["closed"]]
    if res["closed"]:
        time.sleep(.5)
    return res
