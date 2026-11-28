"""Profiles (3.0.0, WP3): Normal, Gaming and Quiet. One click gets the PC ready for a game (best performance, the apps
the user chose closed, notifications quiet, StellarHub calm) or saves battery; going back to Normal puts each value back
only if it still is what the profile set (spec section 3).

The contract below is frozen by the scaffold (WP0); WP3 writes the bodies. Until then the profile is always Normal and
nothing is ever changed, so StellarHub behaves as in 2.x.

    state()        -> {active, since, calm, lite}   the engine is the truth (<data>/profiles/active.json)
    candidates()   -> [{exe, name, mem}]            running apps the user may add to a profile's list
    restore()      -> {ok, active, steps}           back to Normal (also the quit and session-end hook)
    apply(job, name) (a job)                        switch to 'gaming' | 'quiet' | 'normal'
Not exported: active() -> 'normal'|'gaming'|'quiet', calm() -> bool (Scheduled Tasks, self-update and the weekly report
wait while it is true), tick() every 10 s on the Scheduled Tasks loop, restore_left_over() at start (before the window
shows), attach(**hooks). On every change it tells every window SH.emit('profile', {active, calm, lite})."""
from .. import settings

EXPORTS = {"state", "candidates", "restore"}
JOBS = {"apply"}

NAMES = settings.PROFILE_NAMES
_hooks = {}


def attach(**hooks):
    """Called once by app.py: emit(event, data) to every window, notify(text, title, on_click), is_shown(),
    open_sheet(kind)."""
    _hooks.update(hooks)


def active():
    """'normal', 'gaming' or 'quiet'."""
    return "normal"


def calm():
    """True while a profile with "Calm StellarHub" is on: background work of StellarHub's own waits."""
    return False


def state():
    return {"active": active(), "since": None, "calm": calm(), "lite": False}


def candidates():
    return []


def restore():
    """Back to Normal. Safe to call at any time, from any thread, and more than once (quit, session end)."""
    return {"ok": True, "active": "normal", "steps": []}


def restore_left_over():
    """At start: a profile still marked active (a crash, or StellarHub quit while it was on) is undone first."""
    return None


def tick():
    """Every 10 s on the Scheduled Tasks thread (the power source changed while Gaming is on...)."""
    return None


def apply(job, name):
    """Switches to a profile (a job: graceful closes take a few seconds). Not available yet: nothing changes."""
    if name not in NAMES:
        raise ValueError(f"unknown profile: {name!r}")
    return {"ok": name == "normal", "active": "normal", "steps": []}
