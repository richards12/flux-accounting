# Continuous Usage Decay: Reviewer Guide

This branch is a model implementation for discussion with Flux developers. It
changes job-usage accounting, but not the weighted-tree fair-share algorithm
that consumes `association_table.job_usage`.

The branch is based on upstream commit
`61551e13682b2495543936922c4022b8127d3eb7`. The implementation reviewed and
tested here is commit `fe8d370`.

## Motivation

The existing periodic calculation presents two related problems for large
jobs:

1. Only completed jobs are added to usage. A large allocation can therefore
   arrive in the usage tally as one very large increment at job completion.
2. The result is sensitive to completion time relative to a bin rotation. A
   contribution added just after a rotation remains undiscounted for almost a
   week, while the same contribution added just before a rotation is
   discounted almost immediately.

The proposed calculation charges running jobs incrementally and replaces the
explicit weekly bins with elapsed-time exponential decay.

## Proposed calculation

For each global update interval `[t0, t1)`, the implementation calculates the
weighted resource-seconds accumulated by every running or newly inactive job:

```text
C_interval = sum((nodes * node_weight
                + cores * core_weight
                + GPUs * gpu_weight)
                * overlap(job runtime, [t0, t1)))
```

It then updates each association with:

```text
U_new = C_interval + 2^(-(t1 - t0) / H) * U_old
```

`H` is the configurable half-life. Its default is 604800 seconds (one week),
so 50 percent of a contribution remains after one week and 6.25 percent after
four weeks. At an exactly hourly cadence, the equivalent coefficient in
`U_new = C + (1 - alpha) * U_old` is approximately:

```text
alpha = 1 - 2^(-3600 / 604800) = 0.004117376
```

The calculation uses actual elapsed time, rather than assuming that the update
ran on schedule. A delayed update therefore applies the appropriate decay and
charges the complete elapsed runtime interval.

All usage accrued during an interval is added at the end of that interval. The
prototype does not decay individual resource-seconds according to their exact
accrual time within the interval. At an hourly cadence this approximation is
small relative to a one-week half-life, but it is an explicit design choice
that should be reviewed.

## Interval and job-state semantics

- `usage_update_state.last_update` is one global checkpoint shared by all
  associations in the cluster database.
- Runtime intervals are half-open: `[last_update, now)`.
- Each update queries both jobs currently in RUNNING state and jobs that became
  inactive after `last_update`.
- A job may change state while those two queries are in flight. Results are
  deduplicated by job ID, with the inactive record preferred, so the interval
  is charged once and its actual end time is retained.
- A job is charged to its explicitly selected bank. If no bank is present in
  its jobspec, its user's default bank is used.
- A job without a matching `(userid, bank)` association is skipped with a
  warning.
- Resource weights retain their existing meanings and defaults. With default
  weights, usage is node-seconds.
- A bank-local `ignore_older_than` timestamp, set by `clear-usage`, bounds the
  interval that may be charged. A job that remains running begins accumulating
  usage again after the reset, but its pre-reset runtime is not restored.

The scalar result is stored in `association_table.job_usage`. Bank usage is
then recomputed from association usage using the existing parent-bank
aggregation. The weighted-tree fair-share code is unchanged.

## Storage and configuration

Two configuration entries are added:

| Key | Default | Meaning |
| --- | --- | --- |
| `usage_calculation_mode` | `exponential` | Selects `exponential` or legacy `periodic` accounting. |
| `exponential_decay_half_life` | `604800` | Exponential half-life in seconds; FSD input is accepted by the configuration command. |

The `usage_update_state` table contains the global checkpoint. A new database
initializes it at database creation time. A schema upgrade initializes it at
upgrade time, preventing the first exponential update from replaying earlier
job runtime.

In exponential mode, `job_usage_per_association_table` period 0 mirrors the
complete scalar usage and older periods are cleared. This preserves existing
reporting interfaces without representing the exponential history as bins.

The original bin-based calculation remains available with:

```console
flux account edit-config usage_calculation_mode=periodic
```

