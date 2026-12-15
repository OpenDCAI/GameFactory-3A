# Troubleshooting UE5 Setup in a Linux Shell

## Launching the Editor

### Issue 1

Symptom: The Editor exits immediately because the Vulkan device does not satisfy the UE 5.7 SM5 profile.

Analysis: Key log lines in sequence:

- Detected NVIDIA H800 with driver version 535.129.03
- Started checking `VP_UE_Vulkan_SM5`
- `None of the 1 devices meet all the criteria`
- `Skipping SF_VULKAN_SM5`
- `Vulkan device could not be created`
- Exited with return code 1

Cause: UE5 requires NVIDIA Driver 570 or newer (see [Recommended Hardware](https://dev.epicgames.com/documentation/unreal-engine/linux-development-requirements-for-unreal-engine?lang=en-US)). The host NVIDIA driver version is too old.

Resolution: Request a host NVIDIA driver upgrade (pending).

### Issue 2

The container lacks NVIDIA Vulkan graphics capabilities (`NVIDIA_DRIVER_CAPABILITIES=compute,utility`, missing `graphics`).

Resolution: Launch the container with `NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics`. Verification is blocked until Issue 1 is resolved.
