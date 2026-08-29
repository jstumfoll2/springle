# Springle Performance Plan

**Status: IMPLEMENTED.** Phases 1-4 are done in both the pygame and Kivy renderers.
See section 6 for measured before/after results.

Measurement harness: `test/bench_headless.py` (runs the real `SpringleCircle`
update+draw under `SDL_VIDEODRIVER=dummy`, no window needed).

---

## 1. Measured baseline

pygame-ce 2.5.6 / Python 3.13, 1080x1080, default settings (10 max groups, base_size 20,
trail_spacing 0.5, max_alpha 200). Simulation warmed to steady state, then 60 frames timed.

| fade_duration | trail points | `update()` | `draw()` | frame total | ceiling FPS |
|---|---|---|---|---|---|
|  5 s |  10,164 |  0.79 ms |  12.12 ms |  12.92 ms | 77 |
| 10 s |  21,423 |  2.45 ms |  24.05 ms |  26.50 ms | 38 |
| 20 s |  38,593 |  5.16 ms |  49.97 ms |  55.13 ms | 18 |
| 30 s |  76,015 | 16.25 ms | 109.52 ms | 125.76 ms |  8 |

"Ceiling FPS" excludes pygame_gui, event handling, text and `display.flip()`, so real
frame rates are worse than this.

The relationship is dead linear: **~1.4 us of CPU per live trail point per frame**.
Nothing degrades gracefully — the app slows in exact proportion to how good it looks.

Splitting `draw()` at the 76k-point case:

- **27.6 ms** building a `dict[creation_time] -> list[dict]` containing every trail point,
  then `sorted()` over the keys
- **81.9 ms** blitting 76,000 individual alpha sprites

`update()`'s 16 ms is `_update_group_trails` rebuilding every circle's trail list from
scratch each frame (unpack 6-tuple, repack 6-tuple, append) purely to age the points.

### The second problem: unbounded memory

`GradientCache` in `lib/SpringleCircle.py` has **no eviction at all**. Measured growth at
fade_duration=15 s:

| sim time | cache entries | surface bytes |
|---|---|---|
|  1 min |  1,739 |  17.3 MB |
|  2 min |  3,730 |  34.3 MB |
|  3 min |  5,477 |  52.2 MB |
|  5 min |  9,867 |  97.5 MB |
|  6 min | 12,307 | 123.4 MB |

Still climbing linearly at 6 minutes. Cause: the key is `(size/2, r, g, b, alpha/16)` and
`r,g,b` come from a continuous LAB interpolation, so the key space is effectively
unbounded. On desktop this is an annoyance. On Android, where per-app heap is typically
capped in the low hundreds of MB, **this alone will get the app killed within minutes**
regardless of frame rate. Treat it as a port blocker.

---

## 2. Root cause

Trail points are *immutable once created* — position, colour and size never change after
the point is laid down. Only alpha decays. But the current design re-derives and re-draws
all of them from scratch every frame.

That is O(live points) per frame for something that carries O(new points) per frame of new
information. At 60 fps roughly 50-80 points are created; the other 75,900 are redrawn
identically to last frame.

**The fix is architectural, not micro-optimisation.** No amount of tuning the blit loop
changes the fact that it is the wrong loop.

---

## 3. Plan

### Phase 1 — Accumulation buffer (the whole ballgame)

Replace per-point redraw with a persistent trail surface:

1. Keep one `pygame.Surface((W, H), pygame.SRCALPHA)` — the accumulation buffer.
2. Each frame, decay it in place:
   `trail_surf.fill((0, 0, 0, d), special_flags=pygame.BLEND_RGBA_SUB)`
   Subtracting only the alpha channel preserves hue and fades to transparent.
3. Blit **only the trail points created this frame** into it.
4. `screen.blit(trail_surf, (0, 0))`, then draw the ~50 live circles on top.
5. Trail points are no longer stored at all — no per-circle `trail` lists, no ageing loop,
   no `fading_trails`.

Measured cost of each piece at 1080x1080 (prototyped and timed on this machine):

| operation | cost |
|---|---|
| `BLEND_RGBA_SUB` fade of full surface | 0.05 ms |
| blit accumulation surface to screen | 0.17 ms |
| ~60 new trail sprites | 0.06 ms |
| **total per frame** | **~0.28 ms** |
| *(current approach, 76k sprites)* | *(88.95 ms)* |

Per-frame render cost becomes **constant** — independent of fade_duration, group count and
trail density. `update()` drops from 16 ms to well under 1 ms because the trail lists
disappear. This is the difference between 8 FPS and being vsync-bound.

**Fade rate.** Subtract `max_alpha * dt / fade_duration` per frame. That is fractional
(e.g. 200/(5*60) = 0.67), so carry a float debt accumulator and subtract `int(debt)` when
it reaches 1, keeping the remainder. Without this, integer rounding either freezes the fade
(subtract 0) or runs it ~1.5x too fast (subtract 1).