Switching from periodic mode to exponential mode establishes a new checkpoint
at the time of the configuration change. The first exponential update does not
replay runtime from the preceding periodic interval.

## Transaction and concurrency behavior

Job records are fetched before beginning the database write transaction. The
update then obtains a SQLite `BEGIN IMMEDIATE` transaction and verifies that
the checkpoint has not changed. A concurrent updater that observed the old
checkpoint fails rather than charging the interval twice. Association usage,
the period-0 mirrors, parent-bank aggregates, and the new checkpoint are
committed together.

## Code-review map

Recommended review order:

1. `src/bindings/python/fluxacct/accounting/continuous_usage.py`
   implements interval overlap, job retrieval and deduplication, decay, and
   the atomic database update.
2. `src/cmd/flux-account-update-usage.py` dispatches to exponential or
   periodic accounting.
3. `src/bindings/python/fluxacct/accounting/create_db.py` and
   `src/cmd/flux-account-update-db.py` define new-database and migration
   behavior.
4. `src/bindings/python/fluxacct/accounting/db_info_subcommands.py` validates
   configuration and resets the checkpoint when exponential mode is enabled.
5. `t/python/t1024_continuous_usage.py` covers the new calculation's central
   invariants.
6. `doc/components/job-usage-calculation.rst` describes the administrator and
   user-facing behavior.

The branch changes 24 files relative to its upstream base: 637 insertions and
73 deletions.

## Test evidence

The complete flux-accounting suite was run in the repository's Ubuntu Noble
`checks-builder` container on ARM64, using:

- flux-accounting `0.59.1-36-gfe8d370`
- Flux Core `0.87.0-105-g9cbaa303d`

Results from the final run were:

| Test group | Result |
| --- | --- |
| Compiled tests | 150 passed |
| Documentation spelling | 41 passed |
| Integration, Python, and Valgrind tests | 1,894 passed, 5 skipped, 1 expected failure |
| Unexpected failures or errors | 0 |

Focused tests cover:

- the default one-week half-life;
- incremental charging of a running job;
- a newly completed job's overlap with the current interval;
- the running-to-completed transition without double charging;
- delayed updates using actual elapsed time; and
- clearing usage while a job continues to run.

## Questions for Flux maintainers

The following decisions deserve explicit maintainer review:

1. **Default versus opt-in:** Should new and upgraded databases default to
   exponential accounting, or should the feature initially be opt-in?
2. **Intra-interval decay:** Is adding all interval usage at `t1` appropriate,
   or should contributions be integrated with decay over their time of
   accrual? How does that choice interact with the supported update cadence?
3. **Job query consistency:** Is querying RUNNING and recently inactive jobs
   separately, then preferring the inactive record on duplicate job IDs,
   sufficient for production race and retention behavior?
4. **Resource history:** `job_contribution()` applies the allocation returned
   for a job to its entire overlap with the update interval. If an allocation
   can change or be partially released during that interval, does Flux expose
   enough timestamped allocation history to reconstruct the correct
   resource-seconds? If not, what approximation should accounting define?
5. **Compatibility transitions:** What should happen to scalar usage and the
   legacy bin representation when switching from exponential back to periodic
   mode? Should switching modes require an explicit reset?
6. **Reporting:** Is mirroring the scalar exponential value in period 0 the
   best compatibility behavior, or should the detailed-bin interface report
   that a bin breakdown is unavailable?
7. **Scale:** Is fetching every running job plus all newly inactive jobs once
   per update acceptable at expected cluster scale, or should accounting
   consume an event stream or persist per-job checkpoints?
8. **Failure policy:** The command currently logs broad runtime exceptions and
   exits after rollback. Should an unsuccessful update return a nonzero status
   so the service manager can detect and retry it?

## Scope and non-goals

This is a model implementation intended to make the policy concrete enough to
evaluate. It does not change:

- the hierarchical weighted-tree fair-share ranking algorithm;
- association or bank share definitions;
- the service's normal update schedule; or
- historical job-record retention policy.

Documentation corrections that describe the unmodified upstream weighted-tree
algorithm are maintained on a separate branch and are not prerequisites for
reviewing this prototype.
