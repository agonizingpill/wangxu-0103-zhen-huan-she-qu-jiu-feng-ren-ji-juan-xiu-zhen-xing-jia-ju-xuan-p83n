"""Comparable ranking-arrangement trials, supervisor sign-off and one-shot swaps."""
from concurrent.futures import ThreadPoolExecutor
import hashlib

from domain import arrangement, commands
from domain.ranking_trial import digest
from runtime.errors import BusinessError
from tests import WorkshopTest, MACHINE, MEASURE

EMPTY_MACHINE = "MACHINE-30"
GAUGE = {"machine": EMPTY_MACHINE, "gauge_ticket": "GAUGE-MACHINE-30", "expected_revision": 0, **MEASURE}


class TrialTests(WorkshopTest):
    def fingerprint(self, trial):
        with self.storage() as conn:
            return digest(conn, trial)

    def storage(self, write=False):
        from runtime import storage
        return storage.transaction(self.path, write=write)

    def open_empty_station_machine(self):
        # HILL-BENCH has no approved inventory in the fixture, so every ticket is short.
        self.call("accept-machine", {
            "machine": EMPTY_MACHINE, "station": "HILL-BENCH", "donor_slip": "DONOR-MACHINE-30",
            "maker_stamp": "Mesa-30", "stated_model": "Mending series 30", "drive": "hand",
        }, "operator")
        return self.call("verify-interface", GAUGE, "operator")

    def run_trial(self, code="TRIAL-1", tickets=("LOOK-01",)):
        self.call("recommend-kit", {"recommendation": tickets[0], "machine": MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.call("open-trial", {"trial": code})
        return self.call("process-trial", {"trial": code, "limit": 100}, "operator")

    def sign(self, code="TRIAL-1", slip="SIGN-SWAP-1"):
        return self.call("sign-trial", {"trial": code, "fingerprint": self.fingerprint(code), "slip": slip})

    def test_trial_replays_both_arrangements_from_frozen_evidence(self):
        note = self.run_trial()
        self.assertEqual(note["trial"]["state"], "complete")
        self.assertEqual(note["counts"], {"total": 1, "pending": 0, "comparable": 1,
                                         "incomparable": 0, "disagreements": 0})
        ticket = note["tickets"][0]
        self.assertEqual(ticket["state"], "done")
        self.assertEqual(ticket["comparable"], 1)
        self.assertIsNone(ticket["reason"])
        import json
        outcome = json.loads(ticket["outcome"])
        self.assertEqual(outcome["recommendation"], "LOOK-01")
        self.assertEqual(outcome["baseline_top"], "KIT-COTTON")
        self.assertEqual(outcome["candidate_top"], "KIT-COTTON")
        self.assertTrue(outcome["agree"])
        self.assertEqual(set(outcome["scores"]), {arrangement.LEGACY, arrangement.TRIAL_CANDIDATE})

    def test_material_shortage_ticket_is_incomparable_not_counted(self):
        self.open_empty_station_machine()
        self.call("recommend-kit", {"recommendation": "LOOK-01", "machine": MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.call("recommend-kit", {"recommendation": "LOOK-EMPTY", "machine": EMPTY_MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.call("open-trial", {"trial": "TRIAL-1"})
        note = self.call("process-trial", {"trial": "TRIAL-1", "limit": 100}, "operator")
        self.assertEqual(note["counts"]["comparable"], 1)
        self.assertEqual(note["counts"]["incomparable"], 1)
        self.assertEqual(note["incomparable_reasons"], {"material_shortage": 1})
        empty = next(row for row in note["tickets"] if row["recommendation"] == "LOOK-EMPTY")
        self.assertEqual(empty["comparable"], 0)
        self.assertEqual(empty["reason"], "material_shortage")
        self.assertIsNone(empty["outcome"])

    def test_trial_resumes_in_batches_and_rerun_does_not_double_count(self):
        self.call("recommend-kit", {"recommendation": "LOOK-01", "machine": MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.call("open-trial", {"trial": "TRIAL-1"})
        first = self.call("process-trial", {"trial": "TRIAL-1", "limit": 1}, "operator")
        self.assertEqual(first["trial"]["state"], "complete")
        # A completed replay is an idempotent no-op; no second ticket result is written.
        again = self.call("process-trial", {"trial": "TRIAL-1"}, "operator")
        self.assertEqual(again["counts"], first["counts"])
        with self.storage() as conn:
            rows = conn.execute("SELECT count(*) FROM trial_tickets WHERE trial='TRIAL-1'").fetchone()[0]
        self.assertEqual(rows, 1)

    def test_worker_hook_advances_the_oldest_running_trial(self):
        self.run_trial()
        self.call("open-trial", {"trial": "TRIAL-2"})
        with self.storage(write=True) as conn:
            commands.worker_once(conn)
        note = self.call("trial-note", {"trial": "TRIAL-2"}, "viewer")
        self.assertEqual(note["trial"]["state"], "complete")

    def test_signing_requires_matching_fingerprint_and_a_comparable_ticket(self):
        note = self.run_trial()
        real = self.fingerprint("TRIAL-1")
        wrong = hashlib.sha256(b"tampered").hexdigest()
        self.reject("sign-trial", {"trial": "TRIAL-1", "fingerprint": wrong, "slip": "SIGN-BAD"})
        signed = self.sign()
        self.assertEqual(signed["trial"]["state"], "signed")
        self.assertEqual(signed["trial"]["fingerprint"], real)
        self.assertEqual(signed["trial"]["signed_slip"], "SIGN-SWAP-1")
        # A signed trial cannot be signed a second time.
        self.reject("sign-trial", {"trial": "TRIAL-1", "fingerprint": real, "slip": "SIGN-AGAIN"})

    def test_unsigned_trial_cannot_swap_and_unsigned_keeps_legacy_arrangement(self):
        self.run_trial()
        self.reject("swap-arrangement", {"trial": "TRIAL-1"})
        ticket = self.call("recommend-kit", {"recommendation": "LOOK-KEEP", "machine": MACHINE,
                                             "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.assertEqual(ticket["arrangement"], arrangement.LEGACY)
        self.assertIsNone(ticket["arrangement_slip"])

    def test_signed_swap_activates_candidate_and_stamp_is_queryable(self):
        self.run_trial()
        self.sign()
        swapped = self.call("swap-arrangement", {"trial": "TRIAL-1"})
        self.assertEqual(swapped, {"trial": "TRIAL-1", "active_arrangement": arrangement.TRIAL_CANDIDATE,
                                   "arrangement_slip": "SIGN-SWAP-1"})
        fresh = self.call("recommend-kit", {"recommendation": "LOOK-NEW", "machine": MACHINE,
                                            "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.assertEqual(fresh["arrangement"], arrangement.TRIAL_CANDIDATE)
        self.assertEqual(fresh["arrangement_slip"], "SIGN-SWAP-1")
        note = self.call("recommendation-note", {"recommendation": "LOOK-NEW"}, "viewer")
        self.assertEqual(note["record"]["arrangement"], arrangement.TRIAL_CANDIDATE)
        self.assertEqual(note["record"]["arrangement_slip"], "SIGN-SWAP-1")
        # The historical ticket keeps the arrangement and slip it was opened under.
        old = self.call("recommendation-note", {"recommendation": "LOOK-01"}, "viewer")
        self.assertEqual(old["record"]["arrangement"], arrangement.LEGACY)

    def test_two_people_swap_once_only_per_baseline(self):
        self.call("recommend-kit", {"recommendation": "LOOK-01", "machine": MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        for code, slip in (("TRIAL-A", "SIGN-A"), ("TRIAL-B", "SIGN-B")):
            self.call("open-trial", {"trial": code})
            self.call("process-trial", {"trial": code, "limit": 100}, "operator")
            self.call("sign-trial", {"trial": code, "fingerprint": self.fingerprint(code), "slip": slip})

        def swap(code):
            try:
                return self.call("swap-arrangement", {"trial": code})
            except BusinessError as error:
                return f"blocked:{error.code}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(swap, ["TRIAL-A", "TRIAL-B"]))
        self.assertEqual(sum(1 for reply in replies if isinstance(reply, dict)), 1)
        self.assertTrue(any(reply == "blocked:business_rule" for reply in replies))
        with self.storage() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM arrangement_swap").fetchone()[0], 1)
            self.assertEqual(conn.execute(
                "SELECT candidate FROM arrangement_swap ORDER BY id DESC LIMIT 1").fetchone()[0],
                arrangement.TRIAL_CANDIDATE)

    def test_publishing_a_guide_voids_every_prior_trial(self):
        self.run_trial()
        self.sign()
        self.call("open-guide", {"guide": "GUIDE-02", "parent": "GUIDE-01"})
        proof = self.call("inspect-guide", {"guide": "GUIDE-02"})
        self.call("publish-guide", {"guide": "GUIDE-02", "fingerprint": proof["working_fingerprint"],
                                    "slip": "SIGN-GUIDE-02"})
        voided = self.call("trial-note", {"trial": "TRIAL-1"}, "viewer")
        self.assertEqual(voided["trial"]["state"], "void")
        self.reject("swap-arrangement", {"trial": "TRIAL-1"})
        # A fresh comparison under the new guide is the only route forward.
        self.call("recommend-kit", {"recommendation": "LOOK-02", "machine": MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        new_trial = self.call("open-trial", {"trial": "TRIAL-2"})
        self.assertEqual(new_trial["trial"]["guide"], "GUIDE-02")

    def test_trial_without_comparable_ticket_cannot_be_signed(self):
        self.open_empty_station_machine()
        self.call("recommend-kit", {"recommendation": "LOOK-EMPTY", "machine": EMPTY_MACHINE,
                                    "query": "cotton narrow hems", "textile": "cotton"}, "viewer")
        self.call("open-trial", {"trial": "TRIAL-1"})
        note = self.call("process-trial", {"trial": "TRIAL-1", "limit": 100}, "operator")
        self.assertEqual(note["counts"]["comparable"], 0)
        self.reject("sign-trial", {"trial": "TRIAL-1",
                                   "fingerprint": self.fingerprint("TRIAL-1"), "slip": "SIGN-NO-EVIDENCE"})

    def test_open_trial_requires_an_existing_recommendation(self):
        # A fresh store with a guide but no recommendations cannot open a comparison.
        self.reject("open-trial", {"trial": "TRIAL-EMPTY"})

    def test_rrf_and_borda_can_disagree_on_identical_route_evidence(self):
        signals = {
            "wording": {"KIT-A": 1, "KIT-B": 2, "KIT-C": 3},
            "clearance": {"KIT-B": 1, "KIT-C": 2},
            "known_fit": {"KIT-B": 1, "KIT-C": 2},
        }
        rrf_order, _ = arrangement.order(signals, arrangement.LEGACY)
        borda_order, _ = arrangement.order(signals, arrangement.TRIAL_CANDIDATE)
        self.assertNotEqual(rrf_order, borda_order)
        self.assertEqual(rrf_order, ["KIT-B", "KIT-C", "KIT-A"])
        self.assertEqual(borda_order, ["KIT-B", "KIT-A", "KIT-C"])
