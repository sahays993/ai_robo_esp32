import unittest
from unittest.mock import patch

import server


class MorseDecoderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        server._cancel_morse_flush()
        server.device_mode = "ai"
        await server.set_device_mode("morse")

    async def asyncTearDown(self):
        server._cancel_morse_flush()
        await server.set_device_mode("ai")

    async def pulse(self, start: int, end: int):
        await server.handle_morse_key("morse_down", str(start))
        await server.handle_morse_key("morse_up", str(end & 0xFFFFFFFF))

    async def test_short_press_decodes_dot_across_millis_wrap(self):
        await self.pulse(0xFFFFFFFA, 10)
        await server._finish_morse()

        self.assertEqual(server.morse_text, "E")

    async def test_letter_gap_inserts_word_space(self):
        await self.pulse(1000, 1100)
        await self.pulse(2600, 3000)
        await server._finish_morse()

        self.assertEqual(server.morse_text, "E T")

    async def test_letter_is_published_after_pause(self):
        with patch.object(server, "MORSE_LETTER_GAP_MS", 1):
            await self.pulse(1000, 1100)
            flush_task = server.morse_flush_task
            await flush_task

        self.assertEqual(server.morse_text, "E")


if __name__ == "__main__":
    unittest.main()
