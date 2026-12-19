import unittest

from rikosd import protocol as P
from rikosd.errors import NoResponseError, ProtocolError

# Real frames captured from the Riitek RTK 0x1920 monitor (bus 9).
BRI = bytes.fromhex("6e 88 02 00 10 00 00 64 00 5f 9f")
UNSUPPORTED_74 = bytes.fromhex("6e 88 02 01 74 00 00 64 00 5f fa")
CAPS0 = bytes.fromhex("6e 8d e3 00 00 28 70 72 6f 74 28 6d 6f 6e 69 4c")
CAPS_END = bytes.fromhex("6e 83 e3 01 03 5c")


class RequestBuilderTests(unittest.TestCase):
    def test_known_request_vectors(self):
        self.assertEqual(P.build_get_vcp(0x10), bytes.fromhex("51 82 01 10 ac"))
        self.assertEqual(P.build_set_vcp(0x10, 0x5F), bytes.fromhex("51 84 03 10 00 5f f7"))
        self.assertEqual(P.build_capabilities_request(0), bytes.fromhex("51 83 f3 00 00 4f"))
        self.assertEqual(P.build_save_settings(), bytes.fromhex("51 81 0c b2"))
        self.assertEqual(
            P.build_table_read_request(0x10, 0),
            bytes.fromhex("51 84 e2 10 00 00 49"),
        )

    def test_checksum_helpers(self):
        self.assertEqual(P.request_checksum(bytes.fromhex("51 82 01 10")), 0xAC)
        self.assertEqual(P.response_checksum(BRI[:-1]), 0x9F)

    def test_request_length_byte_and_range_checks(self):
        frame = P.build_set_vcp(0x60, 0x11)
        self.assertEqual(frame[1], 0x84)  # 0x80 | 4 payload bytes
        for bad in (256, -1):
            with self.assertRaises(ValueError):
                P.build_get_vcp(bad)
        with self.assertRaises(ValueError):
            P.build_set_vcp(0x10, 0x10000)
        with self.assertRaises(ValueError):
            P.build_set_vcp(0x10, -1)
        with self.assertRaises(ValueError):
            P.build_capabilities_request(0x10000)
        with self.assertRaises(ValueError):
            P.build_table_read_request(0x100)
        with self.assertRaises(ValueError):
            P.build_request(b"")
        with self.assertRaises(ValueError):
            P.build_request(bytes(33))


class ResponseParserTests(unittest.TestCase):
    def test_parse_vcp_response_from_capture(self):
        resp = P.parse_vcp_response(BRI + b"\x00", expected_vcp=0x10)
        self.assertTrue(resp.supported)
        self.assertEqual(resp.vcp, 0x10)
        self.assertEqual(resp.max_value, 100)
        self.assertEqual(resp.current_value, 95)
        self.assertEqual(resp.typecode, 0)
        self.assertFalse(resp.is_momentary)
        self.assertEqual(resp.raw, BRI)

    def test_double_0x6e_quirk(self):
        raw = b"\x6e" + BRI + b"\x00\x00"
        resp = P.parse_vcp_response(raw, expected_vcp=0x10)
        self.assertEqual(resp.current_value, 95)
        self.assertEqual(resp.raw, BRI)

    def test_unsupported_reply_normalizes_values(self):
        resp = P.parse_vcp_response(UNSUPPORTED_74, expected_vcp=0x74)
        self.assertFalse(resp.supported)
        self.assertEqual(resp.vcp, 0x74)
        self.assertEqual(resp.current_value, 0)
        self.assertEqual(resp.max_value, 0)
        self.assertEqual(resp.typecode, 0)

    def test_bad_checksum_rejected(self):
        raw = bytearray(BRI)
        raw[-1] ^= 0x01
        with self.assertRaises(ProtocolError):
            P.parse_frame(bytes(raw))

    def test_wrong_address_or_short_frame_rejected(self):
        with self.assertRaises(NoResponseError):
            P.parse_frame(bytes(12))
        with self.assertRaises(ProtocolError):
            P.parse_frame(b"\x51\x88\x02" + bytes(10))
        with self.assertRaises(ProtocolError):
            P.parse_frame(BRI[:2])
        with self.assertRaises(ProtocolError):
            P.parse_frame(BRI[:6])
        with self.assertRaises(NoResponseError):
            P.parse_frame(bytes.fromhex("6e 80 00") + bytes(9))

    def test_wrong_vcp_expected_or_opcode(self):
        with self.assertRaises(ProtocolError):
            P.parse_vcp_response(BRI, expected_vcp=0x12)
        with self.assertRaises(ProtocolError):
            P.parse_vcp_response(CAPS0)

    def test_vcp_payload_length_checked(self):
        # opcode 0x02 with a one-byte payload (data_ct=2)
        body = bytes.fromhex("6e 82 02 00")
        frame = body + bytes([P.response_checksum(body)])
        with self.assertRaises(ProtocolError):
            P.parse_vcp_response(frame)

    def test_capabilities_fragments(self):
        frag = P.parse_capabilities_fragment(CAPS0 + bytes(20), expected_offset=0)
        self.assertEqual(frag.offset, 0)
        self.assertEqual(frag.text, b"(prot(moni")
        self.assertEqual(frag.raw, CAPS0)

        end = P.parse_capabilities_fragment(CAPS_END + bytes(30), expected_offset=0x103)
        self.assertEqual(end.offset, 0x0103)
        self.assertEqual(end.text, b"")

        with self.assertRaises(ProtocolError):
            P.parse_capabilities_fragment(CAPS0, expected_offset=10)
        with self.assertRaises(ProtocolError):
            P.parse_capabilities_fragment(BRI)  # VCP reply, not capabilities

    def test_format_hex(self):
        self.assertEqual(P.format_hex(BRI[:3]), "6e 88 02")


if __name__ == "__main__":
    unittest.main()
