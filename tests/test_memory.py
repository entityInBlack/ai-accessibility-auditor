import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.fixer import memory


def _files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


class MemoryGuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("_CGROUP", "_PROC"):
            patcher = mock.patch.object(memory, name, self.root)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("MEMORY_LIMIT_MB", None)

    def test_limit_comes_from_the_container(self):
        _files(self.root, {"memory.max": "536870912\n"})
        self.assertEqual(memory.limit_mb(), 512)

    def test_no_limit_means_no_guard(self):
        for content in (None, "max\n"):
            if content:
                _files(self.root, {"memory.max": content})
            self.assertIsNone(memory.limit_mb())
            with memory.MemoryGuard() as guard:
                self.assertIsNone(guard._thread)

    def test_memory_is_tight_well_before_the_limit(self):
        _files(self.root, {"memory.max": str(512 * 2**20)})
        for used, tight in ((250, False), (350, True)):
            stat = f"anon {used * 2**20}\nshmem 0\nkernel 0\n"
            _files(self.root, {"memory.stat": stat})
            with memory.MemoryGuard() as guard:
                self.assertEqual(guard.tight(), tight)
        self.assertFalse(memory.MemoryGuard().tight())

    def test_only_this_programs_renderers_are_found(self):
        me = os.getpid()
        tree = {  # pid: (parent, command)
            10: (me, "node driver"),
            11: (10, "chrome"),
            12: (11, "chrome\0--type=renderer"),
            13: (11, "chrome\0--type=gpu-process"),
            99: (1, "chrome\0--type=renderer"),  # someone else's browser
        }
        for pid, (parent, command) in tree.items():
            _files(self.root, {
                f"{pid}/stat": f"{pid} (a name) S {parent} 0",
                f"{pid}/cmdline": command,
            })
        self.assertEqual(memory._page_processes(), [12])

    def _watch(self, anon_mb: int) -> tuple[bool, mock.Mock]:
        _files(self.root, {
            "memory.max": str(512 * 2**20),
            "memory.stat": f"anon {anon_mb * 2**20}\nfile 999999999\nshmem 0\n",
        })
        with (
            mock.patch.object(memory, "_page_processes", return_value=[12]),
            mock.patch.object(memory.os, "kill") as kill,
            mock.patch.object(memory.signal, "SIGKILL", 9, create=True),
            memory.MemoryGuard() as guard,
        ):
            guard._done.wait(0.2)
        return guard.tripped, kill

    def test_page_is_crashed_close_to_the_limit(self):
        tripped, kill = self._watch(500)
        self.assertTrue(tripped)
        kill.assert_called_with(12, 9)

    def test_page_is_left_alone_below_it(self):
        tripped, kill = self._watch(400)
        self.assertFalse(tripped)
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