**Behaviour changes to accept, or decide against.** These are real, and small:

- Fade curve goes from per-point cubic-eased to a global linear decay. Distinguishable side
  by side; not obviously worse. If the eased curve matters, apply the easing to the
  per-frame subtraction amount instead.
- Overlapping trail points composite once and then fade together, rather than
  re-compositing every frame. Overlap brightness is unchanged; only the fade-out is joint.
- All live circles draw on top of all trails. Currently a newer group's trail can cover an
  older group's live circle. The new ordering is arguably the more correct one.
- Window resize must recreate the buffer (trails lost, or scaled). Resize is already broken
  — see section 4.

### Phase 2 — Bound the gradient cache

Needed regardless of Phase 1, and required before any Android build.

- **Quantise the colour key.** Round r,g,b to a step of 8 or 16 before it enters the key.
  This turns an unbounded key space into a bounded one and is invisible at these sizes.
- **Add real eviction.** LRU with a hard cap sized from a *memory* budget, not an entry
  count — 1000 entries of 200x200 RGBA is 160 MB.
- **Better: tint at blit time.** Generate one white gradient sprite per size and apply the
  colour with `special_flags=BLEND_RGBA_MULT`. That collapses the cache from
  (size x colour x alpha) to just (size) — a few dozen surfaces total, and probably makes
  eviction moot.

### Phase 3 — Hot-path cleanup

Only worth doing after Phase 1. Individually small, but this is what stands between "fast"
and "headroom for 3x the particles on a phone".

- `PolarMotion` clamps on every property get and set; `update()` costs ~10 property calls
  plus clamps per circle per frame. Use `__slots__` and plain attributes internally,
  clamping once at the end of `update()`.
- `SpingleColors.getColor` runs a full RGB->LAB->RGB round trip on cache miss. After Phase 1
  it is called ~50x/frame instead of 76,000x, so it drops off the profile — but replace
  `_manage_cache`'s "rebuild the dict by halving" with an `OrderedDict` LRU anyway.
- `Springle.toggle_options_menu` runs a *blocking* 11-iteration animation loop that calls
  `self.draw()` directly. At the current 8 FPS that is a 1.4 s freeze every time the menu is
  opened. Drive the slide from the main loop instead.

### Phase 4 — GPU rendering (optional on desktop, likely required on Android)

`pygame._sdl2.video` ships with pygame-ce and exposes `Renderer` / `Texture` backed by real
GPU drivers. Confirmed present here: `direct3d, direct3d11, direct3d12, opengl, opengles2,
software`. **`opengles2` is the Android backend**, so this path carries over to the port.

Two ways to use it:

- **Accumulation as a GPU render target** — the Phase 1 design, but the buffer is a texture
  and the fade is a blend op. Frees the CPU entirely.
- **Instanced point sprites** — one draw call for all N points with age as a per-vertex
  attribute, so the exact per-point cubic fade is preserved and nothing is ever "baked".
  More faithful to the current look; more work.

`lib/SpringleGPU.py` (moderngl) should be treated as a dead end and deleted or rewritten:
it calls `self.fbo.read()` every frame, pulling the entire framebuffer back to the CPU, then
`pygame.transform.smoothscale`s it. That readback stall is why it "kind of works but is
buggy" — it does GPU rendering and then throws away the reason to. It also needs numpy and
moderngl, neither currently installed, and moderngl is not viable on Android.

### Recommended order

Phase 1 -> Phase 2 -> measure -> Phase 3 if needed -> Phase 4 only if the Android target
demands it (see `docs/ANDROID_PLAN.md`).

Phase 1 + 2 alone should take the 30 s-fade worst case from 8 FPS to vsync-locked and remove
the memory blocker. Everything after that is headroom, not rescue.

---

## 4. Correctness bugs found along the way

Not performance, but found while reading. Roughly by impact.

1. **`lib/OrbitGroup.py:149` — `'color_index': 0` for every circle in a group.** All circles
   in a group render in the identical colour; 11 of the 12 colours in each palette are never
   used. The Kivy port uses `i % COLORS_PER_PALETTE`, which suggests this is an unintended
   regression rather than a design choice. **Please confirm which you want** — one line
   either way.
2. **No window resize handling.** `Springle.py` opens the display `RESIZABLE` but never
   handles `VIDEORESIZE`. `self.width/height` and `circle_system.WIDTH/HEIGHT/center` keep
   their initial values, so after a resize the centre is wrong and the visibility test uses
   stale bounds. Very likely the cause of the open todo items "some groups stall at a certain
   radius" and "circles aren't plotted properly at the side of the screen".
3. **`OrbitGroup.validate_parameters` does nothing.** It reassigns its local parameters and
   returns; the caller's values are unaffected. Either return corrected values or drop it.
4. `Springle.update`'s group-limit pruning removes the *first* non-mouse group in list order,
   not the oldest, and only one per frame. `SpringleCircle.set_max_groups` already does this
   correctly by `creation_time`; the duplicate logic in `Springle.update` should just go.

