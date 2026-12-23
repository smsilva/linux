"""dic: removes the local images in batches through containerd, and never a container, a volume or an image one uses."""
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "dic"
IMAGES = """sha256:01 localhost:5111/nereus-api:1
sha256:02 busybox:1.37
sha256:03 zulip/zulip-postgresql:14
sha256:04 zulip/zulip-server:13
sha256:05 ghcr.io/example/tool:2
sha256:06 python:<none>
sha256:07 ubuntu:24.04
sha256:08 example/app:3
"""
DOCKER = """#!/bin/bash
echo "docker $*" >> "${CALLS}"
case "${1} ${2}" in
  "ps --all") [[ -z "${PS_FAILS}" ]] || exit 1; echo c1 ;;
  "inspect --format") echo sha256:04 ;;
  "image ls") [[ "$*" == *--format* ]] && cat "${IMAGES}" ;;
esac
exit 0
"""
SUDO = """#!/bin/bash
echo "sudo $*" >> "${CALLS}"
"""


class Dic(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.work = pathlib.Path(folder.name)
    self.calls = self.work / "calls"
    self.calls.write_text("")
    self.images = self.work / "images"
    self.images.write_text(IMAGES)
    for name, text in (("docker", DOCKER), ("sudo", SUDO)):
      (self.work / name).write_text(text)
      (self.work / name).chmod(0o755)

  def dic(self, *arguments, **environment):
    result = subprocess.run([SCRIPT, *arguments], capture_output=True, text=True, env={
      "PATH": f"{self.work}:{os.environ['PATH']}", "CALLS": str(self.calls), "IMAGES": str(self.images), **environment,
    })
    return result, self.calls.read_text().splitlines()

  def removed(self, calls):
    prefix = "sudo ctr --namespace moby images rm "
    return [call.removeprefix(prefix).split() for call in calls if call.startswith("sudo ")]

  def test_the_images_go_in_one_call_by_their_full_names(self):
    result, calls = self.dic()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.removed(calls), [[
      "localhost:5111/nereus-api:1", "docker.io/library/busybox:1.37", "ghcr.io/example/tool:2",
      "docker.io/example/app:3",
    ]])

  def test_many_images_are_split_in_batches_of_500(self):
    self.images.write_text("".join(f"sha256:{n} localhost:5111/x:{n}\n" for n in range(1001)))
    _, calls = self.dic()
    self.assertEqual([len(batch) for batch in self.removed(calls)], [500, 500, 1])

  def test_no_container_and_no_volume_is_removed(self):
    _, calls = self.dic()
    for call in calls:
      self.assertNotRegex(call, r"docker (system|volume|container|rm)\b")

  def test_nothing_is_removed_when_the_containers_cannot_be_read(self):
    result, calls = self.dic(PS_FAILS="yes")
    self.assertNotEqual(result.returncode, 0)
    self.assertEqual(self.removed(calls), [])

  def test_a_dry_run_only_lists(self):
    result, calls = self.dic("--dry-run")
    self.assertIn("docker.io/library/busybox:1.37", result.stdout.splitlines())
    self.assertEqual(self.removed(calls), [])
    self.assertFalse([call for call in calls if "prune" in call])


if __name__ == "__main__":
  unittest.main()
