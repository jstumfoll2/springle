"""
Springle - core particle system (pygame renderer).

Rendering strategy
------------------
A trail point is immutable once created: its position, colour and size never
change after it is laid down.  Only its alpha decays.  The previous design
re-derived and re-blitted every live point on every frame, which cost roughly
1.4 us per point per frame -- linear in trail count, and enough to put the
30 second fade case at 8 FPS with 76,000 points alive.

Instead, trail points are stamped once into a persistent accumulation surface
which is then faded in place each frame with a single BLEND_RGBA_SUB pass.
Per-frame render cost is constant: it does not depend on fade duration, group
count or trail density.  Only the ~50 live circles are redrawn each frame.

Gradient sprites are cached as white masks keyed on quantised size only, and
tinted at blit time with BLEND_RGBA_MULT.  Caching the fully coloured sprite
instead (the old behaviour) grew without bound, because the colours come from a
continuous LAB interpolation -- measured at 123 MB after six minutes of running.
"""

import math
from collections import OrderedDict

import pygame

# Local imports
from lib.OrbitGroup import OrbitGroup
from lib.SpingleColors import SpingleColors
from lib.MouseControlSystem import MouseControlSystem
from lib.SpringleParams import SpringleParams


class GradientCache:
    """Bounded cache of white radial-gradient sprites, tinted when drawn.

    The cache key is the quantised sprite size alone, so its size is bounded by
    ``max_size / size_step`` entries no matter how many distinct colours the
    palettes pass through.  A byte budget with LRU eviction caps it further.

    Each mask stores the gradient's brightness falloff in RGB and its alpha
    falloff in A, so a single ``BLEND_RGBA_MULT`` by ``(r, g, b, alpha)``
    reproduces the original per-colour gradient to within 1/255 per channel.
    """

    NUM_STEPS = 15          # concentric circles per gradient
    SHADE_FALLOFF = 0.5     # brightness reduction toward the sprite centre
    ALPHA_FALLOFF = 0.3     # alpha reduction toward the sprite centre

    def __init__(self, size_step=2, max_size=200, byte_budget=24 * 1024 * 1024):
        self.size_step = size_step
        self.max_size = max_size
        self.byte_budget = byte_budget
        self._masks = OrderedDict()
        self._bytes = 0

    def _quantize(self, size):
        """Snap a size to the cache grid, clamped to a drawable range."""
        step = self.size_step
        q = int(round(size / step)) * step
        return max(step, min(self.max_size, q))

    def _build_mask(self, size):
        surface = pygame.Surface((size * 2, size * 2), pygame.SRCALPHA)
        center = (size, size)
        for i in range(self.NUM_STEPS):
            factor = i / self.NUM_STEPS
            shade = int(255 * (1 - factor * self.SHADE_FALLOFF))
            alpha = int(255 * (1 - factor * self.ALPHA_FALLOFF))
            pygame.draw.circle(surface, (shade, shade, shade, alpha),
                               center, size * (1 - factor))
        return surface

    def _get_mask(self, size):
        q = self._quantize(size)
        mask = self._masks.get(q)
        if mask is not None:
            self._masks.move_to_end(q)
            return mask

        mask = self._build_mask(q)
        self._masks[q] = mask
        self._bytes += (q * 2) * (q * 2) * 4

        while self._bytes > self.byte_budget and len(self._masks) > 1:
            evicted_size, evicted = self._masks.popitem(last=False)
            self._bytes -= (evicted_size * 2) * (evicted_size * 2) * 4

        return mask

    def get_sprite(self, size, color, alpha):
        """Return a sprite of `size` tinted to `color` at `alpha`.

        The returned surface is freshly allocated and safe for the caller to
        keep; it is not shared with the cache.
        """
        mask = self._get_mask(size)
        sprite = mask.copy()
        sprite.fill((color[0], color[1], color[2], alpha),
                    special_flags=pygame.BLEND_RGBA_MULT)
        return sprite

    def __len__(self):
        return len(self._masks)

    @property
    def nbytes(self):
        return self._bytes


