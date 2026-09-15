# Structured playtesting with screen-reader users (Phase 8 exit)

Code polish can be merged from a chair; this checklist cannot. Before a
wider release, run every item below with at least three blind or
low-vision playtesters who have **not** played the build before, on
their own machines, with their own screen reader / SAPI setup. Capture
notes per tester; file anything spoken as a bug if a real player would
call it one.

## Setup

- Tester installs from the NSIS installer **or** the portable folder,
  unassisted. Note every point where they had to ask for help — that is
  a release blocker, not a tester failure.
- Record which speech stack they run (NVDA + SRAL, SAPI, JAWS) and the
  audio hardware (stereo speakers vs. headphones — positional audio
  must be tested on both).

## Session 1 — first contact (~30 min, no observer hints)

1. Unassisted install, first launch, FMOD splash heard, menu reachable.
2. Register a fresh account; confirm every prompt is spoken and no
   field swallows keys.
3. Run the F10 tutorial start to finish **without** the observer
   explaining any step. Success = all six steps completed unaided.
   Note any step where the instruction was unclear or the completion
   didn't register.
4. Free play 10 minutes; note anything silent that should speak.

## Session 2 — the combat loop

- Weapon select (V), fire (hold Ctrl), reload (R), throw (G): every
  state change named, hit/damage/kill confirmations audible, footsteps
  of a moving second player trackable by ear alone (stereo and
  headphones).
- Boundary crossing while a partner chats globally: no audible gap, no
  dropped lines (this is also the Phase 3 exit criterion, checked by a
  human this time).
- Vehicles: board (B), drive with a passenger, seat switch, ejection —
  all narrated.

## Session 3 — menus under fire

- Every F-key readout (F1/F2/F4/F6/F7/F8), the F9 chat settings and F12
  audio settings menus, F11 remap (rebind two keys, restart, confirm
  they survived), squad flows (invite/accept/decline/J/K).
- Deliberately break things: pull the network cable mid-match, kill the
  DB, feed a malformed language file. The client must speak a
  degradation ("unavailable"), never go quiet.

## Pass criteria

- Tutorial completed unaided by every tester.
- No tester needs the observer to recover from any modal or menu.
- Every reported "it went silent" repro'd and fixed or ticketed.
- Remaps and volume/mute settings persist across relaunch on the
  tester's machine.
