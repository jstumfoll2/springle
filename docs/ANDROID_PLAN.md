# Springle Android Port Plan

Companion to `docs/PERFORMANCE_PLAN.md`. Read that one first — most of the Android risk is
really the performance problem wearing a different hat.

**Scope of evidence.** All desktop numbers — pygame and Kivy — are measured on this machine.
Kivy 2.3.1 / KivyMD 1.2.0 are now installed and both renderers were run and profiled
against a real GL context (NVIDIA RTX 3060 Ti). The Kivy diagnosis in section 2 below was
originally written from reading the code; every item in it has since been reproduced and
fixed.

**Nothing here has been run on an Android device.** Every claim about mobile performance
remains an estimate from desktop measurements plus known mobile characteristics. A desktop
discrete GPU is not a phone: the numbers below establish that the *algorithm* is
constant-cost, not that a given phone will hold 60 FPS. Section 5 step 1 is still the
measurement that decides that, and it is still outstanding.

---

> **UPDATE — the section 5 spike has now been run on desktop.** Both renderers were
> rebuilt around the accumulation design and measured. Kivy holds **0.64 ms/frame flat over
> 3,600 frames** at 1080x1080 with a 30 s fade, versus 0.48 ms/frame for the fixed pygame
> renderer. The "Kivy is slower" result was a bug (section 2.1), not a framework ceiling,
> and it is fixed. **Step 0 is done; step 1 — the same measurement on a physical phone —
> is still outstanding**, and remains the thing that actually decides this.
> See `PERFORMANCE_PLAN.md` section 6.

## 1. Short answer to "is Kivy still the best path?"

**Probably yes — but not for the reason you'd abandon it, and not with the renderer it has
now.**

The conclusion "Kivy was slower than pygame" is not a fair test of Kivy. The Kivy port has
a specific, findable bug that would make *any* framework crawl, and it was never fixed
before the pivot. Details in section 2. Until that bug is fixed and re-measured, there is
no evidence about Kivy's actual ceiling on this workload.

Meanwhile the pygame-to-Android route has a concrete blocker that the current
`buildozer.spec` will hit (section 3), and it leaves you writing a touch UI from scratch
anyway — which is most of what Kivy was going to give you.

That said, this is a decision worth **one day of spike work rather than an argument**. See
section 5.

---

## 2. Why the Kivy version was slow

Four things, in descending order of severity. All are in the code, none are inherent to Kivy.

### 2.1 The canvas is never cleared (this is the one) — FIXED

`kivySpringle/lib/SpringleWidget.py`, `widget_update()`:

```python
with self.canvas:
    self._update_background()
    self.circle_system.draw(self.canvas, self.params.gradient_sharpness)
```

`KivySpingleCircle.draw()` constructs a fresh `Ellipse` instruction for every trail point,
then calls `self.trail_store.clear_all()`. But `self.canvas` is only ever cleared by hand
when you press `c`. So every frame **appends** a new batch of `Ellipse` instructions that
are never removed.

At ~50 new points per frame and 60 fps, the canvas holds 3,000 instructions after one
second, 180,000 after a minute, and Kivy re-walks and re-renders all of them every frame,
forever. It also means the trails never actually fade — the instructions are immutable once
placed, so the alpha you see is whatever it was at creation.

This is not "Kivy has overhead". This is an unbounded leak of GPU draw calls. It fully
accounts for the app becoming unusable within seconds.

### 2.2 Texture churn in the gradient cache — FIXED

`GradientCache` is constructed with `alpha_step=2` (the pygame one uses 16), and the key
includes the raw interpolated RGB. Every miss runs a numpy meshgrid and a
`Texture.blit_buffer()` — a GPU upload — on the render thread. With a 1000-entry cap and
FIFO eviction, this thrashes: entries get evicted while still in use and immediately
re-uploaded. Same root cause as the desktop cache problem, but the cost per miss is much
higher because it crosses to the GPU.

### 2.3 Simulation runs at the wrong rate — FIXED

`Clock.schedule_interval(self.widget_update, 1.0/120.0)` schedules at 120 Hz, but
`widget_update` passes a hardcoded `1/60` as dt. So the simulation advances at up to 2x
real time while doing double the work, and ignores the real frame interval entirely. Trail
points are generated at twice the intended rate, which feeds 2.1.

### 2.4 Groups are created twice — FIXED

`KivySpingleCircle.create_new_group()` already appends to `self.groups` and increments
`_next_group_id`. Both `create_new_group_wparams()` and `_handle_mouse_input()` then append
the same group **again** and allocate a second, orphaned `Canvas()`:

```python
new_group = self.create_new_group(...)   # appends, allocates layer, bumps id
...
self.canvas_layers[self._next_group_id] = Canvas()   # orphan
self._next_group_id += 1
self.groups.append(new_group)            # duplicate
```

Every group therefore appears twice in `self.groups`, gets updated twice per frame, and
emits two trail points per circle per frame. Double the particles, double the motion.

