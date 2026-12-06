from array import array
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from rclpy.qos import ReliabilityPolicy

from xr_media_ros.node import XrMediaNode


@pytest.mark.parametrize("data", [b"", b"\x01"])
def test_invalid_audio_is_dropped(data):
    node = Mock()
    XrMediaNode._push_audio(node, SimpleNamespace(data=data), "sound", "Sound")
    node._server.push_audio_frame.assert_not_called()
    node.get_logger.return_value.warning.assert_called_once()


def test_valid_audio_is_forwarded():
    node = Mock()
    XrMediaNode._push_audio(node, SimpleNamespace(data=b"\x01\x00\xff\xff"), "sound", "Sound")
    frame, stream_id, label = node._server.push_audio_frame.call_args.args
    np.testing.assert_array_equal(frame.data, [1, -1])
    assert (stream_id, label) == ("sound", "Sound")
    node.get_logger.return_value.warning.assert_not_called()


@pytest.mark.parametrize("category", ["video_input", "video_output", "audio_input", "audio_output"])
def test_colliding_stream_ids_are_rejected(category):
    node = Mock()
    node._stream_id = XrMediaNode._stream_id
    node._output_topic.side_effect = lambda topic: "/xr_media" + topic
    node.get_parameters_by_prefix.return_value = {
        "first": SimpleNamespace(value="/camera/front"),
        "second": SimpleNamespace(value="/camera_front"),
    }
    with pytest.raises(ValueError, match="stream ID collision"):
        XrMediaNode._topics(node, category, output=category.endswith("output"))


def test_existing_noncolliding_stream_ids_are_unchanged():
    assert XrMediaNode._stream_id("video_input", "/xr_media/camera") == "video_input_xr_media_camera"
    node = Mock()
    node._stream_id = XrMediaNode._stream_id
    node.get_parameters_by_prefix.return_value = {
        "front": SimpleNamespace(value="/camera/front"),
        "rear": SimpleNamespace(value="/camera/rear"),
    }
    assert XrMediaNode._topics(node, "video_input") == [
        ("front", "/camera/front"), ("rear", "/camera/rear"),
    ]


@pytest.mark.parametrize("topic,compressed", [
    ("/camera/color/image_rect_raw", False),
    ("/camera/color/image_rect_raw/compressed", True),
    ("/camera/color/image_rect_raw/vaapi_compress", True),
    ("/camera/compressed_depth", False),
])
def test_compressed_topics_are_detected_by_name(topic, compressed):
    assert XrMediaNode._is_compressed_topic(topic) is compressed


def test_compressed_messages_go_to_the_sdk_decoder():
    node = Mock()
    node._conversion_errors = 0
    data = array("B", b"\xff\xd8\xffjpeg")
    message = SimpleNamespace(
        data=data, header=SimpleNamespace(stamp=SimpleNamespace(sec=2, nanosec=5)),
    )
    node._server.push_compressed_frame.return_value = False
    XrMediaNode._push_video(node, message, "cam", "Cam", True)
    node._server.push_compressed_frame.assert_called_once_with(data, "cam", "Cam", 2_000_000_005)
    assert node._conversion_errors == 1


def test_unconvertible_raw_image_rejects_the_stream():
    node = Mock()
    node._conversion_errors = 0
    XrMediaNode._push_video(node, SimpleNamespace(encoding="16UC1"), "cam", "Cam")
    node._server.reject_video_stream.assert_called_once_with(
        "cam", "unsupported ROS image encoding: 16UC1"
    )
    node._server.push_video_frame.assert_not_called()
    assert node._conversion_errors == 1


def _qos_node(publishers):
    node = Mock()
    node._video_qos.depth = 2
    node.get_publishers_info_by_topic.side_effect = lambda topic: publishers
    node._publishers_reliable = lambda topic: XrMediaNode._publishers_reliable(node, topic)
    state = SimpleNamespace(topic="/cam", message_type=object, callback=None,
                            reliable=False, forced_best_effort=False, subscription=None)
    return node, state


def _publisher(reliability):
    return SimpleNamespace(qos_profile=SimpleNamespace(reliability=reliability))


def _subscribed_reliability(node):
    return node.create_subscription.call_args.args[3].reliability


def test_video_input_matches_all_reliable_publishers():
    publishers = [_publisher(ReliabilityPolicy.RELIABLE)]
    node, state = _qos_node(publishers)
    XrMediaNode._match_video_reliability(node, state)
    assert _subscribed_reliability(node) == ReliabilityPolicy.RELIABLE

    # Unchanged publishers keep the subscription.
    XrMediaNode._match_video_reliability(node, state)
    assert node.create_subscription.call_count == 1

    # A Best Effort publisher joins: Reliable would not reach it.
    publishers.append(_publisher(ReliabilityPolicy.BEST_EFFORT))
    XrMediaNode._match_video_reliability(node, state)
    node.destroy_subscription.assert_called_once()
    assert _subscribed_reliability(node) == ReliabilityPolicy.BEST_EFFORT


def test_video_input_without_publishers_starts_best_effort_and_is_kept():
    publishers = []
    node, state = _qos_node(publishers)
    XrMediaNode._match_video_reliability(node, state)
    assert _subscribed_reliability(node) == ReliabilityPolicy.BEST_EFFORT

    publishers.append(_publisher(ReliabilityPolicy.RELIABLE))
    XrMediaNode._match_video_reliability(node, state)
    assert _subscribed_reliability(node) == ReliabilityPolicy.RELIABLE

    publishers.clear()
    XrMediaNode._match_video_reliability(node, state)
    assert node.create_subscription.call_count == 2


def test_forced_best_effort_topic_ignores_reliable_publishers():
    node, state = _qos_node([_publisher(ReliabilityPolicy.RELIABLE)])
    state.forced_best_effort = True
    XrMediaNode._match_video_reliability(node, state)
    XrMediaNode._match_video_reliability(node, state)
    assert node.create_subscription.call_count == 1
    assert _subscribed_reliability(node) == ReliabilityPolicy.BEST_EFFORT
    node.get_publishers_info_by_topic.assert_not_called()