class SpringleCircle:
    def __init__(self, min_circles, max_circles,
                 radial_velocity, angular_velocity,
                 radial_acceleration, angular_acceleration,
                 base_size, WIDTH, HEIGHT):

        # Add simulation time tracking
        self.simulation_time = 0.0

        # Initialize with default parameters
        self.params = SpringleParams.from_defaults()

        self.groups = [OrbitGroup(min_circles, max_circles, 0, base_size,
                                  radial_velocity, angular_velocity,
                                  radial_acceleration, angular_acceleration, False)]
        # Store creation time with the initial group
        self.groups[0].creation_time = 0.0
        self.max_groups = 7

        self.WIDTH = WIDTH
        self.HEIGHT = HEIGHT
        self.center = (WIDTH // 2, HEIGHT // 2)
        self.screen_diagonal = math.sqrt(WIDTH ** 2 + HEIGHT ** 2)

        self.color_transition_speed = 0.2
        self.spawn_cooldown_start = 4.0
        self.spawn_cooldown_current = self.spawn_cooldown_start
        self.fade_duration = 10.0  # Time in seconds for trails to fully fade
        self.max_alpha = 200       # Peak alpha a freshly stamped trail point gets

        self.colors = SpingleColors()
        self.mouse_control = MouseControlSystem()
        self.mouse_control.set_screen_center(self.center)

        # Persistent trail accumulation surface.  Trails are stamped into this
        # once and then faded in place, rather than being redrawn every frame.
        self.trail_surface = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        # The per-frame fade step is usually fractional (e.g. 200/(5*60) = 0.67).
        # Carrying the remainder keeps the average decay rate correct; rounding
        # it per frame would either stall the fade or run it ~1.5x too fast.
        self._fade_debt = 0.0

        self.gradient_cache = GradientCache(size_step=2, max_size=200)

    # ------------------------------------------------------------------
    # Rendering helpers
    # ------------------------------------------------------------------

    def _blit_sprite(self, dest, x, y, size, color, alpha):
        """Blit a gradient sprite centred on (x, y)."""
        if alpha <= 0:
            return
        sprite = self.gradient_cache.get_sprite(size, color, alpha)
        radius = sprite.get_width() * 0.5
        dest.blit(sprite, (x - radius, y - radius))

    def _fade_trail_surface(self, dt):
        """Decay the accumulation surface by one frame's worth of alpha.

        Subtracting only the alpha channel leaves the trail colours untouched,
        so hues do not drift as they fade, and points reach exactly zero alpha
        rather than leaving residue.
        """
        if self.fade_duration <= 0:
            self.trail_surface.fill((0, 0, 0, 0))
            self._fade_debt = 0.0
            return

        self._fade_debt += self.max_alpha * dt / self.fade_duration
        step = int(self._fade_debt)
        if step > 0:
            self._fade_debt -= step
            self.trail_surface.fill((0, 0, 0, min(255, step)),
                                    special_flags=pygame.BLEND_RGBA_SUB)

    def clear_trails(self):
        """Erase every trail point."""
        self.trail_surface.fill((0, 0, 0, 0))
        self._fade_debt = 0.0
        for group in self.groups:
            for circle in group.circles:
                circle['last_trail_pos'] = None

    def resize(self, width, height):
        """Adapt the system to a new window size, keeping trails centred."""
        if width <= 0 or height <= 0:
            return
        if width == self.WIDTH and height == self.HEIGHT:
            return

        previous = self.trail_surface
        self.WIDTH = width
        self.HEIGHT = height
        self.center = (width // 2, height // 2)
        self.screen_diagonal = math.sqrt(width ** 2 + height ** 2)

        self.trail_surface = pygame.Surface((width, height), pygame.SRCALPHA)
        # Re-centre the existing trails on the new centre so the pattern stays
        # aligned with the groups that drew it.
        self.trail_surface.blit(
            previous,
            (self.center[0] - previous.get_width() // 2,
             self.center[1] - previous.get_height() // 2),
        )

        self.mouse_control.set_screen_center(self.center)

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def should_add_trail_point(self, new_pos, last_pos, circle_size, space_factor, dt=0):
        """Determine if a new trail point should be added based on distance."""
        if last_pos is None:
            return True
        dx = new_pos[0] - last_pos[0]
        dy = new_pos[1] - last_pos[1]
        distance = math.sqrt(dx * dx + dy * dy)
        return (distance >= circle_size * space_factor)

    def set_max_groups(self, value):
        """Set the maximum number of allowed groups."""
        self.max_groups = int(value)
        self._trim_to_max_groups()

    def _trim_to_max_groups(self):
        """Drop the oldest active groups until the cap is satisfied.

        Eviction is by creation_time, so the group the user is currently
        dragging (always the newest) is never the one removed.
        """
        active_groups = [g for g in self.groups if g.active]
        while len(active_groups) > self.max_groups:
            oldest_group = min(active_groups, key=lambda g: g.creation_time)
            self.groups.remove(oldest_group)
            active_groups.remove(oldest_group)

    def calculate_circle_size(self, radius, base_size, size_variation):
        """Calculate circle size based on radius from center."""
        size_factor = math.log(radius + 1) / 5 if radius > 0 else 1
        return base_size * size_variation * size_factor

    def update(self, dt: float, params: SpringleParams) -> None:
        """Update all groups, stamp new trail points and handle mouse input."""
        self.simulation_time += dt

        self.fade_duration = params.fade_duration
        self.max_alpha = params.max_alpha
        need_new_group = False

        # Handle mouse input
        if params.mouse_button_pressed and params.mouse_pos:
            if not self.mouse_control.is_dragging:
                self.mouse_control.start_drag(params.mouse_pos)
                new_group = OrbitGroup(
                    params.min_circles, params.max_circles, 0, params.base_size,
                    0, 0, 0, 0, True
                )
                new_group.creation_time = self.simulation_time
                new_group.set_group_position(params.mouse_pos, self.center)
                self.groups.append(new_group)
            else:
                self.mouse_control.update_drag(params.mouse_pos, dt)
                if self.groups:
                    latest_group = self.groups[-1]
                    latest_group.set_group_position(params.mouse_pos, self.center)

        elif self.mouse_control.is_dragging:
            velocity = self.mouse_control.end_drag()
            if self.groups:
                latest_group = self.groups[-1]
                latest_group.handle_mouse_release(params.mouse_pos, velocity, self.center)

        # Fade existing trails before stamping this frame's new points, so the
        # new ones land at full alpha.
        self._fade_trail_surface(dt)

        active_groups = 0
        for group in self.groups:
            if not group.active:
                continue

            active_groups += 1
            group.update_circle_acceleration(params.radial_acceleration,
                                             params.angular_acceleration)
            group.update_circle_size(params.base_size)

            # Update color transition
            group.color_transition += dt * self.color_transition_speed
            if group.color_transition >= 1:
                group.color_transition = 0
                group.palette_index = (group.palette_index + 1) % self.colors.numPatterns()

            group.update_circle_positions(dt)

            # Check if group is still visible
            group.active = group.is_circle_visible((self.WIDTH, self.HEIGHT))

            # Trails already stamped into the accumulation surface keep fading on
            # their own, so a group leaving the screen needs no special handling.
            if group.active:
                self._update_group_trails(group, params.space_factor)

        # Spawn cooldown / new groups
        if self.spawn_cooldown_current >= 0:
            self.spawn_cooldown_current -= dt

        if self.spawn_cooldown_current <= 0 and params.auto_generate:
            need_new_group = True
            self.spawn_cooldown_current = self.spawn_cooldown_start

        if need_new_group and active_groups < self.max_groups:
            new_group = OrbitGroup(
                params.min_circles, params.max_circles, 0, params.base_size,
                params.radial_velocity, params.angular_velocity,
                params.radial_acceleration, params.angular_acceleration, False
            )
            new_group.creation_time = self.simulation_time
            self.groups.append(new_group)
            self.spawn_cooldown_current = self.spawn_cooldown_start

        # Drop groups that have left the screen
        self.groups = [group for group in self.groups if group.active]

        # Mouse-created groups bypass the spawn check above, so enforce the cap.
        if len(self.groups) > self.max_groups:
            self._trim_to_max_groups()

    def _update_group_trails(self, group, space_factor):
        """Stamp new trail points for a single group into the accumulation surface."""
        for circle in group.circles:
            x, y = group.get_circle_cartesian_pos(circle, self.center)

            current_size = self.calculate_circle_size(
                circle['motion'].radius,
                circle['base_size'],
                circle['size_variation']
            )

            if self.should_add_trail_point((x, y), circle['last_trail_pos'],
                                           current_size, space_factor):
                color = self.colors.getColor(group.palette_index,
                                             circle['color_index'],
                                             group.color_transition)
                self._blit_sprite(self.trail_surface, x, y,
                                  current_size, color, self.max_alpha)
                circle['last_trail_pos'] = (x, y)

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def draw(self, screen, max_alpha=None):
        """Composite the trail surface, then draw live circles on top.

        `max_alpha` is accepted for backwards compatibility; the value now comes
        from SpringleParams during update(), since trails are stamped there.
        """
        if max_alpha is not None:
            self.max_alpha = max_alpha

        screen.blit(self.trail_surface, (0, 0))

        # Live circles are drawn above all trails.  Previously a newer group's
        # trail could cover an older group's live circle; drawing every live
        # circle last is both cheaper and the more sensible ordering.
        max_x = self.WIDTH * 1.2
        max_y = self.HEIGHT * 1.2
        for group in self.groups:
            if not group.active:
                continue

            color = self.colors.getColor(
                group.palette_index,
                group.circles[0]['color_index'],
                group.color_transition
            ) if group.circles else None

            for circle in group.circles:
                x, y = group.get_circle_cartesian_pos(circle, self.center)
                if not (0 <= x <= max_x and 0 <= y <= max_y):
                    continue

                # Every circle in a group shares palette_index/color_index, so
                # the interpolated colour only needs looking up once per group.
                if circle['color_index'] != group.circles[0]['color_index']:
                    circle_color = self.colors.getColor(
                        group.palette_index, circle['color_index'],
                        group.color_transition)
                else:
                    circle_color = color

                size = self.calculate_circle_size(
                    circle['motion'].radius,
                    circle['base_size'],
                    circle['size_variation']
                )
                self._blit_sprite(screen, x, y, size, circle_color, 255)
