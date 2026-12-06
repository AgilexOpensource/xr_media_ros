# ROS 2 使用指南

[English](GUIDE.md) · [返回首页](../README.zh-CN.md)

## 目录

- [媒体配置](#媒体配置)
- [启动与 RViz](#启动与-rviz)
- [XR 数据与话题](#xr-数据与话题)
- [验证与常见问题](#验证与常见问题)
- [其他安装方式](#其他安装方式)
- [进阶：Fast DDS 图像传输](#进阶fast-dds-图像传输)
- [关节索引参考](#关节索引参考)

## 媒体配置

`input`／`output` 相对于 ROS 桥接节点，不是相对于浏览器：

| 配置组 | ROS 行为 | 媒体方向 |
|---|---|---|
| `media.video_input` | 订阅图像或读取本地源 | PC → 浏览器 |
| `media.video_output` | 发布图像 | 浏览器 → PC |
| `media.audio_input` | 订阅 PCM 音频 | PC → 浏览器 |
| `media.audio_output` | 发布 PCM 音频 | 浏览器 → PC |

以下示例接入已有 ROS 话题，各组可按需增删条目。默认回环配置订阅 `/xr_media/camera` 和 `/xr_media/audio`；本例订阅独立的 `/camera` 和 `/audio`，需要外部节点提供数据。

映射键是卡片名称，值是话题或本地源。例如：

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

同一配置组的来源不可重复；ROS 输入话题使用绝对路径。图像到达后写入最新帧缓冲，不额外限频，也不保证每条消息都发送。消息时间戳保留在 SDK 帧中，不作为浏览器跨设备同步依据。输出话题统一使用 `topic_prefix`：`/camera` 变为 `/xr_media/camera`，`/audio` 变为 `/xr_media/audio`。已经带有所配置前缀的话题不会重复添加前缀。卡片 ID 由配置组与来源生成，来源中的分隔符会转换为下划线。同组的 `/camera/front` 与 `/camera_front` 等来源可能产生相同 ID；发生冲突时节点拒绝启动，请调整其中一个来源名称。

### 本地视频源

仅 `media.video_input` 支持以下本地源，可替换示例中的 `/camera`：

| 值 | 来源 | 要求 |
|---|---|---|
| `video_test` | 测试图像 | 无外部图像来源 |
| `camera:0` | PC 摄像头 | OpenCV，设备索引按实际修改 |
| `video_file:/path/to/movie.mp4` | PC 视频文件 | OpenCV，替换为实际路径 |

文件按自身帧率播放，默认循环；页面可暂停、继续、停止和重播。

摄像头及本地视频文件需要 SDK 的 OpenCV 可选依赖，安装 SDK 时使用 `python3 -m pip install "xr_media[opencv] @ git+https://github.com/AgilexOpensource/xr_media.git" 'numpy<2' 'setuptools<80'`。若使用 Colcon 安装 SDK，只需在该 Python 环境补装兼容的 OpenCV。

### 服务参数

| 参数 | 节点默认值 | 说明 |
|---|---|---|
| `topic_prefix` | `/xr_media` | 发布话题及坐标系名称前缀 |
| `publish_tf` | `false` | 是否同时把位姿广播到 `/tf`。只有 `xr_media_rviz.launch.py` 会打开；`transform` 话题始终发布 |
| `server.host` | `0.0.0.0` | 监听地址。`0.0.0.0` 监听所有网卡；填某块网卡的地址（如 `192.168.1.10`）则只允许该网络访问 |
| `server.port` | `9443` | TCP 端口，1–65535 |
| `server.max_clients` | `1` | 正整数；内置 YAML 显式配置为 **2** |
| `server.cert_path` / `server.key_path` | 空字符串 | 为空时使用用户 TLS 目录中的 `cert.pem`／`key.pem`（`xr_media --init-certs` 生成）；自定义时成对指定。任一文件缺失时节点退出 |
| `media.best_effort_topics` | 空 | 始终用 Best Effort、不按发布端匹配的 `video_input` 绝对话题，如 `[/camera/image_raw/compressed]` |
| `media.video_timeout` | `2.0` | ROS 视频输入连续多少秒无帧后显示为断流（即 SDK 的 `video_stall_timeout`）；`0` 关闭该检查 |

配置在启动时读取，服务监听所有网卡，视频编码为 H.264。

### 消息格式与 QoS

| 媒体 | ROS 消息 | 格式 | QoS |
|---|---|---|---|
| 视频 | `sensor_msgs/Image` | `bgr8`、`rgb8`、`mono8` | Keep Last，深度 2，按发布端匹配 Reliable 或 Best Effort，Volatile |
| 压缩视频 | `sensor_msgs/CompressedImage` | JPEG 或 PNG，由 xr_media SDK 解码 | Keep Last，深度 2，按发布端匹配 Reliable 或 Best Effort，Volatile |
| 音频 | `audio_common_msgs/AudioData` | 16 kHz、单声道、小端有符号 16 位 PCM，无 WAV 文件头 | Keep Last，深度 10，Reliable，Volatile |

`video_input` 话题名最后一段为 `compressed` 或以 `_compress` 结尾时（如 `.../image_rect_raw/compressed`、`.../image_rect_raw/vaapi_compress`），按 `sensor_msgs/CompressedImage` 订阅，其余按 `sensor_msgs/Image` 订阅。压缩话题不需要经 DDS 传原始帧，相机已发布压缩话题时优先使用。

断流检测和输入检查由 xr_media SDK 完成。视频输入连续 `media.video_timeout` 秒无帧时，卡片显示 "STREAM INTERRUPTED" 并输出警告，收到下一帧即恢复。`Image` 须为支持的编码，`CompressedImage` 须为 JPEG 或 PNG 数据（`compressedDepth`、RVL 等深度编码不支持）。不支持的流只报一次错误、卡片显示错误状态，之后忽略，直到该话题停发 `media.video_timeout` 秒后再恢复，届时重新检查下一帧。需要提供 `push_compressed_frame()` 的 xr_media SDK，旧版本下节点会报错退出。

视频输入按 `ros2 topic echo` 的规则选择可靠性：话题的所有发布者都提供 Reliable 时用 Reliable，否则用能连上任意发布者的 Best Effort。尚无发布者时先以 Best Effort 订阅；之后每秒检查一次发布者，结果变化时重新订阅并输出日志。`media.best_effort_topics` 中的话题跳过匹配、始终用 Best Effort：Reliable 会增加延迟（实机 848x480 原始图像中位数约多 10 ms，p95 约多 20 ms），并让发布端承担重传，而小的压缩帧通常用不到重传。Best Effort 下原始帧只要丢一个 UDP 分片就整帧丢失，所以 Reliable 相机驱动的原始图像需要 Reliable 才能保持驱动帧率。

QoS 是发布和订阅之间的传输约定；连接其他节点时需使用兼容设置。原始图像传输时节点使用仅 UDP 的 Fast DDS 配置，需要安装一次 sysctl 文件，见[进阶：Fast DDS 图像传输](#进阶fast-dds-图像传输)。

### 使用自己的配置

编辑 `config/xr_media.yaml`，或指定其他配置文件：

```bash
ros2 launch xr_media_ros xr_media.launch.py config:=/path/to/xr_media.yaml
```

进阶：直接运行节点并覆盖参数时，使用点分名称：

```bash
ros2 run xr_media_ros xr_media_node \
  --ros-args --params-file /path/to/xr_media.yaml -p server.max_clients:=2
```

### 示例：本机 USB 相机

用 `image_tools`（随 ROS 2 desktop 安装）的 `cam2image` 发布相机图像。它默认分辨率为 320x240，需显式指定：

```bash
ros2 run image_tools cam2image --ros-args \
  -p device_id:=0 -p width:=640 -p height:=480 -p frequency:=30.0 \
  -p show_camera:=false --log-level warn -r image:=/usb_cam/image_raw
```

新建 `xr_cam.yaml` 订阅该话题：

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

相机同一时间只能被一个程序打开，使用前请关闭正在占用它的浏览器页面。

## 启动与 RViz

### 启动方式

| 目标 | 命令 |
|---|---|
| 仅桥接 | `ros2 launch xr_media_ros xr_media.launch.py` |
| 桥接、可视化和 RViz | `ros2 launch xr_media_ros xr_media_rviz.launch.py` |
| 已有桥接，仅增加可视化 | `ros2 launch xr_media_ros xr_hand_visualizer.launch.py` |

前两种不要同时启动，否则默认端口冲突。集成启动会把 `publish_tf` 设为 `true`，供 RViz 显示 XR 坐标系，并支持 `config:=/path/to/xr_media.yaml` 和 `rviz_config:=/path/to/view.rviz`。

独立可视化使用自定义前缀时，传入与桥接相同的值：`ros2 launch xr_media_ros xr_hand_visualizer.launch.py topic_prefix:=/custom/xr`。集成启动从 `config` YAML 的 `xr_media_node` 节读取 `topic_prefix`，未设置时依次回退到 `/**` 节和 `/xr_media`。附带 RViz 配置的话题仍为 `/xr_media`；使用其他前缀时，在 RViz 中修改显示话题并保存，通过 `rviz_config` 指定自己的配置文件。

### 在 RViz 中查看

先在头显中进入支持手部跟踪的 XR 会话。在 RViz 中为每只手添加 `PoseArray` 显示项，`Fixed Frame` 设为 `world`，Topic 的 `Reliability Policy` 设为 `Best Effort`，`Durability Policy` 设为 `Volatile`，Depth 可设为 `10`。直接显示各关节位姿不需要 Marker 转换节点；需要骨骼连线和彩色关节点时，再启动独立可视化节点并订阅 `hand_markers`。

## XR 数据与话题

默认前缀为 `/xr_media`；`{side}` 为 `left` 或 `right`，`{role}` 为 `headset`、`left_controller` 或 `right_controller`。

| 话题 | 消息类型 | 内容／发布条件 |
|---|---|---|
| `/xr_media/{role}/transform` | `geometry_msgs/msg/TransformStamped` | 对应设备被跟踪时发布位姿；`publish_tf` 打开时同时广播 TF |
| `/xr_media/{side}_controller/buttons` | `sensor_msgs/msg/Joy` | 对应控制器或手被跟踪时发布按键与轴 |
| `/xr_media/{side}_controller/hand` | `geometry_msgs/msg/PoseArray` | 该手完整的 25 个关节可用时发布 |
| `/xr_media/{side}_controller/hand_markers` | `visualization_msgs/msg/MarkerArray` | 独立可视化节点根据手部消息生成 |
| `/xr_media/status` | `std_msgs/msg/String` | 每秒发布 JSON 统计，不要求进入 XR |
| `/xr_media/{side}_controller/haptic` | `std_msgs/msg/Float32MultiArray` | 订阅。`data = [强度, 时长_ms]` 让该侧手柄震动一次，见下文 |

### 坐标与时间戳
- 位姿已从 WebXR 转为 Z-up：+X 向前、+Y 向左、+Z 向上。
- 头显、手柄和手部使用 `world`；相对变换通过 TF（需 `publish_tf`）或 `transform` 话题获取。坐标系名称由 `topic_prefix` 派生。
- 手部 `header.stamp` 是桥接回调时间，非头显采集时间；`header.frame_id` 为 `world`。
- 关节位置是世界坐标中的绝对位置，不是相对手腕或相邻关节的位置。

### 按键与摇杆

`/xr_media/left_controller/buttons` 和 `/xr_media/right_controller/buttons` 使用 `sensor_msgs/msg/Joy`，左右两侧的数组索引相同，均从 0 开始。

**`axes`**

| 索引 | 对应数据 | 含义 |
|---:|---|---|
| 0 | `stick_x` | 摇杆 X 轴 |
| 1 | `stick_y` | 摇杆 Y 轴 |
| 2 | `trigger_analog` | 扳机模拟量 |
| 3 | `grip_analog` | 握持模拟量 |

**`buttons`**

| 索引 | 对应数据 | 含义 |
|---:|---|---|
| 0 | `trigger_pressed` | 扳机按下 |
| 1 | `grip_pressed` | 握持按下 |
| 2 | `stick_clicked` | 摇杆按下 |
| 3 | `face_primary` | 主按键 |
| 4 | `face_secondary` | 次按键 |

- `buttons` 为 `0`／`1`，表示松开／按下。
- 手部跟踪模式下，捏合映射到扳机输入，不代表存在实体按键；浏览器合成的手部 gamepad 值会被忽略。
- 仅在对应控制器或手被跟踪时发布；接收端应判断消息是否过期。

### 手柄震动

向 `/xr_media/{side}_controller/haptic` 发布 `data = [强度, 时长_ms]`：强度截断到 0–1，时长截断到 0–5000 ms；数组长度不对时忽略并警告。投递为尽力而为：没有 XR 会话、处于手势追踪或设备没有震动器时不会震动。已在 Quest 3 浏览器、PICO 浏览器（PICO 4 Ultra）和 Wolvic 上验证；浏览器差异见 [xr_media API 文档](https://github.com/AgilexOpensource/xr_media/blob/main/docs/API.zh-CN.md#手柄震动)。

```bash
ros2 topic pub --once /xr_media/right_controller/haptic std_msgs/msg/Float32MultiArray "{data: [1.0, 100.0]}"
```

## 验证与常见问题

启动视频上行后，在已加载 ROS 环境的另一终端检查：

```bash
ros2 topic hz /xr_media/camera
ros2 topic info /xr_media/camera --verbose
ros2 topic echo /xr_media/status --once
```

`status` 使用 `std_msgs/msg/String`，`data` 是 JSON；包含 SDK 媒体统计、XR 收到／派发／替换计数、`xr_frame_rate`（头显 XR 帧率，单位 Hz，也就是 XR 样本频率；未报告前为 `null`），以及 `conversion_errors`（因无法转换、解码或所在流已被拒绝而未显示的视频帧数）和 `xr_samples`（桥接收到的 XR 样本数）。统计不代表浏览器已经显示或播放。

| 现象 | 检查 |
|---|---|
| 回传卡片没有画面 | 默认是回环，先启动浏览器上行；确认输入话题有数据 |
| 图像转换报错 | 仅支持 `bgr8`、`rgb8`、`mono8`；检查 `step` 和数据长度。压缩话题须为 JPEG 或 PNG |
| RViz 收不到图像 | 订阅 QoS 设为 Best Effort、Volatile；图像深度为 2 |
| 音频异常 | 使用 16 kHz 单声道小端 int16 PCM；每 20 ms 对应 320 样本／640 字节 |
| 手部话题暂时无数据 | 进入 XR 并确认该手完整跟踪；缺失关节时不发布 |
| 启动报 `TLS certificate not found` | 执行 `xr_media --init-certs`，或修正 `server.cert_path`／`server.key_path` |
| 启动提示端口占用 | 确认没有重复启动桥接，或修改 `server.port` |
| 自定义前缀后 RViz 无显示 | 同步修改显示话题，保存为自定义 RViz 配置 |

### 延迟参考

PICO 4 Ultra 经 WiFi、640x480 @ 30 fps 时，图像典型延迟为 105–194 ms，手柄与手势数据低于 10 ms；详细数据见 [PICO 4 Ultra 延迟测试报告](../tools/latency_bench/SAMPLE_REPORT_PICO4U.zh-CN.md)，测试工具见 [tools/latency_bench](../tools/latency_bench/README.zh-CN.md)。

### 使用限制

- 多客户端共享 ROS 话题和坐标系，不自动隔离命名空间。
- XR 会话仅允许一个客户端使用。
- HTTPS、证书信任与网络访问限制见 [SDK API 文档第 8 节](https://github.com/AgilexOpensource/xr_media/blob/main/docs/API.zh-CN.md#8-cli浏览器操作与访问规则)。

## 其他安装方式

首页默认使用 Git 直装 SDK。以下为替代方式，选一种即可；先按首页准备 ROS 与虚拟环境。

### 克隆后使用 pip 安装 SDK

```bash
git clone https://github.com/AgilexOpensource/xr_media.git /path/to/xr_media
python3 -m pip install /path/to/xr_media 'numpy<2' 'setuptools<80'
```

替换源码路径，然后继续首页的 apt 与桥接构建步骤。

### SDK 与桥接一起使用 Colcon

将两个源码包放入工作空间 `src/`，在工作空间根目录执行以下步骤，替代首页的依赖安装与构建命令：

```bash
python3 -m pip install aiohttp aiortc av 'numpy<2' 'setuptools<80'
sudo apt install ros-humble-audio-common-msgs
python3 -m colcon build --symlink-install
source install/setup.bash
```

两个源码路径按实际位置调整。此方式不再执行 `pip install` 安装 SDK 本身。

## 进阶：Fast DDS 图像传输

`xr_media_node` 启动时加载随包配置 `config/fastdds_udp.xml`：仅 UDP、只走 loopback（`127.0.0.1`），所有图像话题共用一个 31104000 字节的接收缓冲（按 5 路、每路一帧 1920x1080 原始图像计）。不需要改相机驱动。

Fast DDS 默认的共享内存段为 512 KB，装不下一帧原始图像。走共享内存时，Reliable 靠重传仍能收到每一帧，Best Effort 则会丢掉大部分帧（[rmw_fastrtps#973](https://github.com/ros2/rmw_fastrtps/issues/973)）。走 UDP 时，大帧只要有一个分片因接收缓冲满而被丢弃，Best Effort 下整帧就丢失，所以缓冲要装得下一次突发。实机三路 30 fps、848x480 原始图像实测：

| `xr_media_node` 的传输方式 | Reliable | Best Effort |
|---|---|---|
| 共享内存（Fast DDS 默认，或 `ROS_LOCALHOST_ONLY=1`） | 30 fps | 6～12 fps |
| 随包配置，内核上限 212992 字节（未装 sysctl 文件） | 30 fps | 9～12 fps |
| 随包配置 + sysctl 文件 | 30 fps | 30 fps |

发布者提供 Reliable 时视频输入会选用 Reliable（见上文 QoS），因此只有原始图像输入最终用 Best Effort 时缓冲才起作用：发布者是 Best Effort，或话题列在 `media.best_effort_topics` 中。压缩图像帧很小，两者都不需要。仍建议安装一次随包附带的 sysctl 文件；它只提高上限（`rmem_max`），其他进程的默认缓冲不变：

```bash
sudo cp $(ros2 pkg prefix xr_media_ros)/share/xr_media_ros/config/60-xr-media-udp.conf /etc/sysctl.d/
sudo sysctl --system
```

### 连接节点

无论 `ROS_LOCALHOST_ONLY` 为何值，该配置都让节点不上网络：网络上其他 ROS 主机不会阻塞它的发布（曾出现第二块网卡让它的 `/tf` 发布每次卡住 1～2.5 s），另一台机器的 ROS 话题也收不到。使用随包配置时，节点在创建 DDS participant 前还会从自身环境中去掉 `ROS_LOCALHOST_ONLY`。该值为 `1` 时，Humble 的 rmw_fastrtps 会在任何配置之外再加一个 512 KB 的共享内存传输，又会出现表中第一行的 Best Effort 丢帧。其他进程的设置不受影响。

同机进程只能经 loopback 连到节点：

| 其他进程的设置 | 能否连到节点 |
|---|---|
| `ROS_LOCALHOST_ONLY=1` | 能 |
| `ROS_LOCALHOST_ONLY=0`，Fast DDS 默认 | 不能：它只公布网卡地址 |
| `ROS_LOCALHOST_ONLY=0`，并用在 `0.0.0.0` 之外另公布 `127.0.0.1` 的配置 | 能，且仍可连接网络上的其他节点；`lookie_bringup` 为 `lookie_teleop` 附带了这样一份 |

RViz 和可视化的 launch 文件会自行设置 `ROS_LOCALHOST_ONLY=1`。loopback 的 MTU 为 65536，无需修改内核 IP 分片限制。浏览器仍可经任意网卡连接 HTTPS 服务，见 `server.host`。

### 自定义配置

如已导出 `FASTRTPS_DEFAULT_PROFILES_FILE`，节点沿用它而不用随包配置，此时也不改 `ROS_LOCALHOST_ONLY`。要让其他机器连到节点：复制随包配置，在 `interfaceWhiteList` 中加入网卡地址，保留 `receiveBufferSize`，并以 `ROS_LOCALHOST_ONLY=0` 运行节点（为 `1` 时又会加上小的共享内存传输）。这样远端订阅者经网络收图像，存在上文所说的阻塞风险。

上游在 Rolling 上通过加大共享内存段修复了这个问题（[rmw_fastrtps#979](https://github.com/ros2/rmw_fastrtps/pull/979)，4 MB）。只改节点一侧不起作用：发布者把数据写进自己的段，所以相机驱动也得用更大的段。本机实测：1280x720 发布者用默认 512 KB 段时，节点一侧用 8 MB 段的 Best Effort 仍只有 10～13 fps，用随包 UDP 配置则为 30 fps。

节点在创建 DDS participant 之前设置配置，因此 `ros2 launch` 和 `ros2 run` 都适用。节点需作为独立进程运行，不要放进 component container，否则其他节点可能已先创建 participant。该配置只对 Fast DDS（Humble 默认 RMW）生效；用其他 RMW 时节点保留 `ROS_LOCALHOST_ONLY`。

## 关节索引参考

左右手话题均使用标准 `geometry_msgs/msg/PoseArray`，不需要自定义消息包：

- 左手：`/xr_media/left_controller/hand`
- 右手：`/xr_media/right_controller/hand`

`poses` 使用 **从 0 开始的固定索引**，左右手顺序相同，与 `xr_media_ros/hand_joints.py` 中的 `HAND_JOINT_NAMES` 一致。每个元素包含关节的位置 `position`（米）和姿态 `orientation`（四元数 x/y/z/w）。

| 索引 | WebXR 关节名称 | 部位 |
|---:|---|---|
| 0 | `wrist` | 手腕 |
| 1 | `thumb-metacarpal` | 拇指掌骨 |
| 2 | `thumb-phalanx-proximal` | 拇指近节 |
| 3 | `thumb-phalanx-distal` | 拇指远节 |
| 4 | `thumb-tip` | 拇指指尖 |
| 5 | `index-finger-metacarpal` | 食指掌骨 |
| 6 | `index-finger-phalanx-proximal` | 食指近节 |
| 7 | `index-finger-phalanx-intermediate` | 食指中节 |
| 8 | `index-finger-phalanx-distal` | 食指远节 |
| 9 | `index-finger-tip` | 食指指尖 |
| 10 | `middle-finger-metacarpal` | 中指掌骨 |
| 11 | `middle-finger-phalanx-proximal` | 中指近节 |
| 12 | `middle-finger-phalanx-intermediate` | 中指中节 |
| 13 | `middle-finger-phalanx-distal` | 中指远节 |
| 14 | `middle-finger-tip` | 中指指尖 |
| 15 | `ring-finger-metacarpal` | 无名指掌骨 |
| 16 | `ring-finger-phalanx-proximal` | 无名指近节 |
| 17 | `ring-finger-phalanx-intermediate` | 无名指中节 |
| 18 | `ring-finger-phalanx-distal` | 无名指远节 |
| 19 | `ring-finger-tip` | 无名指指尖 |
| 20 | `pinky-finger-metacarpal` | 小指掌骨 |
| 21 | `pinky-finger-phalanx-proximal` | 小指近节 |
| 22 | `pinky-finger-phalanx-intermediate` | 小指中节 |
| 23 | `pinky-finger-phalanx-distal` | 小指远节 |
| 24 | `pinky-finger-tip` | 小指指尖 |

例如，`poses[4]` 是拇指指尖，`poses[9]` 是食指指尖。读取前必须检查 `len(poses) == 25`。未跟踪、没有关节数据或任一关节缺失时，不发布该侧手部消息；不发送空数组，不压缩数组，也不以零位姿填充。发布器和话题仍然存在，恢复完整跟踪后继续发布。接收端应根据时间戳判断数据是否过期。
