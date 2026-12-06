# ROS 2 usage guide

[中文](GUIDE.zh-CN.md) · [Back to README](../README.md)

## Contents

- [Media configuration](#media-configuration)
- [Launch and RViz](#launch-and-rviz)
- [XR data and topics](#xr-data-and-topics)
- [Verification and common issues](#verification-and-common-issues)
- [Alternative installation methods](#alternative-installation-methods)
- [Advanced: Fast DDS image transport](#advanced-fast-dds-image-transport)
- [Joint index reference](#joint-index-reference)

## Media configuration

`input`/`output` are relative to the ROS bridge, not the browser:

| Configuration group | ROS behavior | Media direction |
|---|---|---|
| `media.video_input` | Subscribe to images or read local sources | PC → browser |
| `media.video_output` | Publish images | Browser → PC |
| `media.audio_input` | Subscribe to PCM audio | PC → browser |
| `media.audio_output` | Publish PCM audio | Browser → PC |

This example connects existing ROS topics; add or remove entries as needed. The default loopback subscribes to `/xr_media/camera` and `/xr_media/audio`; this example instead subscribes to `/camera` and `/audio`, which must be provided by other nodes.

Each mapping key names a card; its value selects a topic or local source. Example:

```yaml
xr_media_node:
  ros__parameters:
    topic_prefix: /xr_media

    server:
      host: 0.0.0.0
      port: 9443
      max_clients: 1
      cert_path: ""
      key_path: ""

    media:
      video_input:
        video0: /camera
      video_output:
        video1: /camera
      audio_input:
        audio0: /audio
      audio_output:
        audio1: /audio
```

Sources must be unique within each group; ROS input topics must be absolute. Images update a latest-frame buffer without an added rate cap; not every message is transmitted. Source timestamps are retained in SDK frames, not a browser cross-device synchronization guarantee. Output topics always use `topic_prefix`: `/camera` becomes `/xr_media/camera` and `/audio` becomes `/xr_media/audio`. An output already beginning with the configured prefix is not prefixed twice. Card IDs combine the configuration group and source, replacing source separators with underscores. Sources such as `/camera/front` and `/camera_front` in the same group can produce identical IDs; the node rejects startup on a collision. Rename one of the sources.

### Local video sources

Only `media.video_input` accepts these local sources; replace `/camera` in the example:

| Value | Source | Requirement |
|---|---|---|
| `video_test` | Generated test image | No external image source |
| `camera:0` | PC camera | OpenCV; adjust the device index |
| `video_file:/path/to/movie.mp4` | PC video file | OpenCV; replace with an actual path |

Files follow their own frame rate and loop by default; the page supports pause, resume, stop and replay.

Cameras and local video files need the SDK's OpenCV extra. Install with `python3 -m pip install "xr_media[opencv] @ git+https://github.com/AgilexOpensource/xr_media.git" 'numpy<2' 'setuptools<80'`. If Colcon provides the SDK, only add a compatible OpenCV installation to that Python environment.

### Server parameters

| Parameter | Node default | Meaning |
|---|---|---|
| `topic_prefix` | `/xr_media` | Prefix for published topics and frame names |
| `publish_tf` | `false` | Also broadcast the poses on `/tf`. Only `xr_media_rviz.launch.py` turns it on; the `transform` topics are published either way |
| `server.host` | `0.0.0.0` | Listen address. `0.0.0.0` listens on every interface; a NIC address (e.g. `192.168.1.10`) limits access to that network |
| `server.port` | `9443` | TCP port, 1–65535 |
| `server.max_clients` | `1` | Positive integer; the shipped YAML explicitly sets **2** |
| `server.cert_path` / `server.key_path` | Empty strings | Empty uses `cert.pem` / `key.pem` in the user TLS directory (`xr_media --init-certs`); custom paths must be set together. The node exits if either file is missing |
| `media.best_effort_topics` | Empty | Absolute `video_input` topics that always use Best Effort instead of matching their publishers, for example `[/camera/image_raw/compressed]` |
| `media.video_timeout` | `2.0` | Seconds without frames before a ROS video input is shown as interrupted (SDK `video_stall_timeout`); `0` disables the check |

Configuration is read at startup. The server listens on all interfaces and uses H.264 video.

### Message formats and QoS

| Media | ROS message | Format | QoS |
|---|---|---|---|
| Video | `sensor_msgs/Image` | `bgr8`, `rgb8`, `mono8` | Keep Last, depth 2, Reliable or Best Effort (matched to publishers), Volatile |
| Compressed video | `sensor_msgs/CompressedImage` | JPEG or PNG, decoded by the xr_media SDK | Keep Last, depth 2, Reliable or Best Effort (matched to publishers), Volatile |
| Audio | `audio_common_msgs/AudioData` | 16 kHz mono little-endian signed 16-bit PCM, no WAV header | Keep Last, depth 10, Reliable, Volatile |

A `video_input` topic whose last name segment is `compressed` or ends with `_compress` (for example `.../image_rect_raw/compressed` or `.../image_rect_raw/vaapi_compress`) is subscribed as `sensor_msgs/CompressedImage`; every other topic as `sensor_msgs/Image`. Compressed topics avoid moving raw frames through DDS, so prefer them when the camera already publishes one.

Stall detection and input checks run in the xr_media SDK. A video input that sends nothing for `media.video_timeout` seconds shows "STREAM INTERRUPTED" and logs a warning; it recovers on the next frame. `Image` needs a supported encoding and `CompressedImage` a JPEG or PNG payload (depth codecs such as `compressedDepth` and RVL are refused). An unsupported stream logs one error, shows an error status and is ignored until it stops for `media.video_timeout` and restarts; its next frame is then checked again. This needs an xr_media SDK that provides `push_compressed_frame()`; the node exits with an error on older versions.

Video inputs pick reliability like `ros2 topic echo`: Reliable when every publisher of the topic offers Reliable, otherwise Best Effort, which reaches any publisher. Before the first publisher appears the node subscribes with Best Effort; it rechecks publishers every second, resubscribes when the result changes and logs the choice. Topics in `media.best_effort_topics` skip this and always use Best Effort: Reliable adds latency (about 10 ms median, 20 ms at p95 for raw 848x480 on the robot) and resend work for the publisher, which small compressed frames rarely need. Best Effort loses a whole raw frame when one of its UDP fragments is dropped, so raw images from a Reliable camera driver need Reliable to keep the driver's frame rate.

QoS defines delivery behavior between publishers and subscribers; use compatible settings when connecting other nodes. For raw image throughput, the node uses a UDP-only Fast DDS profile that needs one sysctl install step; see [Advanced: Fast DDS image transport](#advanced-fast-dds-image-transport).

### Use your own configuration

Edit `config/xr_media.yaml`, or pass another file:

```bash
ros2 launch xr_media_ros xr_media.launch.py config:=/path/to/xr_media.yaml
```

Advanced: run the node directly and override parameters using dotted names:

```bash
ros2 run xr_media_ros xr_media_node \
  --ros-args --params-file /path/to/xr_media.yaml -p server.max_clients:=2
```

### Example: local USB camera

Publish the camera with `cam2image` from `image_tools` (installed with ROS 2 desktop). Its default size is 320x240, so set the size explicitly:

```bash
ros2 run image_tools cam2image --ros-args \
  -p device_id:=0 -p width:=640 -p height:=480 -p frequency:=30.0 \
  -p show_camera:=false --log-level warn -r image:=/usb_cam/image_raw
```

Create `xr_cam.yaml` that subscribes to it:

```yaml
xr_media_node:
  ros__parameters:
    media:
      video_input:
        video0: /usb_cam/image_raw
```

```bash
ros2 launch xr_media_ros xr_media.launch.py config:=/path/to/xr_cam.yaml
```

Only one program can open the camera at a time; close any browser page that is using it.

## Launch and RViz

### Launch modes

| Goal | Command |
|---|---|
| Bridge only | `ros2 launch xr_media_ros xr_media.launch.py` |
| Bridge, visualizer and RViz | `ros2 launch xr_media_ros xr_media_rviz.launch.py` |
| Add visualization to a running bridge | `ros2 launch xr_media_ros xr_hand_visualizer.launch.py` |

Do not run the first two together: their default ports conflict. The combined launch sets `publish_tf` to `true` so RViz can show the XR frames, and accepts `config:=/path/to/xr_media.yaml` and `rviz_config:=/path/to/view.rviz`.

For a custom bridge prefix, pass the same value to the standalone visualizer: `ros2 launch xr_media_ros xr_hand_visualizer.launch.py topic_prefix:=/custom/xr`. The integrated launch reads `topic_prefix` from the `xr_media_node` section of its `config` YAML (falling back to `/**` and then `/xr_media`). The shipped RViz display topics use `/xr_media`; for another prefix, update them in RViz and save/pass your own `rviz_config` file.

### View in RViz

First enter an XR session with hand tracking on the headset. In RViz, add a `PoseArray` display for each hand, set `Fixed Frame` to `world`, Topic `Reliability Policy` to `Best Effort`, `Durability Policy` to `Volatile`, and optionally Depth to `10`. Direct pose display does not need the Marker converter. For bone connections and colored joint markers, start the separate visualizer and subscribe to `hand_markers`.

## XR data and topics

The default prefix is `/xr_media`. `{side}` is `left` or `right`; `{role}` is `headset`, `left_controller` or `right_controller`.

| Topic | Message type | Content / publication condition |
|---|---|---|
| `/xr_media/{role}/transform` | `geometry_msgs/msg/TransformStamped` | Pose while the corresponding device is tracked; also on TF when `publish_tf` is on |
| `/xr_media/{side}_controller/buttons` | `sensor_msgs/msg/Joy` | Buttons and axes while the controller or hand is tracked |
| `/xr_media/{side}_controller/hand` | `geometry_msgs/msg/PoseArray` | Published when all 25 hand joints are available |
| `/xr_media/{side}_controller/hand_markers` | `visualization_msgs/msg/MarkerArray` | Generated from hand messages by the separate visualizer |
| `/xr_media/status` | `std_msgs/msg/String` | JSON statistics every second; no XR session required |
| `/xr_media/{side}_controller/haptic` | `std_msgs/msg/Float32MultiArray` | Subscribed. `data = [intensity, duration_ms]` pulses that controller once; see below |

### Coordinates and timestamps
- Poses are converted from WebXR to Z-up: +X forward, +Y left, +Z up.
- Headset, controllers and hands share `world`; obtain relative transforms from TF (with `publish_tf`) or the `transform` topics. Frame names derive from `topic_prefix`.
- Hand `header.stamp` is the bridge callback time, not capture time; `header.frame_id` is `world`.
- Joint positions are absolute in that frame, not relative to the wrist or adjacent joints.

### Buttons and axes

`/xr_media/left_controller/buttons` and `/xr_media/right_controller/buttons` use `sensor_msgs/msg/Joy`. Both sides share the same zero-based array indices.

**`axes`**

| Index | Source field | Meaning |
|---:|---|---|
| 0 | `stick_x` | Thumbstick X axis |
| 1 | `stick_y` | Thumbstick Y axis |
| 2 | `trigger_analog` | Analog trigger value |
| 3 | `grip_analog` | Analog grip value |

**`buttons`**

| Index | Source field | Meaning |
|---:|---|---|
| 0 | `trigger_pressed` | Trigger pressed |
| 1 | `grip_pressed` | Grip pressed |
| 2 | `stick_clicked` | Thumbstick pressed |
| 3 | `face_primary` | Primary button |
| 4 | `face_secondary` | Secondary button |

- `buttons` values are `0` / `1` for released / pressed.
- In hand-tracking mode, a pinch maps to trigger input rather than a physical button; browser-synthesized hand gamepad values are ignored.
- Messages are published only while the corresponding controller or hand is tracked; consumers should check for stale data.

### Controller vibration

Publish `data = [intensity, duration_ms]` to `/xr_media/{side}_controller/haptic`. Intensity is clipped to 0–1 and the duration to 0–5000 ms. Another array length is ignored with a warning. Delivery is best effort: nothing happens without a connected XR session, in hand tracking, or on a device without a haptic actuator. Verified on Quest 3 Browser, PICO Browser (PICO 4 Ultra) and Wolvic; the [xr_media API doc](https://github.com/AgilexOpensource/xr_media/blob/main/docs/API.md#controller-vibration) lists browser differences.

```bash
ros2 topic pub --once /xr_media/right_controller/haptic std_msgs/msg/Float32MultiArray "{data: [1.0, 100.0]}"
```

## Verification and common issues

After starting a video uplink, check from another terminal with the ROS environment loaded:

```bash
ros2 topic hz /xr_media/camera
ros2 topic info /xr_media/camera --verbose
ros2 topic echo /xr_media/status --once
```

`status` uses `std_msgs/msg/String` with JSON in `data`: SDK media statistics, XR received/dispatched/replaced counts, `xr_frame_rate` (headset XR frame rate in Hz, which is also the XR sample rate; `null` until reported), `conversion_errors` (video frames not shown because they could not be converted or decoded, or their stream was rejected) and `xr_samples` (XR samples received by the bridge). Counts do not confirm browser display or playback.

| Symptom | Check |
|---|---|
| No return video | The default is loopback; start the browser uplink and check its input topic |
| Image conversion errors | Use `bgr8`, `rgb8` or `mono8`; check `step` and data length. Compressed topics must carry JPEG or PNG |
| RViz receives no image | Select Best Effort and Volatile; image queue depth is 2 |
| Incorrect audio | Use 16 kHz mono little-endian int16 PCM; 20 ms is 320 samples / 640 bytes |
| No hand messages | Enter XR and check complete tracking; missing joints suppress publication |
| `TLS certificate not found` at startup | Run `xr_media --init-certs`, or fix `server.cert_path` / `server.key_path` |
| Port already in use | Avoid duplicate bridges or change `server.port` |
| No RViz display with a custom prefix | Update display topics and save a custom RViz configuration |

### Latency reference

On a PICO 4 Ultra over WiFi at 640x480 @ 30 fps, typical latency is 105–194 ms for images and under 10 ms for controller and hand data; see the [PICO 4 Ultra latency report](../tools/latency_bench/SAMPLE_REPORT_PICO4U.md) for details and [tools/latency_bench](../tools/latency_bench/README.md) for the test tool.

### Limitations

- Clients share ROS topics and frames; namespaces are not isolated per client.
- Only one client can use an XR session at a time.
- See [SDK API section 8](https://github.com/AgilexOpensource/xr_media/blob/main/docs/API.md#8-cli-browser-controls-and-access-rules) for HTTPS, certificate trust and network access limitations.

## Alternative installation methods

The README installs the SDK directly from Git. Choose one alternative below if needed; first prepare ROS and the virtual environment as described in the README.

### Clone and install the SDK with pip

```bash
git clone https://github.com/AgilexOpensource/xr_media.git /path/to/xr_media
python3 -m pip install /path/to/xr_media 'numpy<2' 'setuptools<80'
```

Replace the source path, then continue with the README's apt and bridge build steps.

### Build the SDK and bridge together with Colcon

Place both source packages under the workspace's `src/`. From the workspace root, use these commands instead of the README's dependency installation and build commands:

```bash
python3 -m pip install aiohttp aiortc av 'numpy<2' 'setuptools<80'
sudo apt install ros-humble-audio-common-msgs
python3 -m colcon build --symlink-install
source install/setup.bash
```

Adjust both source paths to their actual locations. Do not also install the SDK itself with pip in this workflow.

## Advanced: Fast DDS image transport

`xr_media_node` loads the shipped profile `config/fastdds_udp.xml` at startup: UDP only, on loopback (`127.0.0.1`), with one 31104000-byte receive buffer shared by all image topics (one raw 1920x1080 frame for each of 5 streams). Camera drivers need no change.

Fast DDS's default shared-memory segment is 512 KB, smaller than one raw frame. Over shared memory, Reliable still delivers every frame by retransmitting, but Best Effort drops most of them ([rmw_fastrtps#973](https://github.com/ros2/rmw_fastrtps/issues/973)). Over UDP, Best Effort drops a whole frame when one of its fragments overflows the receive buffer, so the buffer must hold the burst. Measured on the robot with three raw 848x480 streams at 30 fps:

| Transport of `xr_media_node` | Reliable | Best Effort |
|---|---|---|
| Shared memory (Fast DDS defaults, or `ROS_LOCALHOST_ONLY=1`) | 30 fps | 6–12 fps |
| Shipped profile, kernel cap 212992 bytes (no sysctl file) | 30 fps | 9–12 fps |
| Shipped profile + sysctl file | 30 fps | 30 fps |

Video inputs use Reliable when their publishers offer it (see QoS above), so the buffer matters when a raw image input ends up Best Effort: its publisher is Best Effort, or it is listed in `media.best_effort_topics`. Compressed frames are small and need neither. Install the shipped sysctl file once anyway; it only raises the cap (`rmem_max`), and other processes keep their default buffers:

```bash
sudo cp $(ros2 pkg prefix xr_media_ros)/share/xr_media_ros/config/60-xr-media-udp.conf /etc/sysctl.d/
sudo sysctl --system
```

### Reaching the node

The profile keeps the node off the network whatever `ROS_LOCALHOST_ONLY` says: other ROS hosts cannot stall its publishers (a second network once stalled its `/tf` publishing for 1–2.5 s at a time), and ROS topics from another machine do not reach it. With the shipped profile, the node also removes `ROS_LOCALHOST_ONLY` from its own environment before creating its DDS participant. With `1`, Humble's rmw_fastrtps adds a 512 KB shared-memory transport on top of any profile, which brings back the Best Effort drops of the first row. Other processes keep their setting.

Processes on the same machine reach the node only through loopback:

| Setting of the other process | Reaches the node |
|---|---|
| `ROS_LOCALHOST_ONLY=1` | Yes |
| `ROS_LOCALHOST_ONLY=0`, Fast DDS defaults | No: it announces only network addresses |
| `ROS_LOCALHOST_ONLY=0` with a profile that announces `127.0.0.1` besides `0.0.0.0` | Yes, and it still reaches the rest of the network; `lookie_bringup` ships one for `lookie_teleop` |

The RViz and visualizer launch files set `ROS_LOCALHOST_ONLY=1` themselves. Loopback has an MTU of 65536, so the kernel IP fragment limits need no change. Browsers still connect to the HTTPS server over any interface; see `server.host`.

### Own profile

An exported `FASTRTPS_DEFAULT_PROFILES_FILE` is kept instead of the shipped profile, and the node then leaves `ROS_LOCALHOST_ONLY` unchanged. To reach the node from other machines, copy the shipped profile, add the network interface address to `interfaceWhiteList`, keep `receiveBufferSize`, and run the node with `ROS_LOCALHOST_ONLY=0` (`1` adds the small shared-memory transport again). Remote subscribers then get images over the network, with the stall risk described above.

Upstream fixed this for Rolling with a larger shared-memory segment ([rmw_fastrtps#979](https://github.com/ros2/rmw_fastrtps/pull/979), 4 MB). That does not help from the node alone: a publisher writes into its own segment, so the camera driver would need the larger segment too. Measured locally with a 1280x720 publisher on the default 512 KB segment, a node-side 8 MB segment still got 10–13 fps with Best Effort, while the shipped UDP profile got 30 fps.

The node sets the profile before creating its DDS participant, so both `ros2 launch` and `ros2 run` work. Run the node as its own process, not in a component container, where another node may already have created the participant. The profile only applies to Fast DDS (the Humble default RMW); with another RMW the node keeps `ROS_LOCALHOST_ONLY`.

## Joint index reference

Both hands use standard `geometry_msgs/msg/PoseArray`; no custom message package is required:

- Left: `/xr_media/left_controller/hand`
- Right: `/xr_media/right_controller/hand`

`poses` uses **fixed, zero-based indices**, identical for both hands and matching `HAND_JOINT_NAMES` in `xr_media_ros/hand_joints.py`. Each element contains `position` in metres and `orientation` as an x/y/z/w quaternion.

| Index | WebXR joint name | Part |
|---:|---|---|
| 0 | `wrist` | Wrist |
| 1 | `thumb-metacarpal` | Thumb metacarpal |
| 2 | `thumb-phalanx-proximal` | Thumb proximal phalanx |
| 3 | `thumb-phalanx-distal` | Thumb distal phalanx |
| 4 | `thumb-tip` | Thumb tip |
| 5 | `index-finger-metacarpal` | Index finger metacarpal |
| 6 | `index-finger-phalanx-proximal` | Index finger proximal phalanx |
| 7 | `index-finger-phalanx-intermediate` | Index finger intermediate phalanx |
| 8 | `index-finger-phalanx-distal` | Index finger distal phalanx |
| 9 | `index-finger-tip` | Index finger tip |
| 10 | `middle-finger-metacarpal` | Middle finger metacarpal |
| 11 | `middle-finger-phalanx-proximal` | Middle finger proximal phalanx |
| 12 | `middle-finger-phalanx-intermediate` | Middle finger intermediate phalanx |
| 13 | `middle-finger-phalanx-distal` | Middle finger distal phalanx |
| 14 | `middle-finger-tip` | Middle finger tip |
| 15 | `ring-finger-metacarpal` | Ring finger metacarpal |
| 16 | `ring-finger-phalanx-proximal` | Ring finger proximal phalanx |
| 17 | `ring-finger-phalanx-intermediate` | Ring finger intermediate phalanx |
| 18 | `ring-finger-phalanx-distal` | Ring finger distal phalanx |
| 19 | `ring-finger-tip` | Ring finger tip |
| 20 | `pinky-finger-metacarpal` | Little finger metacarpal |
| 21 | `pinky-finger-phalanx-proximal` | Little finger proximal phalanx |
| 22 | `pinky-finger-phalanx-intermediate` | Little finger intermediate phalanx |
| 23 | `pinky-finger-phalanx-distal` | Little finger distal phalanx |
| 24 | `pinky-finger-tip` | Little finger tip |

For example, `poses[4]` is the thumb tip and `poses[9]` is the index finger tip. Check `len(poses) == 25` before accessing joints. If tracking is lost, no joint data is available, or any joint is missing, no message is published for that hand. The bridge never sends empty arrays, compacts indices, or inserts zero poses. The publisher and topic remain available, and publication resumes when complete tracking returns. Consumers should use timestamps to detect stale data.
