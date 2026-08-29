"""Kivy renderer for the Springle particle system.

This mirrors the pygame renderer in lib/SpringleCircle.py.  A trail point is
immutable once created -- only its alpha decays -- so points are stamped once
into a persistent Fbo which is then faded in place, rather than being re-emitted
as canvas instructions every frame.

The previous implementation created one Ellipse instruction per trail point per
frame and never cleared the canvas, so instructions accumulated without bound
(~3,000 after one second, ~180,000 after a minute) and every one of them was
re-rendered forever.  It also uploaded a fresh GPU texture per
(size, colour, alpha) combination.  Both are gone: there is now one gradient
texture in total, scaled by the GPU and tinted by the current Color, and the
per-frame instruction count is proportional to new points, not live points.
"""

import math

from kivy.graphics import (Callback, ClearBuffers, ClearColor, Color, Fbo,
                           Rectangle)
from kivy.graphics.opengl import (GL_FUNC_ADD, GL_FUNC_REVERSE_SUBTRACT,
                                  GL_ONE, GL_ONE_MINUS_SRC_ALPHA,
                                  GL_SRC_ALPHA, GL_ZERO,
                                  glBlendEquationSeparate, glBlendFuncSeparate)
from kivy.graphics.texture import Texture

from lib.SpingleColors import SpingleColors
from lib.MouseControlSystem import MouseControlSystem
from lib.SpringleParams import SpringleParams
from lib.OrbitGroup import OrbitGroup


class GradientTexture:
    """A single white radial-gradient texture, reused at every size and colour.

    Kivy's default shader multiplies the texture by the active Color, and a
    Rectangle scales its texture on the GPU for free.  So one mask covers every
    (size, colour, alpha) combination the simulation can ask for -- the old
    per-combination texture cache is unnecessary.

    Textures are keyed on quantised gradient sharpness only, so this holds a
    handful of entries at most.
    """

    RESOLUTION = 128
    # Match lib/SpringleCircle.py's GradientCache so both renderers agree.
    SHADE_FALLOFF = 0.5     # brightness reduction toward the sprite centre
    ALPHA_FALLOFF = 0.3     # alpha reduction toward the sprite centre

    def __init__(self):
        self._textures = {}

    def get(self, sharpness):
        key = round(float(sharpness) * 10) / 10
        texture = self._textures.get(key)
        if texture is None:
            texture = self._build(key)
            self._textures[key] = texture
        return texture

    def _build(self, sharpness):
        """Build the mask, matching the pygame renderer's gradient profile.

        The pygame version draws concentric circles from the rim inward, dimming
        RGB by SHADE_FALLOFF and alpha by ALPHA_FALLOFF as it goes -- a solid
        disc with a shaded core and a bright rim, not a soft blob.  `sharpness`
        is the exponent on that ramp: 1.0 reproduces pygame exactly, higher
        values pull the dark core tighter to the centre.
        """
        n = self.RESOLUTION
        half = (n - 1) / 2.0
        sharpness = max(0.05, sharpness)
        # Antialias the rim over roughly one and a half texels.
        edge_width = 1.5 / half
        buf = bytearray(n * n * 4)

        i = 0
        for y in range(n):
            dy = (y - half) / half
            dy2 = dy * dy
            for x in range(n):
                dx = (x - half) / half
                distance = math.sqrt(dx * dx + dy2)
                if distance >= 1.0:
                    i += 4
                    continue

                # 0 at the rim, 1 at the centre -- the pygame gradient's factor.
                inner = (1.0 - distance) ** sharpness
                shade = 1.0 - inner * self.SHADE_FALLOFF
                alpha = 1.0 - inner * self.ALPHA_FALLOFF

                if distance > 1.0 - edge_width:
                    alpha *= (1.0 - distance) / edge_width

                value = int(255 * shade)
                buf[i] = value
                buf[i + 1] = value
                buf[i + 2] = value
                buf[i + 3] = int(255 * alpha)
                i += 4

        texture = Texture.create(size=(n, n), colorfmt='rgba')
        texture.blit_buffer(bytes(buf), colorfmt='rgba', bufferfmt='ubyte')
        texture.min_filter = 'linear'
        texture.mag_filter = 'linear'
        return texture

    def __len__(self):
        return len(self._textures)