---

## 5. How to measure

```
python test/bench_headless.py [warm_seconds] [fade_duration]
```

Prints steady-state trail count and a per-frame breakdown of `update()`, `draw()`, the
element-build/sort portion, the blit portion, and the gradient cache size. Run it before and
after each phase; hold the trail-point count constant when comparing.


---

## 6. Results

### pygame (`lib/`, `Springle.py`)

Same machine, same workload, 1080x1080, measured with `test/bench_headless.py`:

| fade_duration | before (frame total) | after | speedup |
|---|---|---|---|
|  5 s |  12.92 ms |  0.47 ms |  27x |
| 10 s |  26.50 ms |  ~0.45 ms |  59x |
| 20 s |  55.13 ms |  ~0.62 ms |  89x |
| 30 s | 125.76 ms |  0.48 ms | **262x** |

Cost is now flat: the 30 second fade case costs the same as the 5 second case, because
per-frame work no longer scales with live trail count. The 8 FPS worst case is gone.

Memory over 5+ minutes of continuous simulation:

| | before | after |
|---|---|---|
| gradient cache | 123 MB after 6 min, still climbing linearly | **0.11 MB, 17 entries, flat** |
| colour cache | rebuilt by halving on overflow | capped at 1000, LRU |

### Kivy (`kivySpringle/`)

1080x1080, 30 s fade, 10 groups, uncapped, measured over 3,600 consecutive frames:

| frames | FPS | ms/frame | canvas instructions |
|---|---|---|---|
|  120-600  | 1556.5 | 0.64 | 54 |
|  600-1200 | 1516.6 | 0.66 | 42 |
| 1200-1800 | 1495.3 | 0.67 | 42 |
| 1800-2400 | 1576.7 | 0.63 | 30 |
| 2400-3000 | 1739.8 | 0.57 | 21 |
| 3000-3600 | 1500.8 | 0.67 | 33 |

**No degradation over time, and canvas instruction count stays bounded.** Previously the
canvas grew by ~50 permanent instructions every frame and was never cleared.

This settles the question raised in `ANDROID_PLAN.md` section 1: **Kivy was never the
problem.** At 0.64 ms/frame it is in the same class as the fixed pygame renderer
(0.48 ms/frame), and both are trivially 60 FPS capable. The original "Kivy is slower than
pygame" conclusion was measuring a bug, not a framework ceiling.

### What was actually changed

**pygame**
- `lib/SpringleCircle.py` rewritten: persistent `trail_surface` accumulation buffer faded
  with `BLEND_RGBA_SUB`; per-circle `trail` lists and `fading_trails` deleted entirely.
- `GradientCache` reworked to cache white masks keyed on quantised size only, tinted at
  blit time with `BLEND_RGBA_MULT`. Verified to reproduce the original gradient to within
  1/255 per channel. LRU with a byte budget on top.
- `lib/PolarMotion.py`: `__slots__`, and `update()` reads/writes fields directly instead of
  going through ten clamping property calls per circle per frame.
- `lib/SpingleColors.py`: `OrderedDict` LRU instead of rebuild-by-halving.
- `Springle.py`: non-blocking options panel slide; `VIDEORESIZE` handling; duplicate group
  pruning removed.
- `lib/SpringleGPU.py` deleted (moderngl, unused, did a full framebuffer readback every
  frame; not viable on Android).

**Kivy**
- `kivySpringle/lib/KivySpingleCircle.py` rewritten around a persistent `Fbo`, faded with
  `GL_FUNC_REVERSE_SUBTRACT` on the alpha channel only. Verified against a real GL context:
  alpha decrements exactly, RGB does not drift, and it reaches exactly zero with no residue.
- One gradient texture total, scaled by the GPU and tinted by the vertex `Color`, replacing
  the per-(size, colour, alpha) texture cache.
- `kivySpringle/lib/TrailStore.py` deleted.
- Canvas accumulation bug fixed; live circles now live in `canvas.after` and are rebuilt
  each frame (a few dozen instructions).
- Clock now ticks at display rate with the real `dt` (was 120 Hz with a hardcoded 1/60).
- Fixed: double group creation, pop-while-iterating in two loops, the trail-spacing gate
  that reassigned `_last_trail_time` every iteration (so points were almost never emitted),
  resize rebuilding the whole system, and a spawn-cooldown lockout.

### Notes

- The `color_index` question from section 4 is **resolved as not-a-bug**: the README
  screenshot (`docs/images/springle_main.png`) shows each group rendering in a single
  colour, so the pygame behaviour is the intended look and was left alone. The Kivy port
  keeps its own per-circle colouring. Changing either is still a one-line edit.
- Running the Kivy version requires `kivy`, `kivymd==1.2.0` and `psutil`. The UI code uses
  the KivyMD 1.x API (`MDRaisedButton` etc.) and does not import under KivyMD 2.x.
