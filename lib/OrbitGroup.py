import random
import math

from lib.SpingleColors import SpingleColors
from lib.PolarMotion import PolarMotion

class OrbitGroup:
    """
    Manages a group of orbiting circles with improved stability and randomization.
    """
    
    # Configuration constants
    MIN_SIZE_VARIATION = 0.8
    MAX_SIZE_VARIATION = 1.2
    MIN_VELOCITY_VARIATION = 0.5
    MAX_VELOCITY_VARIATION = 10.0
    MIN_ACCELERATION_VARIATION = -1.0
    MAX_ACCELERATION_VARIATION = 1.0
    VISIBILITY_MARGIN = 1.3  # How far off screen before marking as inactive
    
    def __init__(self, min_circles, max_circles, radius, base_size, 
                 radial_velocity, angular_velocity,
                 radial_acceleration, angular_acceleration,  
                 is_mouse_group=False):
        """
        Initialize orbit group with parameter validation.
        
        Args:
            min_circles (int): Minimum number of circles
            max_circles (int): Maximum number of circles
            radius (float): Initial radius from center
            base_size (float): Base circle size
            radial_velocity (float): Initial radial velocity
            angular_velocity (float): Initial angular velocity
            radial_acceleration (float): Initial radial acceleration
            angular_acceleration (float): Initial angular acceleration
            is_mouse_group (bool): Whether this group is controlled by mouse
        """
        # Validate parameters
        min_circles, max_circles, radius, base_size = self.validate_parameters(
            min_circles, max_circles, radius, base_size)
        
        # Set time_offset to 0 for mouse groups to prevent initial variations
        self.is_mouse_group = is_mouse_group
        self.time_offset = 0 if is_mouse_group else random.uniform(0, 10)
        
        self.radius = radius
        self.active = True
        
        # Initialize colors
        self.colors = SpingleColors()
        self.palette_index = random.randint(0, self.colors.numPatterns() - 1)
        self.color_transition = 0
        
        self.creation_time = 0
        
        # Generate variations with improved distribution
        self.generate_variations()
        
        # Create circles
        num_circles = self.get_validated_circle_count(min_circles, max_circles)
        self.create_circles(num_circles, radius, base_size,
                          radial_velocity, angular_velocity,
                          radial_acceleration, angular_acceleration)

    def validate_parameters(self, min_circles, max_circles, radius, base_size):
        """Clamp input parameters into a usable range.

        Returns the corrected values -- the caller must use them.  This
        previously reassigned its locals and returned None, so it had no effect.
        """
        if min_circles < 1:
            min_circles = 1
        if max_circles < min_circles:
            max_circles = min_circles
        if radius < 0:
            radius = 1
        if base_size <= 0:
            base_size = 1
        return min_circles, max_circles, radius, base_size

    def get_validated_circle_count(self, min_circles, max_circles):
        """Get validated number of circles with bounds checking."""
        min_circles = max(1, min_circles)
        max_circles = max(min_circles, max_circles)
        return random.randint(min_circles, max_circles)

    def generate_variations(self):
        """Generate motion variations using improved distribution."""
        # Use triangular distribution for more natural variation
        def triangular_variation(min_val, max_val):
            mode = (min_val + max_val) / 2
            return random.triangular(min_val, max_val, mode)
        
        self.vr_variation = triangular_variation(
            self.MIN_VELOCITY_VARIATION, 
            self.MAX_VELOCITY_VARIATION
        )
        
        self.vt_variation = triangular_variation(
            self.MIN_VELOCITY_VARIATION, 
            self.MAX_VELOCITY_VARIATION
        )
        
        direction = random.randint(-1,1)
        if direction == 0: 
            direction = 1
        self.vt_variation = self.vt_variation if self.is_mouse_group else self.vt_variation*direction
        
        self.ar_variation = triangular_variation(
            self.MIN_ACCELERATION_VARIATION, 
            self.MAX_ACCELERATION_VARIATION
        )
        self.at_variation = triangular_variation(
            self.MIN_ACCELERATION_VARIATION, 
            self.MAX_ACCELERATION_VARIATION
        )
        
        if self.is_mouse_group:
            self.vr_variation = 1
            self.vt_variation = 1
            # self.ar_variation = 1
            # self.at_variation = 1
            
        # Use beta distribution for size variation (tends toward middle values)
        self.size_variation = (random.betavariate(2, 2) * 
                                (self.MAX_SIZE_VARIATION - self.MIN_SIZE_VARIATION) + 
                                self.MIN_SIZE_VARIATION)

    def create_circles(self, num_circles, radius, base_size, 
                      radial_velocity=0, angular_velocity=0,
                      radial_acceleration=0, angular_acceleration=0):
        """Create circles with improved parameter handling and variation."""
        self.circles = []
        angle_step = 2 * math.pi / num_circles
        
        for i in range(num_circles):
            # Create motion with validated parameters
            motion = PolarMotion(
                radius=radius,
                theta=angle_step * i,
                radial_velocity=0 if self.is_mouse_group else 
                                radial_velocity * self.vr_variation,
                angular_velocity=0 if self.is_mouse_group else 
                                 angular_velocity * self.vt_variation,
                radial_acceleration=0 if self.is_mouse_group else 
                                    radial_acceleration * self.ar_variation,
                angular_acceleration=0 if self.is_mouse_group else 
                                     angular_acceleration * self.at_variation
            )
            
            # Create circle with validated parameters.  Trail points are no
            # longer stored per circle -- they are stamped straight into the
            # renderer's accumulation surface, so only the last stamped position
            # is needed (for trail point spacing).
            circle = {
                'motion': motion,
                'color_index': 0,
                'time_offset': 0 if self.is_mouse_group else self.time_offset,
                'last_trail_pos': None,
                'size_variation': self.size_variation,
                'base_size': base_size,
                'active': True
            }
            self.circles.append(circle)
    
    def cleanup_inactive_circles(self, screen_size):
        """Remove circles that are far outside the visible area."""
        screen_diagonal = math.sqrt(screen_size[0]**2 + screen_size[1]**2)
        visibility_threshold = screen_diagonal * self.VISIBILITY_MARGIN
        
        # Filter out inactive circles
        active_circles = [
            circle for circle in self.circles
            if math.fabs(circle['motion'].radius) <= visibility_threshold
        ]

        self.circles = active_circles
        # Update group active status
        self.active = len(self.circles) > 0
    
    def update_circle_size(self, new_size):
        """Update circle sizes with validation."""
        if new_size <= 0:
            return
        
        for circle in self.circles:
            circle['base_size'] = new_size
            
    def update_circle_acceleration(self, radial, angular):
        """Update accelerations with proper scaling."""
        for circle in self.circles:
            if not self.is_mouse_group:
                circle['motion'].radial_acceleration = radial * self.ar_variation
                circle['motion'].angular_acceleration = angular * self.at_variation
    
    def update_circle_positions(self, dt):
        """Update positions with time-based variations."""
        for circle in self.circles:
            # Update motion
            circle['motion'].update(dt)
            
            # Update time offset for variation calculations
            if not self.is_mouse_group:
                circle['time_offset'] += dt
    
    def handle_mouse_release(self, mouse_pos, velocity, screen_center):
        """Handle mouse release with improved velocity calculations."""
        if not mouse_pos or not velocity:
            return
            
        for circle in self.circles:
            circle['motion'].set_velocity_from_release(
                velocity,
                screen_center,
                mouse_pos
            )

    def is_circle_visible(self, screen_size):
        """Check visibility with improved boundary handling."""
        screen_diagonal = max(screen_size[0], screen_size[1])
        visible_radius = screen_diagonal * self.VISIBILITY_MARGIN
        
        if len(self.circles) == 0:
            return False
            
        return math.fabs(self.circles[0]['motion'].radius) <= visible_radius
    
    def get_circle_cartesian_pos(self, circle, screen_center):
        """Get circle position with validation."""
        if not circle or not screen_center:
            return (0, 0)
            
        return circle['motion'].to_cartesian(
            origin_x=screen_center[0],
            origin_y=screen_center[1]
        )
        
    def set_group_position(self, pos, screen_center):
        """Set group position with proper validation and calculations."""
        if not pos or not screen_center:
            return
            
        # Calculate relative position from center
        rel_x = pos[0] - screen_center[0]
        rel_y = pos[1] - screen_center[1]
        
        # Calculate base radius and angle
        base_radius = math.sqrt(rel_x**2 + rel_y**2)
        base_angle = math.atan2(rel_y, rel_x)
        
        # Update each circle's position
        angle_step = 2 * math.pi / len(self.circles)
        for i, circle in enumerate(self.circles):
            circle['motion'].radius = base_radius
            circle['motion'].theta = base_angle + (angle_step * i)
            # Reset velocities and accelerations
            circle['motion'].radial_velocity = 0
            circle['motion'].angular_velocity = 0
            circle['motion'].radial_acceleration = 0
            circle['motion'].angular_acceleration = 0