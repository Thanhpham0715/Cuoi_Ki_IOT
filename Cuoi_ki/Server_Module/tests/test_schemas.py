import unittest

from pydantic import ValidationError

from shared.schemas import (
    FrameMeta,
    LEDCommand,
    LEDRequest,
    PhotoLayoutSelection,
)


class ContractTests(unittest.TestCase):
    def test_frame_metadata_requires_positive_timestamp(self):
        with self.assertRaises(ValidationError):
            FrameMeta(session_id="session", frame_id=1, timestamp=0)

    def test_led_request_limits_brightness_and_command_owns_id(self):
        request = LEDRequest(brightness=70)
        command = LEDCommand(command_id="cmd-1", brightness=request.brightness)
        self.assertEqual(command.brightness, 70)
        with self.assertRaises(ValidationError):
            LEDRequest(brightness=101)

    def test_photo_layout_accepts_one_to_eight_slots(self):
        for count in (1, 4, 8):
            PhotoLayoutSelection(
                frame_id="template",
                slots=[{"photo_id": str(index)} for index in range(count)],
            )
        for count in (0, 9):
            with self.assertRaises(ValidationError):
                PhotoLayoutSelection(
                    frame_id="template",
                    slots=[{"photo_id": str(index)} for index in range(count)],
                )


if __name__ == "__main__":
    unittest.main()
