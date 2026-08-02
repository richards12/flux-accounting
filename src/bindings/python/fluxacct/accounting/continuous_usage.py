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
"""Incremental job usage with continuous exponential decay."""

import json
import logging
import math
import sqlite3
import time
from dataclasses import dataclass

import flux
import flux.constants
import flux.job
from flux.resource import ResourceSet

from fluxacct.accounting.job_usage_calculation import (
    calc_parent_bank_usage,
    get_usage_weights,
)

LOGGER = logging.getLogger(__name__)

DEFAULT_DECAY_HALF_LIFE = 604800.0


@dataclass(frozen=True)
class UsageJob:
    """The fields needed to charge one running or recently inactive job."""

    jobid: object
    userid: int
    bank: str
    t_run: float
    t_inactive: float
    nnodes: int
    ncores: int
    ngpus: int


def retention_factor(elapsed, half_life=DEFAULT_DECAY_HALF_LIFE):
    """Return the fraction of old usage retained after ``elapsed`` seconds."""
    if elapsed < 0:
        raise ValueError("elapsed time must not be negative")
    if half_life <= 0.0:
        raise ValueError("exponential_decay_half_life must be greater than 0")
    return math.pow(0.5, elapsed / half_life)


def interval_overlap(job, interval_start, interval_end):
    """Return job runtime within the half-open update interval."""
    job_end = (
        interval_end if job.t_inactive is None else min(job.t_inactive, interval_end)
    )
    return max(0.0, job_end - max(job.t_run, interval_start))


def job_contribution(job, interval_start, interval_end, weights):
    """Return weighted resource-seconds accumulated by a job in an interval."""
    node_weight, core_weight, gpu_weight = weights
    weighted_resources = (
        job.nnodes * node_weight + job.ncores * core_weight + job.ngpus * gpu_weight
    )
    return weighted_resources * interval_overlap(job, interval_start, interval_end)


def _get_jobs(rpc):
    return rpc.get_jobs()


