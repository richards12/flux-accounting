#!/usr/bin/env python3

###############################################################
# Copyright 2026 Lawrence Livermore National Security, LLC
# (c.f. AUTHORS, NOTICE.LLNS, COPYING)
#
# This file is part of the Flux resource manager framework.
# For details, see https://github.com/flux-framework.
#
# SPDX-License-Identifier: LGPL-3.0
###############################################################
import math
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from fluxacct.accounting import bank_subcommands as banks
from fluxacct.accounting import continuous_usage
from fluxacct.accounting import create_db
from fluxacct.accounting import job_usage_calculation
from fluxacct.accounting import user_subcommands as users


class TestContinuousUsage(unittest.TestCase):
    def setUp(self):
        fd, self.dbname = tempfile.mkstemp(prefix="continuous-usage-", suffix=".db")
        os.close(fd)
        os.unlink(self.dbname)
        with mock.patch("time.time", return_value=1000.0):
            create_db.create_db(self.dbname)
        self.conn = sqlite3.connect(self.dbname)
        banks.add_bank(self.conn, "root", 1)
        banks.add_bank(self.conn, "A", 1, "root")
        with mock.patch(
            "fluxacct.accounting.util.get_uid", return_value=50001
        ), mock.patch("fluxacct.accounting.util.get_username", return_value="user1"):
            users.add_user(self.conn, username="user1", bank="A", uid=50001)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        os.unlink(self.dbname)

    def usage(self):
        return self.conn.execute(
            """
            SELECT job_usage FROM association_table
            WHERE username='user1' AND bank='A'
            """
        ).fetchone()[0]

    def test_default_halves_weekly(self):
        self.assertAlmostEqual(continuous_usage.retention_factor(604800), 0.5)
        self.assertAlmostEqual(
            continuous_usage.retention_factor(4 * 604800), 0.0625, places=12
        )
        hourly_alpha = 1.0 - continuous_usage.retention_factor(3600)
        self.assertAlmostEqual(hourly_alpha, 0.004117376, places=9)

    def test_running_job_is_charged_incrementally_without_double_counting(self):
        running = continuous_usage.UsageJob(1, 50001, "A", 900.0, None, 2, 0, 0)
        continuous_usage.update_job_usage(self.conn, now=1100.0, job_records=[running])
        self.assertEqual(self.usage(), 200.0)

        continuous_usage.update_job_usage(self.conn, now=1200.0, job_records=[running])
        retention = continuous_usage.retention_factor(100.0)
        self.assertAlmostEqual(self.usage(), 200.0 * retention + 200.0)

    def test_newly_completed_job_only_charges_interval_overlap(self):
        completed = continuous_usage.UsageJob(2, 50001, "A", 950.0, 1050.0, 1, 0, 0)
        continuous_usage.update_job_usage(
            self.conn, now=1100.0, job_records=[completed]
        )
        self.assertEqual(self.usage(), 50.0)

        continuous_usage.update_job_usage(self.conn, now=1200.0, job_records=[])
        self.assertAlmostEqual(
            self.usage(), 50.0 * continuous_usage.retention_factor(100.0)
        )

    def test_running_then_completed_job_only_charges_unseen_tail(self):
        running = continuous_usage.UsageJob(3, 50001, "A", 900.0, None, 1, 0, 0)
        continuous_usage.update_job_usage(self.conn, now=1100.0, job_records=[running])
        completed = continuous_usage.UsageJob(3, 50001, "A", 900.0, 1150.0, 1, 0, 0)
        continuous_usage.update_job_usage(
            self.conn, now=1200.0, job_records=[completed]
        )
        expected = 100.0 * continuous_usage.retention_factor(100.0) + 50.0
        self.assertAlmostEqual(self.usage(), expected)

    def test_missing_hour_uses_elapsed_time_decay_and_full_overlap(self):
        self.conn.execute(
            "UPDATE association_table SET job_usage=1000.0 WHERE username='user1'"
        )
        self.conn.commit()
        running = continuous_usage.UsageJob(4, 50001, "A", 1000.0, None, 1, 0, 0)
        continuous_usage.update_job_usage(self.conn, now=8200.0, job_records=[running])
        expected = 1000.0 * continuous_usage.retention_factor(7200.0) + 7200.0
        self.assertTrue(math.isclose(self.usage(), expected))

    def test_clear_usage_does_not_reintroduce_running_job_history(self):
        running = continuous_usage.UsageJob(5, 50001, "A", 900.0, None, 1, 0, 0)
        continuous_usage.update_job_usage(self.conn, now=1100.0, job_records=[running])
        self.assertEqual(self.usage(), 100.0)

        with mock.patch("time.time", return_value=1150.0):
            job_usage_calculation.clear_usage(self.conn, banks="A")
        self.assertEqual(self.usage(), 0.0)

        continuous_usage.update_job_usage(self.conn, now=1200.0, job_records=[running])
        self.assertEqual(self.usage(), 50.0)


if __name__ == "__main__":
    from pycotap import TAPTestRunner

    unittest.main(testRunner=TAPTestRunner())