### 2.5 Smaller ones in the same files — FIXED

- `KivySpingleCircle.group_update()` does `self.groups.pop(i)` while iterating with
  `enumerate` — skips the next group each time one is removed.
- `TrailStore.trail_store_update()` does `self.trails.pop(i)` inside `for i, trail in
  enumerate(self.trails)`, then assigns `trail.alpha = self._alpha_values[i]` — indices are
  shifted after the pop, so alphas land on the wrong points.
- `TrailStore` preallocates two 50,000-element numpy arrays and then reassigns both to
  freshly allocated arrays on every update. The preallocation does nothing.
- `KivySpingleCircle._get_cache_key()` references `self.size_step` / `self.alpha_step`,
  which do not exist on the class. Dead code — it would raise if called.
- `draw()` binds `layer_canvas = self.canvas_layers[element.group_id]` and never uses it
  (the `with layer_canvas:` is commented out). The whole `canvas_layers` mechanism is
  vestigial.
- `Ellipse(..., pos=(x - size/2, ...), size=(size, size))` treats `size` as a diameter,
  while the pygame version treats it as a radius (`x - size`, `size*2`). Kivy circles render
  at half the intended size.

**None of this is a framework verdict.** It is a port that was never debugged.

---

## 3. The problem with the current pygame-to-Android route

`buildozer.spec` at the repo root currently says:

```
requirements = python3,pygame,pygame_gui
source.exclude_dirs = tests, bin, .git, __pycache__, kivySpringle
```

Two verified problems:

**pygame_gui cannot be satisfied.** Installed `pygame_gui` 0.6.14 declares
`Requires-Dist: pygame-ce>=2.5.3, python-i18n>=0.3.9`. python-for-android's `pygame` recipe
(in your `.buildozer` checkout) builds **upstream pygame 2.1.0**, not pygame-ce, and there
is no `pygame_ce` recipe among the 148 recipes present. So `pygame_gui` will either fail
dependency resolution or, if forced through, run against an API from 2021 that it does not
target. `python-i18n` also isn't listed in your requirements and would need adding.

**The recipe itself is flagged as incomplete.** From
`pythonforandroid/recipes/pygame/__init__.py`:

> ".. warning:: Some pygame functionality is still untested, and some dependencies like
> freetype, postmidi and libjpeg are currently not part of the build. It's usable, but not
> complete."

Pinned at 2.1.0 with an explicit "usable, but not complete" caveat is a thin foundation.
Compare to `kivy`, which is p4a's flagship recipe and the one that actually gets exercised
by the maintainers.

**Also:** your p4a checkout is `release-2024.01.21`. That is old. Some of the above may have
improved upstream — a pygame-ce recipe may exist by now. **Verify before deciding**; don't
take the checkout as current.

**And regardless of framework:** pygame_gui's options panel is a desktop UI. 20 px sliders
and a 300 px fixed-width drawer are unusable with a thumb, and pygame_gui has no concept of
screen density. You will be rewriting that panel for touch no matter which path you take.
That work is already done in `kivySpringle/lib/OptionsPanel.py`.

---

## 4. Option comparison

| | **A. pygame + p4a** | **B. Kivy/KivyMD + p4a** | **C. pygame + `_sdl2` GPU** |
|---|---|---|---|
| Rewrite cost | none (code exists) | render layer only (~80% of port exists) | render layer |
| p4a support | recipe pinned to pygame 2.1.0, "not complete" | flagship, maintained | same recipe risk as A |
| GPU render target | undocumented on this recipe | `kivy.graphics.Fbo`, documented | `Renderer` targets; `opengles2` driver confirmed available |
| Touch UI | must build from scratch | KivyMD widgets, already started | must build from scratch |
| Density (dp/sp) | manual | built in | manual |
| Lifecycle / back button | manual | `on_pause`/`on_resume`, `K_AC_BACK` handled | manual |
| Main risk | build breakage you fix alone | Kivy per-instruction overhead (unquantified) | pygame 2.1.0 `_sdl2` API drift |

Option D, worth naming and probably not worth taking: the visual is fundamentally a
fullscreen shader over an accumulation texture. A native GLES / Godot implementation would
be the fastest possible and would sidestep Python-on-Android entirely — but it throws away
the whole codebase. Only revisit if both A and B fail their spikes.

---

## 5. Recommendation: decide with a spike, not an argument

Before committing months either way, spend a day on this:

**Step 0 (half a day, desktop). — DONE.** Fixed bug 2.1 in the Kivy port (it now keeps one
`Fbo` and draws into it), plus 2.2 through 2.5. Result: 0.64 ms/frame, flat over 3,600
frames, canvas instruction count bounded at a few dozen. Same class as the fixed pygame
renderer. The "Kivy is slow" question is settled.

**Step 1 (half a day, on the target phone).** Write a ~150-line throwaway Kivy app that does
*only* the accumulation render: one `Fbo`, fade it each frame, draw 60 new sprites into it,
blit to screen. No simulation, no UI. Build it with buildozer and run it on the oldest phone
you care about. Report the frame time.