class KivySpingleCircle:
    def __init__(self, min_circles, max_circles,
                 radial_velocity, angular_velocity,
                 radial_acceleration, angular_acceleration,
                 base_size, WIDTH, HEIGHT):

        # Window dimensions
        self.WIDTH = WIDTH
        self.HEIGHT = HEIGHT
        self.center = (WIDTH / 2, HEIGHT / 2)
        self.screen_diagonal = math.sqrt(WIDTH ** 2 + HEIGHT ** 2)

        # Initialize with default parameters
        self.params = SpringleParams.from_defaults()

        # System parameters
        self.color_transition_speed = 0.2
        self.spawn_cooldown_start = 4.0
        self.spawn_cooldown_current = self.spawn_cooldown_start
        self.fade_duration = 10.0
        self.max_alpha = 255
        self.gradient_sharpness = self.params.gradient_sharpness
        self.simulation_time = 0.0
        self.max_groups = 7

        # Initialize systems
        self.colors = SpingleColors()
        self.mouse_control = MouseControlSystem()
        self.mouse_control.set_screen_center(self.center)

        self.gradient = GradientTexture()

        # Persistent trail accumulation buffer.
        self.fbo = Fbo(size=(max(1, int(WIDTH)), max(1, int(HEIGHT))))
        self._clear_fbo()
        # The per-frame fade step is normally fractional; carrying the remainder
        # keeps the average decay rate right instead of stalling at zero or
        # rounding up to a step that fades far too fast.
        self._fade_debt = 0.0
        self._pending_clear = False

        # Groups
        self._next_group_id = 0
        self.groups = []
        self.create_new_group(
            min_circles, max_circles, 0, base_size,
            radial_velocity, angular_velocity,
            radial_acceleration, angular_acceleration, False)
        self.groups[0].creation_time = 0.0

    # ------------------------------------------------------------------
    # Fbo management
    # ------------------------------------------------------------------

    @property
    def texture(self):
        """The accumulated trail texture, for the widget to display."""
        return self.fbo.texture

    def _clear_fbo(self):
        with self.fbo:
            ClearColor(0, 0, 0, 0)
            ClearBuffers()
        self.fbo.draw()
        self.fbo.clear()

    @staticmethod
    def _enable_alpha_subtract(*args):
        # RGB: dst = 0*src + 1*dst  (colours untouched)
        # A:   dst = 1*dst - 1*src  (alpha decays, reaching exactly zero)
        glBlendEquationSeparate(GL_FUNC_ADD, GL_FUNC_REVERSE_SUBTRACT)
        glBlendFuncSeparate(GL_ZERO, GL_ONE, GL_ONE, GL_ONE)

    @staticmethod
    def _restore_blend(*args):
        # Kivy's own default, verified against glGetIntegerv at runtime: standard
        # alpha blending for RGB, additive accumulation for the alpha channel.
        # Restoring SRC_ALPHA/ONE_MINUS_SRC_ALPHA for alpha instead would make
        # overlapping trail points come out less opaque than they should be.
        glBlendEquationSeparate(GL_FUNC_ADD, GL_FUNC_ADD)
        glBlendFuncSeparate(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA,
                            GL_ONE, GL_ONE)

    def resize(self, width, height):
        """Resize the accumulation buffer, keeping trails centred."""
        width = max(1, int(width))
        height = max(1, int(height))
        if (width, height) == tuple(self.fbo.size):
            self.WIDTH, self.HEIGHT = width, height
            self.center = (width / 2, height / 2)
            self.mouse_control.set_screen_center(self.center)
            return

        self.WIDTH = width
        self.HEIGHT = height
        self.center = (width / 2, height / 2)
        self.screen_diagonal = math.sqrt(width ** 2 + height ** 2)
        self.mouse_control.set_screen_center(self.center)

        self.fbo.size = (width, height)
        self._clear_fbo()
        self._fade_debt = 0.0

    def clear_trails(self):
        """Erase every trail point on the next render pass."""
        self._pending_clear = True
        for group in self.groups:
            for circle in group.circles:
                circle['last_trail_pos'] = None

    # ------------------------------------------------------------------
    # Group management
    # ------------------------------------------------------------------

    def create_new_group(self, min_circles, max_circles, radius, base_size,
                         radial_velocity, angular_velocity,
                         radial_acceleration, angular_acceleration,
                         is_mouse_group=False):
        """Create a new group, append it, and return it.

        This is the single place groups get added to self.groups.  Callers must
        not append the result again -- doing so used to put every group in the
        list twice, so each was simulated twice per frame.
        """
        new_group = OrbitGroup(
            renderer=self,
            group_id=self._next_group_id,
            min_circles=min_circles,
            max_circles=max_circles,
            radius=radius,
            base_size=base_size,
            radial_velocity=radial_velocity,
            angular_velocity=angular_velocity,
            radial_acceleration=radial_acceleration,
            angular_acceleration=angular_acceleration,
            is_mouse_group=is_mouse_group
        )
        self._next_group_id += 1
        new_group.center = self.center
        new_group.creation_time = self.simulation_time
        self.groups.append(new_group)
        return new_group

    def create_new_group_wparams(self, params):
        return self.create_new_group(
            params.min_circles,
            params.max_circles,
            0,
            params.base_size,
            params.radial_velocity,
            params.angular_velocity,
            params.radial_acceleration,
            params.angular_acceleration,
            False
        )

    def clear_groups(self):
        """Clear all groups and associated resources."""
        self.groups.clear()
        self.clear_trails()

    def set_max_groups(self, value):
        """Set the maximum number of allowed groups."""
        self.max_groups = int(value)
        self._trim_to_max_groups()

    def _trim_to_max_groups(self):
        active = [g for g in self.groups if g.active]
        while len(active) > self.max_groups:
            oldest = min(active, key=lambda g: g.creation_time)
            self.groups.remove(oldest)
            active.remove(oldest)

    # ------------------------------------------------------------------
    # Simulation
    # ------------------------------------------------------------------

    def kivy_circle_update(self, dt, params):
        """Advance the simulation and stamp this frame's trail points."""
        self.simulation_time += dt

        self.fade_duration = params.fade_duration
        self.max_alpha = params.max_alpha
        self.gradient_sharpness = params.gradient_sharpness

        # Everything that touches the Fbo happens in one bind/draw/clear cycle.
        with self.fbo:
            if self._pending_clear:
                ClearColor(0, 0, 0, 0)
                ClearBuffers()
                self._pending_clear = False
                self._fade_debt = 0.0
            else:
                self._emit_fade(dt)

            active_groups = self.group_update(dt, params)
            self.update_mouse(dt, params)
            self.update_group_spawn(dt, params, active_groups)

        self.fbo.draw()
        # Drop the instructions now that they have been rendered into the
        # texture.  Without this they accumulate forever -- the original bug.
        self.fbo.clear()

        if len(self.groups) > self.max_groups:
            self._trim_to_max_groups()

    def _emit_fade(self, dt):
        """Queue one frame's worth of alpha decay over the whole buffer."""
        if self.fade_duration <= 0:
            ClearColor(0, 0, 0, 0)
            ClearBuffers()
            self._fade_debt = 0.0
            return

        self._fade_debt += self.max_alpha * dt / self.fade_duration
        step = int(self._fade_debt)
        if step <= 0:
            return
        self._fade_debt -= step

        Callback(self._enable_alpha_subtract, reset_context=False)
        Color(0, 0, 0, min(255, step) / 255.0)
        Rectangle(pos=(0, 0), size=self.fbo.size)
        Callback(self._restore_blend, reset_context=False)

    def stamp_trail_point(self, x, y, color, size):
        """Draw one trail point into the accumulation buffer.

        Called from OrbitGroup during update, inside the Fbo context opened by
        kivy_circle_update.
        """
        alpha = self.max_alpha / 255.0
        Color(color[0] / 255.0, color[1] / 255.0, color[2] / 255.0, alpha)
        Rectangle(texture=self.gradient.get(self.gradient_sharpness),
                  pos=(x - size, y - size),
                  size=(size * 2, size * 2))

    def draw_live_circles(self, canvas):
        """Emit the live circles on top of the trail texture.

        Only the circles currently on screen are drawn -- a few dozen
        instructions, rebuilt each frame by the widget.
        """
        max_x = self.WIDTH * 1.2
        max_y = self.HEIGHT * 1.2
        texture = self.gradient.get(self.gradient_sharpness)

        with canvas:
            for group in self.groups:
                if not group.active or not group.circles:
                    continue

                color = self.colors.getColor(
                    group.palette_index,
                    group.circles[0]['color_index'],
                    group.color_transition
                )
                size = group.calculate_circle_size(group.circles[0])

                for circle in group.circles:
                    x, y = group.get_circle_cartesian_pos(circle, self.center)
                    if not (-size <= x <= max_x and -size <= y <= max_y):
                        continue
                    if circle['color_index'] != group.circles[0]['color_index']:
                        point_color = self.colors.getColor(
                            group.palette_index, circle['color_index'],
                            group.color_transition)
                    else:
                        point_color = color
                    Color(point_color[0] / 255.0, point_color[1] / 255.0,
                          point_color[2] / 255.0, 1.0)
                    Rectangle(texture=texture,
                              pos=(x - size, y - size),
                              size=(size * 2, size * 2))

    def group_update(self, dt, params):
        active_groups = 0
        surviving = []

        for group in self.groups:
            group.active = group.is_circle_visible((self.WIDTH, self.HEIGHT))
            if not group.active:
                # Trails already stamped into the buffer keep fading on their
                # own, so a group leaving the screen just gets dropped.
                continue

            surviving.append(group)
            active_groups += 1

            if (group.radial_acceleration != params.radial_acceleration or
                    group.angular_acceleration != params.angular_acceleration):
                group.update_circle_acceleration(
                    params.radial_acceleration,
                    params.angular_acceleration
                )

            if group.base_size != params.base_size:
                group.update_circle_size(params.base_size)

            group.color_transition += dt * params.color_transition_speed
            if group.color_transition >= 1:
                group.color_transition = 0
                group.palette_index = (group.palette_index + 1) % self.colors.numPatterns()

            group.center = self.center
            group.group_update(dt, self.simulation_time, params.space_factor, self.center)

        # Rebuilding the list avoids the index skipping caused by popping from
        # self.groups while enumerating it.
        self.groups = surviving
        return active_groups

    def update_mouse(self, dt, params):
        if params.mouse_button_pressed and params.mouse_pos:
            self._handle_mouse_input(params.mouse_pos, dt)
        elif self.mouse_control.is_dragging:
            velocity = self.mouse_control.end_drag()
            if self.groups:
                latest_group = self.groups[-1]
                latest_group.handle_mouse_release(params.mouse_pos, velocity, self.center)

    def _handle_mouse_input(self, mouse_pos, dt):
        if not self.mouse_control.is_dragging:
            self.mouse_control.start_drag(mouse_pos)
            new_group = self.create_new_group(
                self.params.min_circles,
                self.params.max_circles,
                0,
                self.params.base_size,
                0, 0, 0, 0,
                True
            )
            new_group.set_group_position(mouse_pos, self.center)
        else:
            self.mouse_control.update_drag(mouse_pos, dt)
            if self.groups:
                self.groups[-1].set_group_position(mouse_pos, self.center)

    def update_group_spawn(self, dt, params, active_groups):
        # The countdown runs unconditionally.  Guarding it with
        # `if spawn_cooldown_current >= 0` meant that if auto_generate was off
        # when the timer crossed zero, the timer stayed negative and auto-spawn
        # never resumed after it was switched back on.
        self.spawn_cooldown_current -= dt
        if self.spawn_cooldown_current > 0:
            return

        self.spawn_cooldown_current = self.spawn_cooldown_start
        if params.auto_generate and active_groups < params.max_groups:
            self.create_new_group_wparams(params)
