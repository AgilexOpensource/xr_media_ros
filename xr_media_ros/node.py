"""ROS 2 bridge for XR poses, controls, and WebRTC media."""

import json
import logging
import os
import re
import signal
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import numpy as np
import rclpy
from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
from geometry_msgs.msg import Pose, PoseArray, TransformStamped
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from rclpy.exceptions import ParameterUninitializedException
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage, Image, Joy
from std_msgs.msg import Float32MultiArray, String
from tf2_ros import TransformBroadcaster
from xr_media import AudioFrame, HandInput, MediaServerConfig, RigidPose, XrMediaServer
from xr_media.cli import _CaptureControl, _capture_worker, _open_capture, _video_test
from xr_media.paths import tls_dir

from .hand_joints import HAND_JOINT_NAMES
from .image_adapter import frame_to_image, image_to_frame, stamp_ns

try:
    from audio_common_msgs.msg import AudioData
except ImportError:  # Optional until an audio topic is configured.
    AudioData = None


def _prefix(value: str) -> str:
    value = str(value).strip().rstrip("/")
    if not value:
        return "/xr_media"
    return value if value.startswith("/") else "/" + value


class _RosLogHandler(logging.Handler):
    """Send SDK video logs (stalls, resumes, rejected inputs) to the node's ROS logger."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.ros_logger = None

    def emit(self, record: logging.LogRecord) -> None:
        if self.ros_logger is None:
            return
        message = self.format(record)
        if record.levelno >= logging.ERROR:
            self.ros_logger.error(message)
        elif record.levelno >= logging.WARNING:
            self.ros_logger.warning(message)
        else:
            self.ros_logger.info(message)


_SDK_LOG_HANDLER = _RosLogHandler()


def _forward_sdk_logs(ros_logger) -> None:
    sdk_logger = logging.getLogger("xr_media.media.video")
    _SDK_LOG_HANDLER.ros_logger = ros_logger
    if _SDK_LOG_HANDLER not in sdk_logger.handlers:
        sdk_logger.addHandler(_SDK_LOG_HANDLER)
        sdk_logger.setLevel(logging.INFO)
        sdk_logger.propagate = False


class TlsCertificateError(FileNotFoundError):
    """The TLS certificate or key is missing; WebXR needs HTTPS, so the node does not start."""


def _tls_files(cert: str, key: str):
    if bool(cert) != bool(key):
        raise ValueError("server.cert_path and server.key_path must be set together")
    if cert:
        paths = (Path(cert).expanduser(), Path(key).expanduser())
    else:
        paths = (tls_dir() / "cert.pem", tls_dir() / "key.pem")
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise TlsCertificateError(
            "TLS certificate not found: %s. WebXR requires HTTPS, so the node does not fall back to "
            "HTTP. Create the default certificate with `xr_media --init-certs`, or set "
            "server.cert_path and server.key_path." % ", ".join(missing)
        )
    return paths


class XrMediaNode(Node):
    """Serve ROS camera streams and publish browser WebXR data."""

    def __init__(self) -> None:
        super().__init__(
            "xr_media_node", automatically_declare_parameters_from_overrides=True
        )
        self._declare_parameters()
        max_clients = self.get_parameter("server.max_clients").value
        if type(max_clients) is not int or max_clients < 1:
            raise ValueError("server.max_clients must be a positive integer")
        cert, key = _tls_files(str(self.get_parameter("server.cert_path").value),
                               str(self.get_parameter("server.key_path").value))
        video_timeout = self.get_parameter("media.video_timeout").value
        if type(video_timeout) not in (int, float) or video_timeout < 0:
            raise ValueError("media.video_timeout must be a non-negative number of seconds")
        if not hasattr(XrMediaServer, "push_compressed_frame"):
            raise RuntimeError(
                "installed xr_media SDK is too old: push_compressed_frame() is missing; "
                "reinstall xr_media from its main branch"
            )
        _forward_sdk_logs(self.get_logger())
        self._media_group = MutuallyExclusiveCallbackGroup()
        self._conversion_errors = 0
        self._xr_samples = 0
        self._prefix = _prefix(self.get_parameter("topic_prefix").value)
        frame_prefix = self._prefix.lstrip("/")
        self._world_frame = "world"
        self._frames = {
            "headset": f"{frame_prefix}/headset",
            "left_controller": f"{frame_prefix}/left_controller",
            "right_controller": f"{frame_prefix}/right_controller",
        }
        self._video_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=2,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        self._hand_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        publish_tf = self.get_parameter("publish_tf").value
        if type(publish_tf) is not bool:
            raise ValueError("publish_tf must be a boolean")
        self._tf = TransformBroadcaster(self) if publish_tf else None
        self._transform_publishers = {
            role: self.create_publisher(
                TransformStamped, f"{self._prefix}/{role}/transform", 10
            ) for role in self._frames
        }
        self._joy_publishers = {
            role: self.create_publisher(Joy, f"{self._prefix}/{role}/buttons", 10)
            for role in ("left_controller", "right_controller")
        }
        self._hand_publishers = {
            side: self.create_publisher(
                PoseArray, f"{self._prefix}/{side}_controller/hand", self._hand_qos
            )
            for side in ("left", "right")
        }
        self._status_publisher = self.create_publisher(
            String, f"{self._prefix}/status", 10
        )

        config = MediaServerConfig(
            host=str(self.get_parameter("server.host").value).strip() or "0.0.0.0",
            port=int(self.get_parameter("server.port").value),
            codec="h264",
            max_clients=max_clients,
            cert_path=cert,
            key_path=key,
            video_stall_timeout=float(video_timeout),
        )
        self._server = XrMediaServer(
            config,
            on_xr=self._on_xr,
        )
        self._source_stop = threading.Event()
        self._source_workers = []
        self._source_captures = []
        try:
            self._server.start_background()
            # Not self._subscriptions: rclpy's Node keeps its own subscription list under that name.
            self._media_subscriptions = self._create_media_endpoints()
            self._haptic_subscriptions = [
                self.create_subscription(
                    Float32MultiArray, f"{self._prefix}/{side}_controller/haptic",
                    lambda msg, s=side: self._on_haptic(s, msg), 10,
                ) for side in ("left", "right")
            ]
            for worker in self._source_workers:
                worker.start()
        except Exception:
            self._stop_sources()
            self._server.stop_background()
            raise
        self._timer = self.create_timer(1.0, self._publish_status)
        for url in self._server.page_urls:
            self.get_logger().info("Open in headset browser: %s" % url)

    def _declare_parameters(self) -> None:
        defaults = {
            "topic_prefix": "/xr_media",
            "publish_tf": False,
            "server.host": "0.0.0.0",
            "server.port": 9443,
            "server.max_clients": 1,
            "server.cert_path": "",
            "server.key_path": "",
            "media.video_timeout": 2.0,
        }
        for name, value in defaults.items():
            if not self.has_parameter(name):
                self.declare_parameter(name, value)
        if not self.has_parameter("media.best_effort_topics"):
            # Declared by type: Humble cannot infer a type from an empty list default.
            self.declare_parameter("media.best_effort_topics", Parameter.Type.STRING_ARRAY)

    def _best_effort_topics(self) -> set:
        try:
            topics = self.get_parameter("media.best_effort_topics").value
        except ParameterUninitializedException:
            return set()  # omitted, or ``[]`` in YAML
        if any(not str(topic).startswith("/") for topic in topics):
            raise ValueError("media.best_effort_topics entries must be absolute ROS topics")
        return set(topics)

    @staticmethod
    def _stream_id(category: str, topic: str) -> str:
        suffix = re.sub(r"[^A-Za-z0-9_-]+", "_", topic).strip("_") or "main"
        return "%s_%s" % (category, suffix)

    def _topics(self, name: str, output: bool = False):
        parameters = self.get_parameters_by_prefix("media." + name)
        items = [(label, str(parameter.value)) for label, parameter in parameters.items()]
        if any(not topic.strip("/") for _label, topic in items):
            raise ValueError("media.%s topics cannot be empty" % name)
        if output:
            items = [(label, self._output_topic(topic)) for label, topic in items]
        topics = [topic for _label, topic in items]
        if len(topics) != len(set(topics)):
            raise ValueError("media.%s topics must be unique" % name)
        stream_topics = {}
        for topic in topics:
            stream_id = self._stream_id(name, topic)
            if stream_id in stream_topics:
                raise ValueError(
                    "media.%s stream ID collision: %s and %s map to %s"
                    % (name, stream_topics[stream_id], topic, stream_id)
                )
            stream_topics[stream_id] = topic
        if any(
            not topic.startswith("/") and not (
                name == "video_input" and (
                    topic == "video_test"
                    or (topic.startswith("video_file:") and bool(topic[11:]))
                    or (topic.startswith("camera:") and topic[7:].isdigit())
                )
            ) for topic in topics
        ):
            raise ValueError("media.%s entries must be absolute ROS topics" % name)
        return items

    def _output_topic(self, topic: str) -> str:
        absolute = _prefix(topic)
        if absolute == self._prefix or absolute.startswith(self._prefix + "/"):
            return absolute
        return self._prefix + "/" + topic.strip("/")

    def _create_media_endpoints(self):
        subscriptions = []
        self._video_inputs = {}
        best_effort_topics = self._best_effort_topics()
        for label, topic in self._topics("video_input"):
            stream_id = self._stream_id("video_input", topic)
            if not topic.startswith("/"):
                self._create_source(stream_id, label, topic)
                continue
            self._server.register_video_stream(stream_id, label, kind="ros")
            compressed = self._is_compressed_topic(topic)
            state = SimpleNamespace(
                topic=topic,
                message_type=CompressedImage if compressed else Image,
                callback=lambda msg, sid=stream_id, lab=label, c=compressed: self._push_video(
                    msg, sid, lab, c
                ),
                reliable=False,
                forced_best_effort=topic in best_effort_topics,
                subscription=None,
            )
            self._video_inputs[stream_id] = state
            self._match_video_reliability(state)

        self._video_publishers = {}
        for label, topic in self._topics("video_output", output=True):
            stream_id = self._stream_id("video_output", topic)
            self._video_publishers[stream_id] = self.create_publisher(
                Image, topic, self._video_qos
            )
            self._server.register_browser_input(stream_id, "video", label)
        if self._video_publishers:
            self._server.add_video_listener(self._publish_video)
        if self._video_inputs:
            # Publishers may start, stop or change after this node; recheck their QoS.
            self._video_qos_timer = self.create_timer(
                1.0, self._match_video_qos, callback_group=self._media_group
            )

        audio_input = self._topics("audio_input")
        audio_output = self._topics("audio_output", output=True)
        if (audio_input or audio_output) and AudioData is None:
            raise RuntimeError("audio topics require audio_common_msgs")
        for label, topic in audio_input:
            stream_id = self._stream_id("audio_input", topic)
            self._server.register_audio_stream(stream_id, label, "ros")
            subscriptions.append(
                self.create_subscription(
                    AudioData,
                    topic,
                    lambda msg, sid=stream_id, lab=label: self._push_audio(
                        msg, sid, lab
                    ),
                    10,
                    callback_group=self._media_group,
                )
            )

        self._audio_publishers = {}
        for label, topic in audio_output:
            stream_id = self._stream_id("audio_output", topic)
            self._audio_publishers[stream_id] = self.create_publisher(
                AudioData, topic, 10
            )
            self._server.register_browser_input(stream_id, "audio", label)
        if self._audio_publishers:
            self._server.add_audio_listener(self._publish_audio)
        return subscriptions

    def _create_source(self, stream_id, label, source):
        defaults = SimpleNamespace(width=640, height=480)
        if source == "video_test":
            self._server.register_video_stream(stream_id, label, kind="video_test")
            target = _video_test
            arguments = (self._server, self._source_stop, defaults.width,
                         defaults.height, stream_id, label)
        else:
            capture, kind, fps = _open_capture(source, {}, defaults)
            self._source_captures.append(capture)
            control = _CaptureControl(capture, kind)
            self._server.register_video_stream(
                stream_id, label, kind=kind,
                on_control=control.control if kind == "file" else None,
            )
            if kind == "file":
                self._server.set_stream_playback(stream_id, **control.snapshot())
            target = _capture_worker
            arguments = (self._server, self._source_stop, capture, stream_id,
                         label, kind, fps, control)
        self._source_workers.append(threading.Thread(
            target=target, args=arguments, daemon=True,
        ))

    def _stop_sources(self):
        self._source_stop.set()
        for worker in self._source_workers:
            if worker.ident is not None:
                worker.join(timeout=2.0)
        for capture in self._source_captures:
            capture.release()
        self._source_captures.clear()

    def _publishers_reliable(self, topic: str) -> Optional[bool]:
        """Whether every publisher of ``topic`` offers Reliable, as ``ros2 topic echo`` decides.

        Returns ``None`` when the topic has no publisher yet.
        """
        publishers = self.get_publishers_info_by_topic(topic)
        if not publishers:
            return None
        return all(
            info.qos_profile.reliability == ReliabilityPolicy.RELIABLE for info in publishers
        )

    def _match_video_reliability(self, state) -> None:
        """(Re)subscribe a ROS video input with Reliable when all its publishers offer it.

        Topics listed in ``media.best_effort_topics`` always use Best Effort.

        Best Effort reaches every publisher but loses whole raw frames when one UDP fragment
        is dropped; Reliable resends fragments and keeps the publisher's frame rate.
        """
        reliable = False if state.forced_best_effort else self._publishers_reliable(state.topic)
        if state.subscription is not None and reliable in (None, state.reliable):
            # Without publishers keep the current subscription, so a restarting driver
            # does not cause a resubscription cycle.
            return
        reliable = bool(reliable)
        if state.subscription is not None:
            self.destroy_subscription(state.subscription)
        self.get_logger().info(
            "subscribing %s with %s"
            % (state.topic, "Best Effort (media.best_effort_topics)" if state.forced_best_effort
               else "Reliable to match its publishers" if reliable
               else "Best Effort to match its publishers")
        )
        qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=self._video_qos.depth,
            reliability=ReliabilityPolicy.RELIABLE if reliable else ReliabilityPolicy.BEST_EFFORT,
            durability=DurabilityPolicy.VOLATILE,
        )
        state.subscription = self.create_subscription(
            state.message_type, state.topic, state.callback, qos,
            callback_group=self._media_group,
        )
        state.reliable = reliable

    def _match_video_qos(self) -> None:
        for state in self._video_inputs.values():
            self._match_video_reliability(state)

    @staticmethod
    def _is_compressed_topic(topic: str) -> bool:
        """``sensor_msgs/CompressedImage`` for image_transport names such as ``.../compressed``."""
        name = topic.rstrip("/").rsplit("/", 1)[-1]
        return name == "compressed" or name.endswith("_compress")

    def _push_video(self, message, stream_id: str, label: str, compressed: bool = False) -> None:
        # Only pixels and the header stamp go to the SDK; it detects stalls and rejects bad input.
        if compressed:
            pushed = self._server.push_compressed_frame(
                message.data, stream_id, label, stamp_ns(message)
            )
        else:
            try:
                pushed = self._server.push_video_frame(image_to_frame(message), stream_id, label)
            except (TypeError, ValueError) as exc:
                self._server.reject_video_stream(stream_id, str(exc))
                pushed = False
        if not pushed:
            self._conversion_errors += 1

    def _publish_video(self, stream_id: str, frame) -> None:
        publisher = self._video_publishers.get(stream_id)
        if publisher is not None:
            publisher.publish(frame_to_image(frame, Image))

    def _push_audio(self, message, stream_id: str, label: str) -> None:
        raw = bytes(message.data)
        if not raw:
            self.get_logger().warning("dropping empty PCM from %s" % stream_id)
            return
        if len(raw) % 2:
            self.get_logger().warning("dropping odd-length PCM from %s" % stream_id)
            return
        samples = np.frombuffer(raw, dtype="<i2").copy()
        self._server.push_audio_frame(AudioFrame(samples, 16000, 1, 0), stream_id, label)

    def _publish_audio(self, stream_id: str, frame: AudioFrame) -> None:
        publisher = self._audio_publishers.get(stream_id)
        if publisher is not None:
            message = AudioData()
            message.data = np.asarray(frame.data, dtype="<i2").tobytes()
            publisher.publish(message)

    def _on_xr(self, sample) -> None:
        self._xr_samples += 1
        stamp = self.get_clock().now().to_msg()
        transforms = []
        if sample.hmd_tracked:
            transforms.append(self._publish_transform(
                stamp,
                self._world_frame,
                self._frames["headset"],
                sample.hmd,
                "headset",
            ))
        for side, hand, role in (
            ("left", sample.left, "left_controller"),
            ("right", sample.right, "right_controller"),
        ):
            if not hand.tracked:
                self._maybe_publish_hand(stamp, side, {}, tracked=False)
                continue
            transforms.append(self._publish_transform(
                stamp,
                self._world_frame,
                self._frames[role],
                hand.pose,
                role,
            ))
            publisher = self._joy_publishers.get(role)
            if publisher is not None:
                publisher.publish(self._joy(stamp, self._frames[role], hand.input))
            self._maybe_publish_hand(stamp, side, hand.joints)
        if transforms and self._tf is not None:
            self._tf.sendTransform(transforms)

    def _maybe_publish_hand(self, stamp, side: str, joints, tracked: bool = True) -> None:
        if not tracked or not all(name in joints for name in HAND_JOINT_NAMES):
            return
        message = PoseArray()
        message.header.stamp = stamp
        message.header.frame_id = self._world_frame
        for name in HAND_JOINT_NAMES:
            pose = joints[name]
            joint = Pose()
            joint.position.x = pose.px
            joint.position.y = pose.py
            joint.position.z = pose.pz
            joint.orientation.x = pose.qx
            joint.orientation.y = pose.qy
            joint.orientation.z = pose.qz
            joint.orientation.w = pose.qw
            message.poses.append(joint)
        self._hand_publishers[side].publish(message)

    def _publish_transform(
        self,
        stamp,
        parent: str,
        child: str,
        pose: RigidPose,
        role: str,
    ) -> TransformStamped:
        message = TransformStamped()
        message.header.stamp = stamp
        message.header.frame_id = parent
        message.child_frame_id = child
        message.transform.translation.x = pose.px
        message.transform.translation.y = pose.py
        message.transform.translation.z = pose.pz
        message.transform.rotation.x = pose.qx
        message.transform.rotation.y = pose.qy
        message.transform.rotation.z = pose.qz
        message.transform.rotation.w = pose.qw
        self._transform_publishers[role].publish(message)
        return message

    def _joy(self, stamp, frame_id: str, value: HandInput) -> Joy:
        message = Joy()
        message.header.stamp, message.header.frame_id = stamp, frame_id
        message.axes = [
            value.stick_x,
            value.stick_y,
            value.trigger_analog,
            value.grip_analog,
        ]
        message.buttons = [
            int(value.trigger_pressed),
            int(value.grip_pressed),
            int(value.stick_clicked),
            int(value.face_primary),
            int(value.face_secondary),
        ]
        return message

    def _on_haptic(self, side: str, msg: Float32MultiArray) -> None:
        """``data = [intensity 0-1, duration_ms]`` pulses that controller once."""
        try:
            if len(msg.data) != 2:
                raise ValueError("haptic data must be [intensity, duration_ms]")
            self._server.send_haptic(side, msg.data[0], msg.data[1])
        except ValueError as exc:
            self.get_logger().warn("%s haptic ignored: %s" % (side, exc), throttle_duration_sec=5.0)

    def _publish_status(self) -> None:
        status = self._server.get_stats().__dict__.copy()
        status.update(self._server.get_xr_stats())
        status.update(conversion_errors=self._conversion_errors, xr_samples=self._xr_samples)
        message = String()
        message.data = json.dumps(status, separators=(",", ":"))
        self._status_publisher.publish(message)

    def destroy_node(self) -> bool:
        """Stop the ROS media sources and the media server, then destroy the node."""
        self._stop_sources()
        self._server.stop_background()
        return super().destroy_node()


def _apply_fastdds_profile(environ) -> None:
    """Point Fast DDS at the shipped UDP-only profile unless a profile is already exported.

    With ``ROS_LOCALHOST_ONLY=1``, rmw_fastrtps adds a shared-memory transport on top of the
    profile, so raw frames bypass the profile's UDP receive buffer. The shipped profile is
    loopback-only already, so the variable is dropped for this process only.
    """
    if "FASTRTPS_DEFAULT_PROFILES_FILE" in environ:
        return
    try:
        share = get_package_share_directory("xr_media_ros")
    except PackageNotFoundError:
        return
    environ["FASTRTPS_DEFAULT_PROFILES_FILE"] = os.path.join(share, "config", "fastdds_udp.xml")
    # Other RMWs ignore the profile and still need ROS_LOCALHOST_ONLY to stay on loopback.
    if environ.get("RMW_IMPLEMENTATION", "rmw_fastrtps_cpp") == "rmw_fastrtps_cpp":
        environ.pop("ROS_LOCALHOST_ONLY", None)


def main(args: Optional[list] = None) -> None:
    """Run ``xr_media_node`` on a multi-threaded executor; exits with status 1 on a TLS certificate error."""
    _apply_fastdds_profile(os.environ)
    rclpy.init(args=args)
    node = None
    executor = None
    exit_code = 0
    try:
        node = XrMediaNode()
        node.get_logger().info(
            f"Fast DDS profile: {os.environ.get('FASTRTPS_DEFAULT_PROFILES_FILE', 'default')}"
        )
        executor = MultiThreadedExecutor()
        executor.add_node(node)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except TlsCertificateError as exc:
        rclpy.logging.get_logger("xr_media_node").fatal(str(exc))
        exit_code = 1
    finally:
        # ros2 launch can deliver a second SIGINT (terminal + launch); don't let it abort cleanup.
        # SIGTERM/SIGKILL escalation from launch still applies if cleanup hangs.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            try:
                if executor is not None:
                    executor.shutdown()
            finally:
                if node is not None:
                    node.destroy_node()
        finally:
            rclpy.try_shutdown()
    if exit_code:
        raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