If step 1 holds 60 fps, commit to Kivy — the framework question is answered and everything
else is ordinary work. If it does not, run the same spike in pygame before concluding the
problem is Kivy; a fullscreen composite that is too slow in one will likely be too slow in
both, and that would point at option D.

My expectation, stated so it can be checked: **the spike passes comfortably.** A fullscreen
fade plus blit at 1080x2400 is ~5 M pixels of GPU fill per frame. Mobile GPUs do this in
well under a millisecond; it is a fraction of what any 2D game does routinely. The current
app is slow because it does 76,000 CPU blits, not because compositing a screen is hard.

---

## 6. If Kivy is confirmed — port plan

**Phase A: fix the desktop pygame version first. — DONE.** See `PERFORMANCE_PLAN.md`
section 6.

**Phase B: rebuild the Kivy render layer around a single `kivy.graphics.Fbo`. — DONE.**
- One persistent Fbo the size of the widget; `fbo.clear()` after each `fbo.draw()` so
  instructions do not accumulate.
- Each frame: fade it, draw the frame's new points into it, then a single `Rectangle` in
  `canvas.before` textured with `fbo.texture`. Live circles rebuilt in `canvas.after`.
- `TrailStore`, `canvas_layers` and the per-point `Ellipse` path are gone.
- The fade-precision concern was real and is handled: multiplicative fading does stall at low
  8-bit values, so the implementation uses `GL_FUNC_REVERSE_SUBTRACT` on the alpha channel
  only, via a `kivy.graphics.Callback`. Verified against a real GL context — alpha decrements
  by exactly 1 per step, RGB is untouched, and it reaches exactly 0 with no residue. No
  GLES3/RGBA16F needed.
- One caveat found while doing it: Kivy's default blend state is *not* what you would guess.
  It is `glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE)` —
  additive on the alpha channel. Restoring `SRC_ALPHA/ONE_MINUS_SRC_ALPHA` for alpha after
  the subtract pass silently makes overlapping trail points too transparent. Query
  `glGetIntegerv(GL_BLEND_SRC_ALPHA)` rather than assuming.

**Phase C: reconcile the two ports.** `lib/` and `kivySpringle/lib/` currently hold divergent
copies of `PolarMotion`, `MouseControlSystem`, `SpingleColors` and `OrbitGroup` — four files
duplicated and already drifting (`color_index` differs between them; see performance plan
bug 1). Extract the framework-independent simulation into one shared package with a thin
renderer interface, so a fix lands once. Do this before Phase B if the divergence is already
biting.

**Phase D: Android-specific work**, none of which is optional:
- `on_pause` / `on_resume`. Android *will* background you; without these the app is killed
  and restarts cold.
- Back button -> close the options drawer, not the app.
- Density: every dimension in `dp`, every font in `sp`. The 300 px drawer is roughly a third
  of a 1080 px-wide phone at 1x and nearly the whole screen at 3x.
- Portrait/landscape rotation recreates the surface — the Fbo and the simulation centre must
  be rebuilt (this is the same resize bug as performance plan item 2; fix it once, in shared
  code).
- Memory ceiling: performance plan phase 2 is a hard prerequisite. 123 MB of unbounded cache
  growth in 6 minutes is an OOM kill on a phone.
- Frame pacing: drive from `Clock.schedule_interval(cb, 0)` and use the real dt, not a
  hardcoded constant.
- Battery: consider dropping to 30 fps when the app is not being touched.

**Phase E: build and ship.**
- Update the p4a checkout; re-check what recipes exist before locking anything in.
- Update `buildozer.spec`: `requirements = python3,kivy,kivymd,pillow`, drop
  `pygame`/`pygame_gui`, change `source.exclude_dirs` to exclude the *pygame* tree instead of
  `kivySpringle`, raise `android.api` (31 is below current Play Store minimums — check the
  current requirement before submitting), keep `android.archs = arm64-v8a` and add
  `armeabi-v7a` only if you actually need old devices.
- Remove `android.permissions = INTERNET` — this app doesn't use the network, and asking for
  a permission you don't need is a needless review flag.
- Test on a physical low-end device early, not just an emulator. Emulator GPU behaviour is
  not representative.

---

## 7. Open questions for you

1. **Is `color_index: 0` in `lib/OrbitGroup.py` deliberate?** It makes every circle in a
   group one colour. The Kivy port spreads colours across the palette. They can't both be
   right and it changes the look significantly.
2. **How much fade-curve fidelity do you want to trade for speed?** The accumulation design
   changes the per-point cubic ease into a global decay. Cheap and near-identical; if the
   exact curve is precious, the instanced-sprite approach preserves it for more work.
3. **What is the oldest phone that has to run this?** It sets whether GLES3 (and therefore
   float render targets, which make the fade problem disappear) is on the table.
