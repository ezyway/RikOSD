import unittest

from rikosd.device import DdcDevice, Timing
from rikosd.errors import NoResponseError, ProtocolError, UnsupportedFeatureError, VerificationError
from rikosd.mock import MOCK_CAPABILITIES, MockTransport
from rikosd.protocol import build_save_settings

FAST = Timing(
    write_to_read=0.0,
    post_read=0.0,
    post_write=0.0,
    retry_delay=0.0,
    max_attempts=3,
    verify_attempts=4,
)


class FlakyTransport(MockTransport):
    """Injects transient read failures (zeros or corrupted bytes)."""

    def __init__(self, *, zero_reads=0, corrupt_reads=0):
        super().__init__()
        self.zero_reads = zero_reads
        self.corrupt_reads = corrupt_reads

    def read(self, length):
        if self.zero_reads > 0 and self._pending is not None:
            self.zero_reads -= 1
            return bytes(length)
        if self.corrupt_reads > 0 and self._pending is not None:
            self.corrupt_reads -= 1
            data = super().read(length)
            return bytes([data[0] ^ 0xFF]) + data[1:]
        return super().read(length)


class DeviceReadTests(unittest.TestCase):
    def setUp(self):
        self.transport = MockTransport()
        self.device = DdcDevice(self.transport, timing=FAST)

    def test_get_vcp(self):
        resp = self.device.get_vcp(0x10)
        self.assertEqual(resp.current_value, 95)
        self.assertEqual(resp.max_value, 100)
        self.assertTrue(resp.supported)
        self.assertEqual(self.transport.requests[0].hex(" "), "51 82 01 10 ac")

    def test_query_unsupported_vcp(self):
        resp = self.device.query_vcp(0x74)
        self.assertFalse(resp.supported)
        with self.assertRaises(UnsupportedFeatureError) as ctx:
            self.device.get_vcp(0x74)
        self.assertEqual(ctx.exception.vcp, 0x74)

    def test_transient_zero_and_corrupt_reads_are_retried(self):
        device = DdcDevice(FlakyTransport(zero_reads=1, corrupt_reads=1), timing=FAST)
        resp = device.get_vcp(0x10)
        self.assertEqual(resp.current_value, 95)

    def test_persistent_corruption_raises(self):
        device = DdcDevice(FlakyTransport(corrupt_reads=99), timing=FAST)
        with self.assertRaises(ProtocolError):
            device.get_vcp(0x10)

    def test_persistent_zeros_raise_no_response(self):
        device = DdcDevice(FlakyTransport(zero_reads=99), timing=FAST)
        with self.assertRaises(NoResponseError):
            device.get_vcp(0x10)

    def test_capabilities_string_round_trip(self):
        self.assertEqual(self.device.get_capabilities(), MOCK_CAPABILITIES)
        # 1st request offset 0, then 32-char increments, then a final empty fragment.
        reqs = [r for r in self.transport.requests if r[2] == 0xF3]
        self.assertGreater(len(reqs), 5)
        self.assertEqual(reqs[0], bytes.fromhex("51 83 f3 00 00 4f"))
        self.assertEqual(reqs[1][3:5], bytes([0x00, 0x20]))

    def test_close_is_idempotent(self):
        self.device.close()
        self.device.close()
        self.assertTrue(self.transport.closed)


class DeviceWriteTests(unittest.TestCase):
    def setUp(self):
        self.transport = MockTransport()
        self.device = DdcDevice(self.transport, timing=FAST)

    def test_set_vcp_verified(self):
        resp = self.device.set_vcp(0x10, 80)
        self.assertEqual(resp.current_value, 80)
        self.assertEqual(self.transport.state[0x10], (100, 80))
        self.assertEqual(self.transport.writes, [(0x10, 80)])
        self.assertEqual(self.transport.requests[0].hex(" "), "51 84 03 10 00 50 f8")

    def test_set_vcp_verify_failure(self):
        # Mock clamps to max 100, so writing 150 cannot verify.
        with self.assertRaises(VerificationError):
            self.device.set_vcp(0x10, 150)
        self.assertEqual(self.transport.state[0x10], (100, 100))

    def test_set_vcp_unverified_skips_readback(self):
        resp = self.device.set_vcp(0x10, 150, verify=False)
        self.assertIsNone(resp)
        self.assertEqual(self.transport.state[0x10], (100, 100))
        # Only the Set VCP request was sent.
        self.assertEqual(len(self.transport.requests), 1)

    def test_set_vcp_retries_verification_after_zero_reads(self):
        transport = FlakyTransport(zero_reads=2)
        device = DdcDevice(transport, timing=FAST)
        resp = device.set_vcp(0x10, 77)
        self.assertEqual(resp.current_value, 77)
        self.assertEqual(transport.state[0x10], (100, 77))

    def test_save_settings_request(self):
        self.device.save_settings()
        self.assertEqual(self.transport.requests[-1], build_save_settings())

    def test_get_timing(self):
        report = self.device.get_timing()
        self.assertAlmostEqual(report.h_freq_khz, 67.50)
        self.assertAlmostEqual(report.v_freq_hz, 60.00)
        self.assertTrue(report.h_sync_positive)
        self.assertTrue(report.v_sync_positive)
        self.assertEqual(self.transport.requests[-1].hex(" "), "51 81 07 b9")

    def test_mock_rejects_malformed_request(self):
        with self.assertRaises(OSError):
            self.transport.write(b"\x51\x82\x01\x10\x00")

    def test_fail_writes_flag_is_unused_but_available(self):
        self.assertEqual(MockTransport(fail_writes=1).fail_writes, 1)


if __name__ == "__main__":
    unittest.main()