def _usage_job(handle, job, inactive):
    """Convert a job-list record to a UsageJob, or return None if incomplete."""
    if job.get("t_run") is None:
        return None
    data = flux.job.job_kvs_lookup(
        handle, job["id"], keys=["R", "jobspec"], decode=False
    )
    if not data or data.get("R") is None or data.get("jobspec") is None:
        return None
    try:
        resources = ResourceSet(data["R"])
        jobspec = json.loads(data["jobspec"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    bank = jobspec.get("attributes", {}).get("system", {}).get("bank", "")
    return UsageJob(
        jobid=job["id"],
        userid=job["userid"],
        bank=bank or "",
        t_run=float(job["t_run"]),
        t_inactive=float(job["t_inactive"]) if inactive else None,
        nnodes=resources.nnodes,
        ncores=resources.ncores,
        ngpus=resources.ngpus,
    )


def fetch_usage_jobs(handle, since):
    """Fetch running jobs and jobs that became inactive after ``since``.

    A job may cross state while the two RPCs are in flight. Deduplicating by job ID
    and preferring the inactive record ensures that interval is charged only once.
    """
    running_rpc = flux.job.job_list(
        handle,
        max_entries=0,
        attrs=["userid", "t_run"],
        userid=flux.constants.FLUX_USERID_UNKNOWN,
        states=flux.constants.FLUX_JOB_STATE_RUNNING,
    )
    inactive_rpc = flux.job.job_list_inactive(
        handle,
        max_entries=0,
        attrs=["userid", "t_run", "t_inactive"],
        since=since,
    )

    records = {}
    for job in _get_jobs(running_rpc):
        record = _usage_job(handle, job, inactive=False)
        if record is not None:
            records[record.jobid] = record
    for job in _get_jobs(inactive_rpc):
        record = _usage_job(handle, job, inactive=True)
        if record is not None:
            records[record.jobid] = record
    return list(records.values())


def _config_float(cur, key, default):
    row = cur.execute("SELECT value FROM config_table WHERE key=?", (key,)).fetchone()
    return float(row[0]) if row is not None else default


def _last_update(cur):
    row = cur.execute(
        "SELECT last_update FROM usage_update_state WHERE cluster='cluster'"
    ).fetchone()
    return float(row[0]) if row is not None else None


def update_job_usage(acct_conn, handle=None, now=None, job_records=None):
    """Decay old usage and add usage accrued by all jobs since the last update.

    ``job_records`` and ``now`` are injectable to make the interval calculation
    independently testable without a running Flux instance.
    """
    LOGGER.info(
        "beginning job-usage update for flux-accounting DB; "
        "slow response times may occur"
    )
    now = time.time() if now is None else float(now)
    acct_conn.row_factory = sqlite3.Row
    cur = acct_conn.cursor()
    last_update = _last_update(cur)
    if last_update is None:
        with acct_conn:
            cur.execute(
                "INSERT INTO usage_update_state (cluster, last_update) VALUES (?, ?)",
                ("cluster", now),
            )
        LOGGER.info("initialized continuous usage checkpoint at %s", now)
        return 0
    if now <= last_update:
        LOGGER.info("continuous usage is already current through %s", last_update)
        return 0

    if job_records is None:
        handle = flux.Flux() if handle is None else handle
        job_records = fetch_usage_jobs(handle, last_update)

    half_life = _config_float(
        cur, "exponential_decay_half_life", DEFAULT_DECAY_HALF_LIFE
    )
    retention = retention_factor(now - last_update, half_life)
    weights = get_usage_weights(cur)

    with acct_conn:
        acct_conn.execute("BEGIN IMMEDIATE")
        current_checkpoint = _last_update(cur)
        if current_checkpoint != last_update:
            raise RuntimeError("usage checkpoint changed during update")

        associations = cur.execute(
            """
            SELECT a.username, a.userid, a.bank, a.default_bank, a.job_usage,
                   b.ignore_older_than
            FROM association_table AS a
            JOIN bank_table AS b ON a.bank=b.bank
            """
        ).fetchall()
        association_by_key = {(row["userid"], row["bank"]): row for row in associations}
        default_bank_by_userid = {}
        for row in associations:
            if row["bank"] == row["default_bank"]:
                default_bank_by_userid[row["userid"]] = row["bank"]

        contributions = {}
        for job in job_records:
            bank = job.bank or default_bank_by_userid.get(job.userid)
            key = (job.userid, bank)
            if bank is None or key not in association_by_key:
                LOGGER.warning(
                    "skipping usage for job %s: no association for userid=%s bank=%s",
                    job.jobid,
                    job.userid,
                    bank or "<default>",
                )
                continue
            # A bank usage reset establishes a bank-local lower bound on the
            # interval that may be charged.  This is especially important for
            # running jobs: their post-reset runtime should accrue normally,
            # while their pre-reset runtime must not be reintroduced.
            interval_start = max(
                last_update, float(association_by_key[key]["ignore_older_than"])
            )
            contribution = job_contribution(job, interval_start, now, weights)
            contributions[key] = contributions.get(key, 0.0) + contribution

        for key, association in association_by_key.items():
            usage = retention * association["job_usage"] + contributions.get(key, 0.0)
            cur.execute(
                "UPDATE association_table SET job_usage=? WHERE username=? AND bank=?",
                (usage, association["username"], association["bank"]),
            )
            # In exponential mode period 0 mirrors the scalar usage. Older legacy
            # bins are cleared so detailed usage output cannot show stale values.
            cur.execute(
                """
                UPDATE job_usage_per_association_table SET value=CASE period
                    WHEN 0 THEN ? ELSE 0.0 END
                WHERE username=? AND bank=?
                """,
                (usage, association["username"], association["bank"]),
            )

        root = cur.execute(
            "SELECT bank FROM bank_table WHERE parent_bank=''"
        ).fetchone()
        if root is not None:
            calc_parent_bank_usage(acct_conn, cur, root[0])
        cur.execute(
            "UPDATE usage_update_state SET last_update=? WHERE cluster='cluster'",
            (now,),
        )

    LOGGER.info(
        "continuous usage updated through %s (interval=%ss, retention=%s)",
        now,
        now - last_update,
        retention,
    )
    LOGGER.info("job-usage update for flux-accounting DB now complete")
    return 0
