"""Headless benchmark for the pygame Springle update/draw loop.

Runs the real SpringleCircle with no window so we can measure where frame time
goes as the simulation reaches steady state.

Usage:  python test/bench_headless.py [warm_seconds] [fade_duration]
"""
import os, sys, time
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame
from lib.SpringleCircle import SpringleCircle
from lib.SpringleParams import SpringleParams

W, H = 1080, 1080
DT = 1.0 / 60.0
MAX_ALPHA = 200


def make_params(fade):
    return SpringleParams(
        min_circles=4, max_circles=12,
        radial_velocity=25, angular_velocity=1.0,
        radial_acceleration=3, angular_acceleration=0.5,
        base_size=20,
        mouse_button_pressed=False, mouse_pos=(0, 0),
        fade_duration=fade, space_factor=0.5,
        max_alpha=MAX_ALPHA, auto_generate=True,
    )


def main():
    warm = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
    fade = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    cs = SpringleCircle(4, 12, 25, 1.0, 0.5, 3, 20, W, H)
    cs.set_max_groups(10)
    cs.spawn_cooldown_start = 2.5
    cs.spawn_cooldown_current = 2.5
    params = make_params(fade)

    # warm up the simulation so trails reach steady state
    for _ in range(int(warm / DT)):
        cs.update(DT, params)
        cs.draw(screen)

    circles = sum(len(g.circles) for g in cs.groups)

    N = 120
    t0 = time.perf_counter()
    for _ in range(N):
        cs.update(DT, params)
    t_update = (time.perf_counter() - t0) / N

    t0 = time.perf_counter()
    for _ in range(N):
        screen.fill((0, 0, 0))
        cs.draw(screen)
    t_draw = (time.perf_counter() - t0) / N

    total = t_update + t_draw
    print(f"fade={fade:>5}s  groups={len(cs.groups):>3}  live circles={circles:>4}")
    print(f"  update()        {t_update*1000:8.2f} ms   (motion + trail stamping + fade)")
    print(f"  draw()          {t_draw*1000:8.2f} ms   (composite + live circles)")
    print(f"  frame total     {total*1000:8.2f} ms  ->  {1.0/total:7.1f} FPS  (render budget only)")
    print(f"  gradient masks  {len(cs.gradient_cache):>8}   ({cs.gradient_cache.nbytes/1e6:.2f} MB)")
    pygame.quit()


if __name__ == '__main__':
    main()
