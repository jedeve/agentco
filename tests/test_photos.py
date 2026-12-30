"""Photos people say they will send: uploaded later, from the web."""
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import news  # noqa: E402
from test_added_channels import restart  # noqa: E402
from test_feeds import world  # noqa: E402
from test_world import run  # noqa: E402

PROMISE = "I'll try to catch one when he's asleep. [[PHOTO: sleeping tabby cat]]"


def setup(answer=PROMISE, **settings):
    w, said, llm = world(answer=answer, share_chance=0.0, **settings)
    w.send_file = AsyncMock()
    w.get_picture = AsyncMock(return_value=(b"\xff\xd8\xffcat", "jpg"))
    teo, ch = w.s.agent("teo"), w.s.channel("engineering")

    async def talk():
        await w.speak(teo, ch, "react")
        await w.drain()
    run(talk())
    return w, said, llm


class PromisedPhotoTests(unittest.TestCase):
    def test_uploaded_right_after_with_credit(self):
        w, said, _ = setup()
        self.assertNotIn("[[", said[0][2])
        self.assertIn("-# Photo: Ann, CC BY 2.0", said[-1][2])
        self.assertNotIn("http", said[-1][2])
        self.assertEqual(w.send_file.await_args.args[2:], ("sleeping-tabby-cat.jpg", b"\xff\xd8\xffcat"))
        self.assertEqual(w.photos.owed(), [])  # and the marker in the answer doesn't promise another

    def test_still_owed_after_a_restart(self):
        w, _, _ = world(share_chance=0.0)
        w.send_file, w.schedule = AsyncMock(), lambda coro: coro.close()  # stopped before it was sent
        w.photos.promise(w.s.agent("teo"), w.s.channel("engineering"), "sleeping tabby cat")
        self.assertEqual(restart(w).photos.owed()[0]["what"], "sleeping tabby cat")

    def test_gives_up_after_a_few_tries(self):
        w, _, _ = world(share_chance=0.0)
        w.send_file, w.schedule = AsyncMock(), lambda coro: coro.close()
        w.find_pictures = AsyncMock(return_value=[])
        w.photos.promise(w.s.agent("teo"), w.s.channel("engineering"), "cat")
        for _ in range(3):
            w.clock[0] += 3600
            self.assertFalse(run(w.photos.step()))
        self.assertEqual(w.photos.owed(), [])
        w.send_file.assert_not_awaited()

    def test_switched_off(self):
        w, said, llm = setup(links_enabled=False)
        self.assertEqual(w.photos.owed(), [])
        self.assertNotIn("[[", said[0][2])
        self.assertNotIn("PHOTO LATER", llm.calls[0][2])

    def test_only_real_pictures_are_uploaded(self):
        with patch.object(news, "_get", return_value=(b"<html>", "u")), self.assertRaises(ValueError):
            news.get_picture("https://p.example/a.jpg")


if __name__ == "__main__":
    unittest.main()
