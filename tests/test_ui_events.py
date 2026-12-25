import threading
import unittest

from yt_downloader.ui_events import LogBuffer, WorkerEvents, format_progress


class WorkerEventsTests(unittest.TestCase):
    def test_log_backpressure_retains_recent_messages_and_reports_loss_once(self):
        buffer = LogBuffer(3)
        for n in range(10):
            buffer.put(str(n))
        self.assertEqual(buffer.drain(2), ["7 earlier log messages omitted.", "7", "8"])
        self.assertEqual(buffer.drain(), ["9"])

    def test_fast_worker_progress_is_coalesced_and_completion_retained(self):
        events = WorkerEvents()
        def worker():
            for count in range(10000):
                events.progress({"downloaded_bytes": count, "info_dict": {"playlist": [1] * 100}})
            events.finish("download", "warning", "Partial", "One failure")
        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        progress, finished = events.drain()
        self.assertEqual(progress["downloaded_bytes"], 9999)
        self.assertNotIn("info_dict", progress)
        self.assertEqual(len(finished), 1)
        self.assertEqual(events.drain(), (None, []))

    def test_progress_handles_zero_eta_missing_size_and_estimates(self):
        percent, detail = format_progress({"downloaded_bytes": 0, "total_bytes_estimate": 1048576, "eta": 0})
        self.assertEqual(percent, 0)
        self.assertIn("0s left", detail)
        self.assertEqual(format_progress({"downloaded_bytes": 1})[0], None)
        self.assertIsNone(format_progress({"downloaded_bytes": float("nan")})[0])
        self.assertIn("processing", format_progress({"status": "finished"})[1])


if __name__ == "__main__":
    unittest.main()
