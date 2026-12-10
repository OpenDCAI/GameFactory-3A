class_name VerticalJump
extends Resource
## Height-only jump for a planar character controller.
##
## Keeps one [code]height[/code] / [code]velocity[/code] pair instead of adding a
## physics body. Call [method try_jump] on input, [method step] once per frame,
## then place the body at [method world_y]. Planar movement, collision and bounds
## are untouched.
##
## Publish [method is_airborne] to the layers that need it (damage checks, HUD,
## camera) instead of changing them from here.

## Upward speed at takeoff, in world units per second.
@export var takeoff_speed: float = 5.6

## Downward acceleration, in world units per second squared.
@export var gravity: float = 14.0

## Power spent per jump, in whatever budget unit the game already uses.
@export var power_cost: float = 1.2

## A jump is refused at or below this power, so it cannot strand the player.
@export var min_power: float = 2.0

## Height above the ground, never negative after a step.
var height: float = 0.0

## Vertical velocity for the current arc; positive is up.
var velocity: float = 0.0


## True while the body is off the ground. Use it to gate planar hazards that the
## jump is meant to dodge, and to choose the HUD or animation state.
func is_airborne() -> bool:
	return height > 0.0


## Starts a jump when grounded and above [member min_power].
## Returns the remaining power unchanged when the jump is refused.
func try_jump(power: float) -> float:
	if is_airborne() or velocity > 0.0 or power <= min_power:
		return power
	velocity = takeoff_speed
	height = 0.01
	return power - power_cost


## Advances one frame. Returns true only on the landing frame, so the caller can
## play exactly one landing cue.
func step(delta: float) -> bool:
	if height <= 0.0 and velocity <= 0.0:
		height = 0.0
		velocity = 0.0
		return false
	velocity -= gravity * delta
	height += velocity * delta
	if height <= 0.0:
		height = 0.0
		velocity = 0.0
		return true
	return false


## Body Y for a given ground height. Combine with the controller's own walk bob
## only while grounded; stacking both while airborne reads as double motion.
func world_y(ground_y: float) -> float:
	return ground_y + maxf(height, 0.0)


## Clears the arc without producing a landing frame. Call on respawn, teleport,
## retry, pause-menu exit and scene change.
func reset() -> void:
	height = 0.0
	velocity = 0.0
