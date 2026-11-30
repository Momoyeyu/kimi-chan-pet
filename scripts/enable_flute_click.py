#!/usr/bin/env python3
"""Enable the optional click-triggered flute mini-concert for an installed Kimi Pet."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys

PET_ID = "kimi-chan"
PATCH_MARKER = "/* KIMI_FLUTE_CLICK_V2 */"
LEGACY_MARKER = "playFluteOnClick"
DEFAULT_WIDGETS_ROOT = Path.home() / (
    "Library/Application Support/kimi-desktop/daimon-share/daimon/"
    "agents/main/blueprint/widgets"
)

OLD_INTERVAL = """        idleFrameRate &&
        stateName !== 'idle_random_1' &&
        stateName !== 'idle_random_2'"""

NEW_INTERVAL = """        idleFrameRate &&
        stateName !== 'idle_random_1' &&
        stateName !== 'idle_random_2' &&
        stateName !== 'flute_playing' &&
        stateName !== 'failed'"""

NEEDLE = "    function tick(now) {\n      animationFrameRequest = 0;"

OLD_TICK_STEP = """        if (!reducedMotion.matches && now - lastFrameAt >= interval) {
          if (!state.loop && frame >= state.frames - 1) {"""

NEW_TICK_STEP = """        if (!reducedMotion.matches && now - lastFrameAt >= (stateName === 'flute_playing' ? FLUTE_BEAT_MS : interval)) {
          if (stateName === 'flute_playing' && fluteSequence.length > 0) {
            if (fluteSeqIndex >= fluteSequence.length - 1) {
              fluteSequence = [];
              fluteSeqIndex = 0;
              interactionStateActive = false;
              setState(preferredStateName);
              scheduleIdleVariant();
              scheduleAnimationTick();
              return;
            }
            const beatSteps = Math.max(1, Math.floor((now - lastFrameAt) / FLUTE_BEAT_MS));
            fluteSeqIndex = Math.min(fluteSequence.length - 1, fluteSeqIndex + beatSteps);
            frame = fluteSequence[fluteSeqIndex];
            lastFrameAt += beatSteps * FLUTE_BEAT_MS;
            render();
            scheduleAnimationTick();
            return;
          }
          if (!state.loop && frame >= state.frames - 1) {"""

SNIPPET = """    /* KIMI_FLUTE_CLICK_V2 */
    const FLUTE_BEAT_MS = 240;
    let fluteSequence = [];
    let fluteSeqIndex = 0;

    function buildFluteSequence(frameCount) {
      if (frameCount >= 5) {
        // Lift -> 3 alternating sway-left/sway-right playing phrases (~2.2s) -> lower cleanly
        return [0, 1, 2, 3, 2, 3, 2, 3, 4];
      }
      return Array.from({ length: Math.max(1, frameCount) }, (_, idx) => idx);
    }

    function startFluteConcert() {
      const fluteState = manifest?.states?.flute_playing;
      if (!fluteState || reducedMotion.matches || stateName === 'flute_playing') return;
      clearIdleVariantTimer();
      interactionStateActive = true;
      fluteSequence = buildFluteSequence(fluteState.frames);
      fluteSeqIndex = 0;
      setState('flute_playing');
      frame = fluteSequence[0];
      render();
      restartAnimationSchedule();
    }

    function playFluteOnClick(event) {
      if (!manifest || isThreeManifest(manifest) || !manifest.states.flute_playing) return;
      if (reducedMotion.matches || event.detail.button !== 0 || stateName === 'flute_playing') return;
      const stageBounds = stage.getBoundingClientRect();
      const petBounds = pet.getBoundingClientRect();
      const clientX = stageBounds.left + event.detail.normalizedX * stageBounds.width;
      const clientY = stageBounds.top + event.detail.normalizedY * stageBounds.height;
      const insidePet =
        clientX >= petBounds.left &&
        clientX <= petBounds.right &&
        clientY >= petBounds.top &&
        clientY <= petBounds.bottom;
      if (!insidePet) return;
      startFluteConcert();
    }

    stage.addEventListener(CLICK_MESSAGE_TYPE, playFluteOnClick);
    // Fallback for Kimi Work hosts that forward real DOM pointer events into
    // the pet iframe instead of posting daimon-pet:click messages: drive the
    // same action from DOM clicks. Once the pointer travels 6px, it is a drag
    // even if it returns to the starting point before release.
    let fluteDomDownPos = null;
    function movedFlutePointer(event, start) {
      return Math.hypot(event.screenX - start.x, event.screenY - start.y) >= 6;
    }
    document.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 || !event.isPrimary) return;
      fluteDomDownPos = {
        id: event.pointerId, x: event.screenX, y: event.screenY, dragged: false
      };
    }, true);
    document.addEventListener('pointermove', (event) => {
      if (fluteDomDownPos?.id === event.pointerId && movedFlutePointer(event, fluteDomDownPos)) {
        fluteDomDownPos.dragged = true;
      }
    }, true);
    document.addEventListener('pointercancel', (event) => {
      if (fluteDomDownPos?.id === event.pointerId) fluteDomDownPos = null;
    }, true);
    document.addEventListener('click', (event) => {
      if (event.button !== 0) return;
      const downPos = fluteDomDownPos;
      fluteDomDownPos = null;
      if (!manifest || isThreeManifest(manifest) || !manifest.states.flute_playing) return;
      if (reducedMotion.matches || stateName === 'flute_playing') return;
      if (downPos && (downPos.dragged || movedFlutePointer(event, downPos))) return;
      if (event.target !== stage && event.target !== pet && event.target !== document.body) return;
      const petBounds = pet.getBoundingClientRect();
      if (
        event.clientX < petBounds.left ||
        event.clientX > petBounds.right ||
        event.clientY < petBounds.top ||
        event.clientY > petBounds.bottom
      ) return;
      startFluteConcert();
    }, true);"""


def find_installed_runtime(widgets_root: Path) -> tuple[Path, dict]:
    """Find the installed pet by id without guessing a widget id."""
    if not widgets_root.is_dir():
        raise RuntimeError(f"Widget directory does not exist: {widgets_root}")
    for manifest_path in sorted(widgets_root.glob("*/workspace/pet.json")):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if manifest.get("id") != PET_ID:
            continue
        if "flute_playing" not in manifest.get("states", {}):
            raise RuntimeError(
                "The installed pet is kimi-chan, but its flute_playing state is missing. "
                "Install the complete package from this repository first."
            )
        runtime = manifest_path.with_name("index.html")
        if not runtime.is_file():
            raise RuntimeError(f"Installed runtime is missing: {runtime}")
        return runtime, manifest
    raise RuntimeError(
        "No installed kimi-chan pet was found. Install the package in Kimi Work first, "
        "or pass the correct --widgets-root directory."
    )


def patch_source(source: str) -> str:
    if PATCH_MARKER in source:
        return source
    updated = source

    # 1. Exclude flute_playing & failed from idle frame-rate throttling
    if "stateName !== 'flute_playing'" not in updated:
        if updated.count(OLD_INTERVAL) != 1:
            raise RuntimeError("Unsupported Pet runtime interval block. No changes were made.")
        updated = updated.replace(OLD_INTERVAL, NEW_INTERVAL, 1)

    # 2. Replace stock needle or prior playFluteOnClick snippet before tick(now)
    if LEGACY_MARKER in updated:
        prior_re = re.compile(
            r"    function playFluteOnClick\(event\) \{.*?\n\n    function tick\(now\) \{\n      animationFrameRequest = 0;",
            re.S,
        )
        matches = list(prior_re.finditer(updated))
        if len(matches) != 1:
            raise RuntimeError(f"Unsupported prior flute click block (matches={len(matches)}). No changes were made.")
        updated = updated[:matches[0].start()] + SNIPPET + "\n\n" + NEEDLE + updated[matches[0].end():]
    else:
        if updated.count(NEEDLE) != 1:
            raise RuntimeError("Unsupported Pet runtime layout. No changes were made.")
        updated = updated.replace(NEEDLE, SNIPPET + "\n\n" + NEEDLE, 1)

    # 3. Add multi-beat concert stepping in tick(now)
    if "fluteSequence.length > 0" not in updated:
        if updated.count(OLD_TICK_STEP) != 1:
            raise RuntimeError("Unsupported Pet runtime tick block. No changes were made.")
        updated = updated.replace(OLD_TICK_STEP, NEW_TICK_STEP, 1)

    return updated


def enable_click(widgets_root: Path) -> str:
    runtime, _manifest = find_installed_runtime(widgets_root)
    original = runtime.read_bytes()
    source = original.decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    source = source.replace(newline, "\n")
    if PATCH_MARKER in source:
        return f"Already enabled (v2); no changes made: {runtime}"
    updated = patch_source(source)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = runtime.with_name(f"index.html.backup-{timestamp}")
    with backup.open("xb") as file:
        file.write(original)
    runtime.write_bytes(updated.replace("\n", newline).encode("utf-8"))
    return (
        f"Enabled flute mini-concert click (v2): {runtime}\n"
        f"Backup saved: {backup}\n"
        "Hide and show the pet again, then left-click Kimi-chan for a ~2.2s flute performance."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--widgets-root",
        type=Path,
        default=DEFAULT_WIDGETS_ROOT,
        help="Blueprint widgets directory (defaults to the macOS Kimi Work location)",
    )
    args = parser.parse_args()
    try:
        print(enable_click(args.widgets_root.expanduser()))
        return 0
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
