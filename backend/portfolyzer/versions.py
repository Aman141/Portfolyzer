"""Snapshot versions (plan.md M14).

A snapshot is a new *major* version (1, 2, 3, ...) once every account in it has fresh
data since the last major version. A refresh where only some accounts are fresh (the
others carried forward, or the same Zerodha export used again) is a *minor* version
(1.1, 1.2, ...).

"Fresh" is decided by each account's data marker, not by the date of the refresh:
- Trading 212: the API fetch time (a carried-forward fetch keeps its original time);
- Zerodha: the Console statement date ("Equity Holdings Statement as on ...").

Versions are derived from the stored snapshots in date order, so a rebuild from the raw
archives reproduces them exactly; nothing is counted or stored outside the DB cache.
"""

from typing import Optional

from sqlmodel import Session, select

from portfolyzer.models import Snapshot

T212, ZERODHA = "Trading 212", "Zerodha"  # account names (same as store.T212_ACCOUNT / ZERODHA_ACCOUNT)


def markers(snap: Snapshot) -> dict[str, object]:
    """Data marker per account present in the snapshot."""
    found = {T212: snap.t212_fetched_at, ZERODHA: snap.zerodha_as_of}
    return {account: marker for account, marker in found.items() if marker is not None}


def assign(history: list[dict[str, object]]) -> list[tuple[int, int]]:
    """(major, minor) for each snapshot's markers, oldest first."""
    versions: list[tuple[int, int]] = []
    previous: Optional[dict[str, object]] = None
    pending: set[str] = set()  # accounts refreshed since the last major version
    major = minor = 0
    for current in history:
        if previous is None:
            major, minor = 1, 0
        else:
            pending |= {a for a, m in current.items() if a not in previous or m > previous[a]}
            if current and set(current) <= pending:
                major, minor, pending = major + 1, 0, set()
            else:
                minor += 1
        versions.append((major, minor))
        previous = current
    return versions


def renumber(session: Session) -> None:
    """Recompute every snapshot's version (cheap: a handful of snapshots per year). Caller commits."""
    snaps = list(session.exec(select(Snapshot).order_by(Snapshot.as_of)))
    for snap, (major, minor) in zip(snaps, assign([markers(s) for s in snaps])):
        snap.version_major, snap.version_minor = major, minor
    session.flush()


def label(snap: Snapshot) -> str:
    """"1" for a major version, "1.2" for a minor one."""
    return str(snap.version_major) if snap.version_minor == 0 else f"{snap.version_major}.{snap.version_minor}"


def baseline(session: Session, snap: Snapshot) -> Optional[Snapshot]:
    """What a snapshot is compared with: the previous major version for a major one,
    and the start of its own version (x for x.k) for a minor one."""
    if snap.version_minor == 0:
        query = select(Snapshot).where(Snapshot.as_of < snap.as_of, Snapshot.version_minor == 0)
    else:
        query = select(Snapshot).where(Snapshot.version_major == snap.version_major, Snapshot.version_minor == 0)
    return session.exec(query.order_by(Snapshot.as_of.desc())).first()


def since(session: Session, snap: Snapshot) -> dict[str, Snapshot]:
    """For each account, the earliest snapshot in the unbroken run (ending at `snap`) with the same data."""
    history = list(session.exec(select(Snapshot).where(Snapshot.as_of <= snap.as_of).order_by(Snapshot.as_of.desc())))
    result = {}
    for account, marker in markers(snap).items():
        first = snap
        for older in history[1:]:
            if markers(older).get(account) != marker:
                break
            first = older
        result[account] = first
    return result
