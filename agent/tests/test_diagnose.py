"""Offline unit tests for ROS Doctor diagnosis core + Nebius wiring.

Run:  python -m unittest discover -s tests -v
  or: python -m pytest tests -q

No network access and no API keys are required: the Nebius client is
replaced with a recording fake.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import diagnose as dx
import nebius


def ids(text):
    return [m.rule_id for m in dx.match_rules(text)]


class TestRuleHits(unittest.TestCase):
    def test_gpg_key(self):
        text = ("W: GPG error: http://packages.ros.org/ros/ubuntu jammy InRelease: "
                "The following signatures couldn't be verified because the public "
                "key is not available: NO_PUBKEY F42ED6FBAB17C654")
        self.assertIn("gpg-key", ids(text))

    def test_not_sourced(self):
        self.assertIn("not-sourced", ids("bash: ros2: command not found"))

    def test_python_module(self):
        text = "ModuleNotFoundError: No module named 'rclpy'"
        self.assertIn("python-module", ids(text))

    def test_tf_error_not_build_error(self):
        # "Could not find a connection" must hit tf, not the build rule
        # (build rule carries a negative lookahead for exactly this).
        text = ('LookupException: "base_link" passed to lookupTransform argument '
                'target_frame does not exist. Could not find a connection '
                'between "odom" and "base_link"')
        got = ids(text)
        self.assertIn("tf-error", got)
        self.assertNotIn("build-error", got)

    def test_build_error(self):
        text = ("CMake Error at CMakeLists.txt:12 (find_package):\n"
                "  Could NOT find ament_cmake (missing: ament_cmake_DIR)")
        self.assertIn("build-error", ids(text))

    def test_master_refused(self):
        text = ("[ERROR] [rospy.internal]: Unable to communicate with master! "
                "Connection refused (errno 111) to 127.0.0.1:11311")
        self.assertIn("master-refused", ids(text))

    def test_apt_package_not_found(self):
        text = "E: Unable to locate package ros-humble-foo"
        self.assertIn("apt-package-not-found", ids(text))

    def test_rosdep_fail(self):
        text = "ERROR: the following packages/stacks could not have their rosdep keys resolved"
        self.assertIn("rosdep-fail", ids(text))

    def test_severity_ordering(self):
        # slow-mirror-disk (low) + not-sourced (high): high must come first.
        text = ("No space left on device\n"
                "bash: colcon: command not found")
        matches = dx.match_rules(text)
        self.assertEqual(matches[0].rule_id, "not-sourced")
        self.assertEqual(matches[0].severity, "high")

    def test_all_thirteen_rules_present(self):
        self.assertEqual(len(dx.RULES), 13)


class TestFallbackAndFormat(unittest.TestCase):
    def test_fallback_on_unrelated_text(self):
        diag = dx.diagnose("The weather in Beijing is sunny today.")
        self.assertTrue(diag.fallback)
        self.assertTrue(diag.needs_llm)
        out = dx.format_diagnosis(diag, lang="en")
        self.assertIn("troubleshooting checklist", out)
        self.assertIn("rosdep", out)

    def test_empty_text(self):
        diag = dx.diagnose("")
        self.assertTrue(diag.fallback)
        self.assertIn("Paste a ROS", dx.format_diagnosis(diag, lang="en"))

    def test_chinese_format(self):
        diag = dx.diagnose("bash: ros2: command not found")
        out = dx.format_diagnosis(diag, lang="zh")
        self.assertIn("诊断结果", out)
        self.assertIn("修复步骤", out)

    def test_detect_lang(self):
        self.assertEqual(dx.detect_lang("我的 ROS 报错了"), "zh")
        self.assertEqual(dx.detect_lang("my ROS broke"), "en")

    def test_confident_match_needs_no_llm(self):
        diag = dx.diagnose("NO_PUBKEY F42ED6FBAB17C654 GPG error: signature verification failed")
        self.assertFalse(diag.needs_llm)


class FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)

        class Msg:
            content = "Likely cause: stale apt metadata. Run `sudo apt update`."

        class Choice:
            message = Msg()

        class Resp:
            choices = [Choice()]

        return Resp()


class FakeClient:
    def __init__(self):
        self.chat = mock.Mock()
        self.chat.completions = FakeCompletions()


class TestNebiusWiring(unittest.TestCase):
    def test_request_construction_with_mock(self):
        fake = FakeClient()
        out = nebius.supplementary_diagnosis(
            "some weird ROS error", rule_summary="No rule matched.",
            lang="en", client=fake,
        )
        self.assertIn("apt update", out)
        self.assertEqual(len(fake.chat.completions.calls), 1)
        kwargs = fake.chat.completions.calls[0]
        self.assertEqual(kwargs["model"], nebius.DEFAULT_MODEL)
        messages = kwargs["messages"]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("ROS Doctor", messages[0]["content"])
        self.assertIn("some weird ROS error", messages[1]["content"])
        self.assertIn("No rule matched.", messages[1]["content"])

    def test_base_url_and_model_constants(self):
        self.assertEqual(
            nebius.NEBIUS_BASE_URL, "https://api.tokenfactory.nebius.com/v1/"
        )
        self.assertIn("Llama", nebius.DEFAULT_MODEL)

    def test_model_env_override(self):
        with mock.patch.dict(os.environ, {"NEBIUS_MODEL": "custom/model-x"}):
            self.assertEqual(nebius.get_model(), "custom/model-x")

    def test_no_key_returns_none(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(nebius.supplementary_diagnosis("err"))

    def test_chinese_system_prompt(self):
        msgs = nebius.build_messages("报错文本", "", lang="zh")
        self.assertIn("ROS Doctor", msgs[0]["content"])
        self.assertIn("报错文本", msgs[1]["content"])


if __name__ == "__main__":
    unittest.main()
