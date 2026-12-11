import http.client
import json
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from threading import Barrier

from app.access import Actor
from app.domain.contracts import POLICY
from app.errors import Conflict
from app.http_api import create_server
from app.service import CatalogService
from tests.support import CatalogCase, PUBLISHER, VIEWER

STAFF_TOKEN = "shift-report-reader-token-000000001"


def add_impressions(catalog, generation, prefix, count, items=("CP-TEAM", "CP-PUBLIC")):
    with catalog.store.transaction(write=True) as db:
        db.executemany(
            "INSERT INTO impressions(id,actor,generation,ids) VALUES (?,?,?,?)",
            ((f"{prefix}{index}", VIEWER.name, generation, json.dumps(list(items)))
             for index in range(count)))


def add_receipt(catalog, impression, item, event):
    return catalog.add_feedback(VIEWER, {"impression_id": impression, "item_id": item, "event": event})


class ShiftReportTests(CatalogCase):
    def next_release(self, generation):
        staged = self.edit("stage", {"policy": {**POLICY, "shift_report_marker": True}}, "shift-stage")
        return self.edit("publish", {"revision": staged["revision"], "expected_generation": generation},
                         "shift-publish")["generation"]

    def test_completion_delta_is_exact_and_recoverable_from_receipts(self):
        old = self.seed()
        new = self.next_release(old)
        add_impressions(self.catalog, old, "old", 12000)
        add_impressions(self.catalog, new, "new", 12001)
        add_receipt(self.catalog, "old0", "CP-TEAM", "completed")
        add_receipt(self.catalog, "new0", "CP-TEAM", "completed")

        report = self.catalog.measurements(PUBLISHER, new)
        expected = Fraction(1, 12001) - Fraction(1, 12000)
        published = Fraction(report["delta"]["completion_ratio"]["numerator"],
                             report["delta"]["completion_ratio"]["denominator"])
        self.assertEqual(published, expected)
        self.assertLessEqual(abs(report["delta"]["completion_rate"] - float(expected)), 1e-9)
        self.assertLess(report["delta"]["completion_rate"], 0)
        self.assertEqual(report["previous"]["completion_rate"], float(Fraction(1, 12000)))
        self.assertEqual(report["completion_rate"], float(Fraction(1, 12001)))

    def test_completion_delta_flips_when_pending_receipt_confirms(self):
        old = self.seed()
        new = self.next_release(old)
        add_impressions(self.catalog, old, "old", 12000)
        add_impressions(self.catalog, new, "new", 12001)
        add_receipt(self.catalog, "old0", "CP-TEAM", "completed")
        add_receipt(self.catalog, "new0", "CP-TEAM", "completed")
        self.assertLess(self.catalog.measurements(PUBLISHER, new)["delta"]["completion_rate"], 0)

        add_receipt(self.catalog, "new1", "CP-PUBLIC", "completed")
        flipped = self.catalog.measurements(PUBLISHER, new)
        expected = Fraction(2, 12001) - Fraction(1, 12000)
        self.assertGreater(flipped["delta"]["completion_rate"], 0)
        self.assertLessEqual(abs(flipped["delta"]["completion_rate"] - float(expected)), 1e-9)
        self.assertEqual(flipped["delta"]["receipt_counts"]["completed"], 1)

    def test_two_windows_completed_in_one_consultation_count_once(self):
        generation = self.seed()
        add_impressions(self.catalog, generation, "one", 1)
        self.assertTrue(add_receipt(self.catalog, "one0", "CP-TEAM", "completed")["recorded"])
        self.assertTrue(add_receipt(self.catalog, "one0", "CP-PUBLIC", "completed")["recorded"])
        report = self.catalog.measurements(PUBLISHER, generation)
        self.assertEqual(report["receipt_counts"]["completed"], 2)
        self.assertEqual(report["event_impression_counts"]["completed"], 1)
        self.assertEqual(report["completion_rate"], 1.0)

    def test_each_version_states_rejected_volume_and_retry_does_not_double_count(self):
        old = self.seed()
        new = self.next_release(old)
        add_impressions(self.catalog, old, "old", 4)
        add_impressions(self.catalog, new, "new", 4)
        add_receipt(self.catalog, "old0", "CP-TEAM", "rejected")
        add_receipt(self.catalog, "new0", "CP-TEAM", "rejected")
        add_receipt(self.catalog, "new1", "CP-TEAM", "rejected")

        before = self.catalog.measurements(PUBLISHER, new)
        self.assertEqual(before["previous"]["rejected_receipts"], 1)
        self.assertEqual(before["rejected_receipts"], 2)
        self.assertEqual(before["delta"]["rejected_receipts"], 1)
        self.assertEqual(before["delta"]["events"]["rejected"], 1)

        # A disconnected client retries the same rejected receipt.
        retry = add_receipt(self.catalog, "new1", "CP-TEAM", "rejected")
        self.assertFalse(retry["recorded"])
        after = self.catalog.measurements(PUBLISHER, new)
        self.assertEqual(after["rejected_receipts"], 2)
        self.assertEqual(after["delta"]["rejected_receipts"], 1)

    def test_receipt_after_shift_change_stays_with_the_old_announcement(self):
        old = self.seed()
        add_impressions(self.catalog, old, "old", 2)
        new = self.next_release(old)
        add_impressions(self.catalog, new, "new", 2)
        add_receipt(self.catalog, "new0", "CP-TEAM", "completed")
        # The cited item came from the old announcement; the receipt reaches the desk
        # only after the announcement changed and the shift was handed over.
        late = add_receipt(self.catalog, "old0", "CP-TEAM", "completed")
        self.assertEqual(late["generation"], old)
        report = self.catalog.measurements(PUBLISHER, new)
        self.assertEqual(report["previous"]["receipt_counts"]["completed"], 1)
        self.assertEqual(report["receipt_counts"]["completed"], 1)
        self.assertEqual(report["previous"]["event_impression_counts"]["completed"], 1)
        self.assertEqual(report["event_impression_counts"]["completed"], 1)

    def test_rejected_volume_is_attributed_by_announcement_not_arrival_time(self):
        old = self.seed()
        add_impressions(self.catalog, old, "old", 10)
        new = self.next_release(old)
        add_impressions(self.catalog, new, "new", 10)
        # The new announcement has already logged one rejected item.
        add_receipt(self.catalog, "new0", "CP-TEAM", "rejected")
        # The other rejected item's citation came from the old announcement and its
        # receipt only reached the desk after the shift changed; it stays with the old
        # announcement.
        late = add_receipt(self.catalog, "old0", "CP-PUBLIC", "rejected")
        self.assertEqual(late["generation"], old)
        report = self.catalog.measurements(PUBLISHER, new)
        self.assertEqual(report["previous"]["rejected_receipts"], 1)
        self.assertEqual(report["rejected_receipts"], 1)
        self.assertEqual(report["delta"]["rejected_receipts"], 0)

    def test_four_desks_read_the_report_within_budget(self):
        old = self.seed()
        new = self.next_release(old)
        add_impressions(self.catalog, old, "old", 12000)
        add_impressions(self.catalog, new, "new", 12001)
        add_receipt(self.catalog, "old0", "CP-TEAM", "completed")
        add_receipt(self.catalog, "new0", "CP-TEAM", "completed")

        server = create_server(("127.0.0.1", 0), self.catalog,
                               {STAFF_TOKEN: Actor("shift-reader", "publisher")})
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                                  daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(2)))

        gate = Barrier(4)
        latencies = []
        lock = threading.Lock()

        def read(_):
            gate.wait(timeout=5)
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                samples = []
                for _ in range(10):
                    started = time.perf_counter()
                    connection.request("GET", f"/v1/measurements?generation={new}",
                                       headers={"Authorization": f"Bearer {STAFF_TOKEN}"})
                    response = connection.getresponse()
                    report = json.loads(response.read())
                    samples.append((time.perf_counter() - started) * 1000)
                    self.assertEqual(report["receipt_counts"]["completed"], 1)
            finally:
                connection.close()
            with lock:
                latencies.extend(samples)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(read, range(4)))
        latencies.sort()
        p95 = latencies[max(0, int(len(latencies) * 0.95) - 1)]
        self.assertLessEqual(p95, 80, f"p95 {p95:.1f}ms over budget")

    def test_counts_and_delta_agree_with_one_instant(self):
        old = self.seed()
        new = self.next_release(old)
        add_impressions(self.catalog, old, "old", 30)
        add_impressions(self.catalog, new, "new", 30)
        add_receipt(self.catalog, "old0", "CP-TEAM", "completed")

        stop = threading.Event()

        def writer():
            index = 0
            while not stop.is_set():
                add_receipt(self.catalog, f"new{index}", "CP-TEAM", "completed")
                index += 1

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        try:
            for _ in range(20):
                report = self.catalog.measurements(PUBLISHER, new)
                current, previous = report, report["previous"]
                for event in ("completed", "opened", "rejected", "selected"):
                    self.assertEqual(
                        report["delta"]["receipt_counts"][event],
                        current["receipt_counts"][event] - previous["receipt_counts"][event])
                    self.assertEqual(
                        report["delta"]["event_impression_counts"][event],
                        current["event_impression_counts"][event]
                        - previous["event_impression_counts"][event])
        finally:
            stop.set()
            thread.join(5)

    def test_report_refuses_a_counter_that_no_longer_matches_receipts(self):
        generation = self.seed()
        add_impressions(self.catalog, generation, "one", 1)
        add_receipt(self.catalog, "one0", "CP-TEAM", "completed")
        with self.catalog.store.transaction(write=True) as db:
            db.execute("UPDATE receipt_counts SET count=count+5 WHERE generation=?", (generation,))
        with self.assertRaisesRegex(Conflict, "failed validation"):
            self.catalog.measurements(PUBLISHER, generation)


