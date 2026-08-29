"""
Springle - Interactive Particle Animation System
Developed with assistance from Claude AI (Anthropic)
Copyright (c) 2024 Jason Stumfoll
"""

import pygame
import pygame_gui
from datetime import datetime
import os

from lib.BackgroundColorManager import BackgroundColorManager
from lib.SpringleCircle import  SpringleCircle
from lib.FPSCounter import FPSCounter
from lib.SpringleParams import SpringleParams
from lib.OrbitGroup import OrbitGroup

class Springle:
    # Default parameter values
    DEFAULT_VALUES = {
        'min_circles': 4,
        'max_circles': 12,
        'angular_acceleration': 0.5,
        'radial_acceleration': 3,
        'starting_angular_velocity': 1.0,
        'starting_radial_velocity': 25,
        'base_size': 20,
        'fade_duration': 5.0,
        'max_alpha': 200,
        'trail_spacing': 0.5,
        'color_transition_speed': 0.2,
        'max_groups': 10,
        'spawn_cooldown': 2.5
    }

    # Fraction-per-second at which the options panel slides toward its target,
    # and a floor in pixels/second so the tail of the ease does not crawl.
    PANEL_SLIDE_SPEED = 12.0
    PANEL_MIN_SLIDE_SPEED = 240.0

    def __init__(self, width=1080, height=1080):
        """Initialize the Springle application."""
        self.width = width
        self.height = height
        self.running = True
        self.paused = False
        self.auto_generate_groups = True
        self.show_options = False  # Track options menu visibility
        
        # Store game variables
        self.settings = self.DEFAULT_VALUES.copy()
        
        # Initialize Pygame
        pygame.init()

        # Platform detection
        self.is_android = 'ANDROID_ARGUMENT' in os.environ
        
        # Set up display
        if self.is_android:
            # Android specific display setup
            self.width = pygame.display.Info().current_w
            self.height = pygame.display.Info().current_h
            self.screen = pygame.display.set_mode((self.width, self.height), pygame.FULLSCREEN)
        else:
            self.screen = pygame.display.set_mode((width, height), pygame.SCALED | pygame.RESIZABLE)
        
        pygame.display.set_caption("Springle")
        
        # Initialize UI
        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        theme_path = os.path.join(self.base_dir, 'data', 'themes', 'theme.json')
        # Use full screen size for manager
        self.manager = pygame_gui.UIManager((self.width, self.height), theme_path)
        
        # Create options panel (hidden initially)
        self.create_options_panel()
        
        # Initialize game components
        self.fps_counter = FPSCounter()
        self.circle_system = SpringleCircle(
            self.settings['min_circles'],
            self.settings['max_circles'],
            self.settings['starting_radial_velocity'],
            self.settings['starting_angular_velocity'],
            self.settings['angular_acceleration'],
            self.settings['radial_acceleration'],
            self.settings['base_size'],
            width, height
        )
        
        # Update circle system's color transition speed from default values
        self.circle_system.color_transition_speed = self.settings['color_transition_speed']
        self.circle_system.spawn_cooldown_start = self.settings['spawn_cooldown']
        self.circle_system.spawn_cooldown_current = self.settings['spawn_cooldown']
        self.circle_system.set_max_groups(self.settings['max_groups'])
        
        # Game state
        self.mouse_button_pressed = False
        self.clock = pygame.time.Clock()
        # Options panel slide state; target is None when the panel is at rest.
        self._panel_target_x = None
        self._panel_x = float(self.options_panel.rect.x)
        
        # Create fonts
        if not hasattr(pygame, 'mouse_pos_font'):
            pygame.mouse_pos_font = pygame.font.Font(None, 24)
        self.screenshot_font = pygame.font.Font(None, 20)
            
    def create_options_panel(self):
        """Create the collapsible options panel."""
        panel_width = 300
        panel_height = self.height
        
        # Calculate centered position within panel
        control_width = 260  # Width of controls
        left_margin = (panel_width - control_width) // 2
        
        # Create main options panel
        self.options_panel = pygame_gui.elements.UIPanel(
            relative_rect=pygame.Rect(-panel_width, 0, panel_width, panel_height),
            manager=self.manager
        )
        
        # Add title to panel
        pygame_gui.elements.UILabel(
            relative_rect=pygame.Rect(10, 5, panel_width-20, 20),
            text='Options Menu (Press O to toggle)',
            manager=self.manager,
            container=self.options_panel
        )
        
        # Create all controls directly in the panel
        self.create_controls(left_margin, control_width)
        
        # Create status bar at bottom
        self.group_counter = pygame_gui.elements.UILabel(
            relative_rect=pygame.Rect(10, panel_height-40, panel_width-20, 30),
            text='Active Groups: 0 / 0',
            manager=self.manager,
            container=self.options_panel
        )
        
        # Hide panel initially
        self.options_panel.hide()

    def create_controls(self, left_margin, control_width):
        """Create all sliders and buttons within the options container."""
        self.sliders = {}
        self.buttons = {}
        
        # Y position tracker for positioning elements
        y_pos = 35  # Start after title
        
        # Create sliders with more compact spacing
        slider_configs = [
            ('min_circles', 'Min Circles per Group', (1, 20)),
            ('max_circles', 'Max Circles per Group', (1, 20)),
            ('angular_acceleration', 'Angular Acceleration', (-200, 200)),
            ('radial_acceleration', 'Radial Acceleration', (-200, 200)),
            ('starting_angular_velocity', 'Starting Rotation Speed', (-1000, 1000)),
            ('starting_radial_velocity', 'Starting Radial Speed', (-1000, 1000)),
            ('base_size', 'Base Circle Size', (2, 100)),
            ('fade_duration', 'Fade Duration (seconds)', (1.0, 30.0)),
            ('max_alpha', 'Max Trail Alpha', (0, 255)),
            ('trail_spacing', 'Trail Point Spacing', (0.0, 1.0), 0.05),
            ('color_transition_speed', 'Color Transition Speed', (0.0, 1.0), 0.05),
            ('max_groups', 'Maximum Groups', (1, 20)),
            ('spawn_cooldown', 'Spawn Cooldown (seconds)', (0.5, 10.0), 0.5)
        ]
        
        # Create sliders with adjusted spacing
        for config in slider_configs:
            name, label, value_range = config[:3]
            click_increment = config[3] if len(config) > 3 else 1
            
            # Add label with increased height
            pygame_gui.elements.UILabel(
                relative_rect=pygame.Rect(left_margin, y_pos, control_width, 20),  # Increased from 15 to 20
                text=label,
                manager=self.manager,
                container=self.options_panel
            )
            y_pos += 22  # Increased from 18 to 22 to accommodate larger label height
            
            # Add slider
            self.sliders[name] = pygame_gui.elements.UIHorizontalSlider(
                relative_rect=pygame.Rect(left_margin, y_pos, control_width, 20),
                start_value=self.settings[name],
                value_range=value_range,
                click_increment=click_increment,
                manager=self.manager,
                container=self.options_panel
            )
            y_pos += 28  # Increased from 25 to 28 for better spacing
        
        # Add spacing before buttons
        y_pos += 10  # Increased from 5 to 10
        
        # Create buttons with adjusted spacing
        button_configs = [
            ('clear_trails', 'Clear Trails'),
            ('new_group', 'Create New Group'),
            ('clear_groups', 'Clear All Groups'),
            ('reset', 'Reset All Settings'),
            ('pause', 'Pause'),
            ('toggle_auto_generate', 'Toggle Auto Generation')
        ]
        
        # Create buttons with adjusted height
        for name, text in button_configs:
            self.buttons[name] = pygame_gui.elements.UIButton(
                relative_rect=pygame.Rect(left_margin, y_pos, control_width, 30),  # Increased from 25 to 30
                text=text,
                manager=self.manager,
                container=self.options_panel
            )
            y_pos += 35  # Increased from 28 to 35 for better button spacing
            
        # Add spacing before background color selector
        y_pos += 10

        # Add label for background color
        pygame_gui.elements.UILabel(
            relative_rect=pygame.Rect(left_margin, y_pos, control_width, 20),
            text='Background Color',
            manager=self.manager,
            container=self.options_panel
        )
        y_pos += 22

        # Create background color manager
        self.bg_color_manager = BackgroundColorManager(
            self.manager, 
            self.options_panel,
            left_margin, 
            control_width
        )

        # Update the positions of the color controls
        self.bg_color_manager.color_display.set_relative_position((left_margin, y_pos))
        self.bg_color_manager.color_button.set_relative_position((left_margin + control_width - 90, y_pos))

        # Increase y_pos for any controls that might come after
        y_pos += 35

        # Make sure the panel is tall enough to show all controls
        panel_height = y_pos + 50  # Add some padding at the bottom
        self.options_panel.set_dimensions((self.options_panel.rect.width, max(panel_height, self.height)))
                
    def toggle_options_menu(self):
        """Toggle the visibility of the options menu.

        The slide is driven from the main loop by `_animate_options_panel`.  It
        used to run as a blocking loop that called self.draw() eleven times,
        which froze the app for the duration of eleven frames every time the
        menu was opened.
        """
        self.show_options = not self.show_options

        # Track the slide position as a float.  rect.x is an integer, so reading
        # the position back each frame would stall the animation once the
        # remaining distance shrank below 1/PANEL_SLIDE_SPEED pixels.
        self._panel_x = float(self.options_panel.rect.x)

        if self.show_options:
            self.options_panel.show()
            self._panel_target_x = 0.0
        else:
            self._panel_target_x = float(-self.options_panel.rect.width)

    def _animate_options_panel(self, time_delta):
        """Advance the options panel slide by one frame."""
        if self._panel_target_x is None:
            return

        distance = self._panel_target_x - self._panel_x

        # Ease toward the target, framerate independent, with a floor on the
        # step so the tail of the animation cannot crawl.
        step = distance * min(1.0, time_delta * self.PANEL_SLIDE_SPEED)
        min_step = self.PANEL_MIN_SLIDE_SPEED * time_delta
        if abs(step) < min_step:
            step = min_step if distance > 0 else -min_step

        if abs(distance) <= abs(step):
            self._panel_x = self._panel_target_x
            self._panel_target_x = None
            if not self.show_options:
                self.options_panel.hide()
        else:
            self._panel_x += step

        self.options_panel.set_position(pygame.Vector2(self._panel_x, 0))

    def handle_events(self):
        """Process all game events."""
        events = pygame.event.get()
        
        # Check for UI element interactions first
        ui_hover = False
        for event in events:
            if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                # Check if mouse is over any UI element
                ui_hover = self.manager.get_hovering_any_element()
                break
        
        for event in events:
            if event.type == pygame.QUIT:
                self.running = False

            elif event.type == pygame.VIDEORESIZE:
                self.handle_resize(event.w, event.h)

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_s:
                    self.take_screenshot()
                elif event.key == pygame.K_SPACE:
                    self.toggle_pause()
                elif event.key == pygame.K_o:
                    self.toggle_options_menu()
                elif event.key == pygame.K_c:  # Add new keyboard command
                    self.clear_groups()
                elif event.key == pygame.K_AC_BACK: # Android Back Button
                    if self.show_options:
                        self.toggle_options_menu()
                    else:
                        self.toggle_options_menu() # Or self.running = False if you want to exit
            
            # Handle mouse events if not over UI
            if not ui_hover:
                if event.type == pygame.MOUSEBUTTONDOWN:
                    if event.button == 1:  # Left mouse button
                        self.mouse_button_pressed = True
                elif event.type == pygame.MOUSEBUTTONUP:
                    if event.button == 1:  # Left mouse button
                        self.mouse_button_pressed = False
            
            # Always process UI events
            self.handle_ui_event(event)
            self.manager.process_events(event)
        
    def handle_resize(self, width, height):
        """Propagate a window resize to the UI and the particle system.

        Without this the centre of rotation, the visibility bounds and the UI
        layout all kept their startup values, which left groups orbiting an
        off-screen centre after any resize.
        """
        if width <= 0 or height <= 0:
            return

        self.width = width
        self.height = height

        self.manager.set_window_resolution((width, height))
        self.circle_system.resize(width, height)

        # Keep the options panel full height and off-screen if it is hidden.
        panel_width = self.options_panel.rect.width
        self.options_panel.set_dimensions((panel_width, height))
        if not self.show_options and self._panel_target_x is None:
            self.options_panel.set_position(pygame.Vector2(-panel_width, 0))
        self.group_counter.set_relative_position((10, height - 40))

    def handle_ui_event(self, event):
        """Handle UI-specific events."""
        if event.type == pygame_gui.UI_HORIZONTAL_SLIDER_MOVED:
            for name, slider in self.sliders.items():
                if event.ui_element == slider:
                    value = event.value
                    self.settings[name] = value
                    # Update circle system parameters immediately
                    if name == 'color_transition_speed':
                        self.circle_system.color_transition_speed = value
                    elif name == 'max_groups':
                        self.circle_system.set_max_groups(value)
                    elif name == 'base_size':
                        for group in self.circle_system.groups:
                            group.update_circle_size(value)
                    elif name == 'angular_acceleration':
                        for group in self.circle_system.groups:
                            group.update_circle_acceleration(
                                group.circles[0]['motion'].radial_acceleration, 
                                value
                            )
                    elif name == 'radial_acceleration':
                        for group in self.circle_system.groups:
                            group.update_circle_acceleration(
                                value,
                                group.circles[0]['motion'].angular_acceleration
                            )
                    elif name == 'fade_duration':
                        self.circle_system.fade_duration = value
                    elif name == 'spawn_cooldown':
                        self.circle_system.spawn_cooldown_start = value
        
        elif event.type == pygame_gui.UI_BUTTON_PRESSED:
            if event.ui_element == self.buttons['clear_trails']:
                self.clear_trails()
            elif event.ui_element == self.buttons['new_group']:
                self.create_new_group()
            elif event.ui_element == self.buttons['clear_groups']:
                self.clear_groups()
            elif event.ui_element == self.buttons['reset']:
                self.reset_settings()
            elif event.ui_element == self.buttons['pause']:
                self.toggle_pause()
            elif event.ui_element == self.buttons['toggle_auto_generate']:
                self.toggle_auto_generate()
                
        # Handle background color events
        self.bg_color_manager.handle_event(event)

    def toggle_pause(self):
        """Toggle the pause state."""
        self.paused = not self.paused
        # Update pause button text
        self.buttons['pause'].set_text('Resume' if self.paused else 'Pause')

    def toggle_auto_generate(self):
        """Toggle automatic group generation."""
        self.auto_generate_groups = not self.auto_generate_groups
        # Update button text
        self.buttons['toggle_auto_generate'].set_text(
            'Enable Auto Generation' if not self.auto_generate_groups else 'Disable Auto Generation'
        )

    def clear_trails(self):
        """Clear all trail points."""
        self.circle_system.clear_trails()

    def create_new_group(self):
        """Create a new orbit group."""
        new_group = OrbitGroup(
            self.settings['min_circles'],
            self.settings['max_circles'],
            0,
            self.settings['base_size'],
            self.settings['starting_radial_velocity'],
            self.settings['starting_angular_velocity'],
            self.settings['radial_acceleration'],
            self.settings['angular_acceleration'],
            False
        )
        new_group.creation_time = self.circle_system.simulation_time  # Store creation time
        self.circle_system.groups.append(new_group)

    def clear_groups(self):
        """Clear all groups and create a new one."""
        # Replace all groups with new one
        self.circle_system.groups = []
        self.circle_system.clear_trails()
        self.circle_system.spawn_cooldown_current = self.circle_system.spawn_cooldown_start
        self.create_new_group()

    def reset_settings(self):
        """Reset all settings to their default values."""
        # Reset to class default values
        self.settings = self.DEFAULT_VALUES.copy()
        for name, value in self.settings.items():
            if name in self.sliders:
                self.sliders[name].set_current_value(value)
        
        # Update circle system properties that depend on these values
        self.circle_system.color_transition_speed = self.settings['color_transition_speed']
        self.circle_system.spawn_cooldown_start = self.settings['spawn_cooldown']
        self.circle_system.spawn_cooldown_current = self.settings['spawn_cooldown']
        self.circle_system.set_max_groups(self.settings['max_groups'])
        
        # Update button states
        self.buttons['pause'].set_text('Pause')
        self.buttons['toggle_auto_generate'].set_text('Disable Auto Generation')
        
        # Reset states
        self.paused = False
        self.auto_generate_groups = True

    def update(self, time_delta):
        """Update game state."""
        self.manager.update(time_delta)
        self._animate_options_panel(time_delta)

        if not self.paused:
            current_mouse_pos = pygame.mouse.get_pos()

            # Group limits are enforced by SpringleCircle.set_max_groups, which
            # evicts by creation_time.  The loop that used to live here removed
            # the first group in list order instead of the oldest.

            # Update spawn cooldown in circle system
            self.circle_system.spawn_cooldown_start = self.settings['spawn_cooldown']
            
            # Create parameters object with current values
            params = SpringleParams(
                min_circles=self.settings['min_circles'],
                max_circles=self.settings['max_circles'],
                radial_velocity=self.settings['starting_radial_velocity'],
                angular_velocity=self.settings['starting_angular_velocity'],
                radial_acceleration=self.settings['radial_acceleration'],
                angular_acceleration=self.settings['angular_acceleration'],
                base_size=self.settings['base_size'],
                mouse_button_pressed=self.mouse_button_pressed,
                mouse_pos=current_mouse_pos,
                fade_duration=self.settings['fade_duration'],
                space_factor=self.settings['trail_spacing'],
                max_alpha=self.settings['max_alpha'],
                auto_generate=self.auto_generate_groups
            )
        
            # Update circle system with parameter object
            self.circle_system.update(time_delta, params)
            
            # Update group counter
            active_groups = sum(1 for group in self.circle_system.groups if group.active)
            self.group_counter.set_text(
                f'Active Groups: {active_groups} / {self.settings["max_groups"]}'
            )

    def draw(self):
        """Draw the game state."""
        self.screen.fill(self.bg_color_manager.get_color())  # Use selected background color
        
        # Draw circle system
        self.circle_system.draw(self.screen, self.settings['max_alpha'])
        
        # Draw mouse position
        self.draw_mouse_position()
        
        # Draw FPS counter
        self.fps_counter.draw(self.screen)
        
        # Draw instruction texts
        self.draw_instruction_texts()
        
        # Draw pause indicator if paused
        if self.paused:
            self.draw_pause_indicator()
        
        # Draw UI
        self.manager.draw_ui(self.screen)
        
        pygame.display.flip()

    def draw_instruction_texts(self):
        """Draw all instruction texts."""
        texts = [
            ('Press "s" to save screenshot', 'bottomleft', (10, self.height - 10)),
            ('Press "o" to toggle options', 'bottomleft', (10, self.height - 30)),
            ('Press "c" to clear all groups', 'bottomleft', (10, self.height - 50)),
            ('Press "space" to pause', 'bottomleft', (10, self.height - 70)),
        ]
        
        for text, anchor, pos in texts:
            text_surface = self.screenshot_font.render(text, True, (255, 255, 255))
            text_rect = text_surface.get_rect()
            setattr(text_rect, anchor, pos)
            self.screen.blit(text_surface, text_rect)

    def draw_mouse_position(self):
        """Draw the current mouse position."""
        mouse_x, mouse_y = pygame.mouse.get_pos()
        centered_x = mouse_x - (self.width // 2)
        centered_y = (self.height // 2) - mouse_y
        
        mouse_pos_text = f"Mouse: ({centered_x}, {centered_y})"
        text_surface = pygame.mouse_pos_font.render(mouse_pos_text, True, (255, 255, 255))
        text_rect = text_surface.get_rect()
        text_rect.bottomright = (self.width - 10, self.height - 10)
        self.screen.blit(text_surface, text_rect)

    def draw_pause_indicator(self):
        """Draw the pause indicator when game is paused."""
        pause_text = self.screenshot_font.render('PAUSED', True, (255, 255, 255))
        text_rect = pause_text.get_rect()
        text_rect.center = (self.width // 2, 30)
        self.screen.blit(pause_text, text_rect)
        
    def take_screenshot(self):
        """Take a screenshot of the current screen."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"springle_{timestamp}.png"
        
        # Create screenshots directory if it doesn't exist
        screenshot_dir = os.path.join(".", "data", "screenshots")
        try:
            os.makedirs(screenshot_dir, exist_ok=True)
        except OSError as e:
            print(f"Error creating screenshots directory: {e}")
            return
        
        filepath = os.path.join(screenshot_dir, filename)
        pygame.image.save(self.screen, filepath)
        print(f"Screenshot saved: {filepath}")
    
    def run(self):
        """Main game loop."""
        while self.running:
            time_delta = self.clock.tick(60)/1000.0
            
            self.handle_events()
            self.update(time_delta)
            self.draw()
            
            # Update FPS counter
            self.fps_counter.update(time_delta)

def main():
    """Entry point for the application."""
    springle = Springle()
    springle.run()
    pygame.quit()

if __name__ == '__main__':
    main()