class ShiftReportMigrationTests(CatalogCase):
    def test_old_database_backfills_the_shift_counters(self):
        temporary = tempfile.TemporaryDirectory(prefix="catalog-migrate-")
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "catalog.sqlite3"
        connection = sqlite3.connect(path)
        connection.executescript("""
            CREATE TABLE documents (id TEXT PRIMARY KEY, sequence INTEGER NOT NULL, body TEXT NOT NULL, withdrawn INTEGER NOT NULL);
            CREATE TABLE changes (change_no INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL, sequence INTEGER NOT NULL, body TEXT NOT NULL, withdrawn INTEGER NOT NULL, UNIQUE(document_id, sequence));
            CREATE TABLE policies (revision INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT NOT NULL, author TEXT NOT NULL);
            CREATE TABLE releases (generation INTEGER PRIMARY KEY AUTOINCREMENT, revision INTEGER NOT NULL, parent INTEGER, high_water INTEGER NOT NULL, checksum TEXT NOT NULL, reason TEXT NOT NULL, actor TEXT NOT NULL);
            CREATE TABLE release_documents (generation INTEGER NOT NULL, document_id TEXT NOT NULL, sequence INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY(generation, document_id));
            CREATE TABLE postings (generation INTEGER NOT NULL, term TEXT NOT NULL, document_id TEXT NOT NULL, frequency INTEGER NOT NULL, PRIMARY KEY(generation, term, document_id));
            CREATE TABLE live (singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL);
            CREATE TABLE journal (event INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL, generation INTEGER, details TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE requests (actor TEXT NOT NULL, key TEXT NOT NULL, fingerprint TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(actor, key));
            CREATE TABLE impressions (id TEXT PRIMARY KEY, actor TEXT NOT NULL, generation INTEGER NOT NULL, ids TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE responses (impression TEXT NOT NULL, item TEXT NOT NULL, event TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(impression, item, event));
            INSERT INTO policies(body, author) VALUES ('{}', 'old');
            INSERT INTO releases(revision, parent, high_water, checksum, reason, actor) VALUES (1, NULL, 0, 'legacy', 'seed', 'old');
            INSERT INTO live VALUES (1, 1);
        """)
        for index in range(5):
            connection.execute("INSERT INTO impressions(id,actor,generation,ids) VALUES (?,?,?,?)",
                               (f"i{index}", "old-viewer", 1, json.dumps(["CP-TEAM"])))
        connection.execute("INSERT INTO responses(impression,item,event) VALUES ('i0','CP-TEAM','completed')")
        connection.execute("INSERT INTO responses(impression,item,event) VALUES ('i1','CP-TEAM','completed')")
        connection.execute("INSERT INTO responses(impression,item,event) VALUES ('i1','CP-TEAM','selected')")
        connection.execute("INSERT INTO responses(impression,item,event) VALUES ('i2','CP-TEAM','rejected')")
        connection.execute("PRAGMA user_version=1")
        connection.commit()
        connection.close()

        catalog = CatalogService(path)
        report = catalog.measurements(Actor("old-staff", "publisher"), 1)
        self.assertEqual(report["impressions"], 5)
        self.assertEqual(report["nonempty_impressions"], 5)
        self.assertEqual(report["distinct_exposed_items"], 1)
        self.assertEqual(report["receipt_counts"],
                         {"completed": 2, "opened": 0, "rejected": 1, "selected": 1})
        self.assertEqual(report["event_impression_counts"],
                         {"completed": 2, "opened": 0, "rejected": 1, "selected": 1})
        self.assertEqual(report["completion_ratio"], {"numerator": 2, "denominator": 5})
