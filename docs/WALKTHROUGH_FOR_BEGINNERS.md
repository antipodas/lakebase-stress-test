# Beginner walkthrough: stress-testing a managed database

This page is for someone who has never used Databricks or run a database benchmark. It explains
what the lab does, why a business would care, what you will see on each screen, how to run it,
and how to shut it down so it stops costing money.

Back to the [main README](../README.md).

## What the lab shows and why it matters

Businesses run their online shops, point-of-sale systems and inventory on databases. When a
shop has a sale, a database gets many more customers asking questions at once: "is this item in
stock?", "what is in my cart?", "take my payment". If the database cannot keep up, pages load
slowly, carts time out, and customers leave.

This lab answers one question with numbers: **how much traffic can a managed Postgres database on
Databricks (Lakebase) handle before it gets too slow, and where does it start to fail?**

To answer it, the lab:

1. **Builds a fake but realistic retail company's data**: brands, stores, customers, products,
   orders, payments, shipments. Every company and person is invented. The size is controlled
   (1 GiB for a smoke test, 10 GiB for a validation run, up to 500 GiB for a full test).
2. **Sends a controlled mix of requests** at the database, for example mostly reads ("show this
   product") with some writes ("record this order"), at a chosen number of simultaneous users.
3. **Measures what the users would feel**: how fast each request came back, how many finished per
   second, and how many failed.
4. **Checks the result against pass/fail rules** set in advance (for example "95 out of 100
   requests must finish in under 50 milliseconds").

Why it matters for a business: before a big sale or launch, you want to know the database's real
limit, not a guess. A test like this tells you whether you need more capacity, which kinds of
queries are slow, and what happens when traffic spikes or stays high for hours.

## Words you will see

- **Databricks**: a cloud platform where companies store and analyse data. A **workspace** is one
  company's private area inside it.
- **Lakebase**: Databricks' managed Postgres database. "Managed" means Databricks runs the servers,
  backups and updates. You still choose the size and pay for it.
- **Postgres**: a widely used open-source database. Data lives in tables (like spreadsheets with
  strict column types), grouped into schemas (folders of tables).
- **Schema**: a named group of tables inside a database (here, five of them, such as `retail_core`).
- **App (Databricks App)**: a small web application that runs inside the workspace. This lab's web
  page is the App. It starts and stops tests and shows the results.
- **Job**: a background task that Databricks runs for you. The lab uses a Job for the heavy work
  (building data and running tests), so the web page stays responsive.
- **Serverless**: Databricks runs the Job on its own servers, and you pay only while it runs.
- **Dataset**: the set of fake retail data that the tests read and write.
- **Benchmark or stress test**: a controlled experiment that sends a known load and measures the
  result.
- **Concurrency**: how many simultaneous users (connections) the test simulates.
- **Connection**: one open line between a client and the database. Many requests share a pool of
  connections.
- **Operation**: one thing the test does, such as a read, an insert or an update.
- **Latency**: how long one operation takes, from request to answer. Measured in milliseconds (ms).
- **p50, p95, p99**: latency percentiles. p95 = "95 out of 100 operations were at least this fast,
  and the slowest 5 were slower". p99 shows the slowest 1 in 100, which is what unlucky customers feel.
- **Throughput**: how many operations finish per second, shown as "ops/s". It is the same idea as
  queries per second (QPS), the number people often quote for databases.
- **Error rate**: the share of operations that failed.
- **Timeout**: an operation that took longer than the allowed limit and was given up on.
- **CU (compute unit)**: the unit of database server capacity. Bigger capacity costs more per hour.
- **Stop**: pause the database's compute. Your data stays, but the compute charge stops.
- **Storage**: the disk space your data takes. You pay for it whether the database is running or not.

## What you will see, step by step

Every screen has the same sidebar on the left. The groups are **Workspace** (Overview, Schema and
Dataset), **Testing** (Workload Builder, Run Test, Live Metrics, Results and Analysis) and
**Tools** (Query Explorer, Operations).

Each number carries a small tag. **CLIENT** means the test measured it on the sending side.
**LAKEBASE** means it was read from the database itself. **DBX API** means it came from the
Databricks control plane. The lab never mixes these up, so a client-side delay is never presented
as a database internal.

### 1. Overview: is the lab ready?

![Overview screen](screenshots/overview.png)

The Overview is the front page. It shows:

- **Lakebase state**: whether the database is up. A dash means it has not been checked yet.
- **Dataset size**: how big the fake retail data is so far.
- **Autoscaling**: the database capacity in CU. Here it shows a dash because nothing is running.
- **Workers online**: how many background workers are reporting in. "No workers reported" means no
  test is running.
- **Connection identity** and **Dataset progress**: which database and user the lab uses, and how far
  the data build has got toward its target.
- **Last run**: the most recent completed test. "No completed runs yet" means you have not run one.

The screenshot shows this empty state (no workers, no completed runs), so most values are blank.
If your App looks the same after deploying, it is up but no data build or test has produced
anything yet.

### 2. Schema and Dataset: what the fake company looks like

![Schema and Dataset screen](screenshots/schema-dataset.png)

This page explains the data:

- **Total dataset**: the total size stored, with a percentage of the target. In this screenshot it
  reads 311.0 GiB, which is 62.2% of the 500 GiB target.
- **Functional**: the part that behaves like real retail data (orders, stock, customers).
- **Calibration**: extra filler data added only to reach the target size. It is labelled as filler
  so it is never confused with real business rows.
- **Master seed**: a fixed number that makes the data the same every time you build it, so two
  people get identical results.

The five schemas are listed below the cards. `retail_core` holds the reference data (brands,
products, customers), `retail_ops` holds the busy operational data (orders, payments, inventory),
`retail_bench` holds the test helpers, `retail_results` holds what each run produced, and
`retail_admin` holds the lab's own control data, including which resources it created.

### 3. Workload Builder and Run Test: setting up a test

You choose the kind of traffic (for example read-heavy, or a mix such as 70% reads, 20% writes and
10% others, which the profile names call `mixed_70_20_10`), the number of simultaneous users, and
how long the test runs. **Run Test** is where you launch it. Check the concurrency and duration
before you press Run: more users for longer means more load and, in a deployed workspace, more
compute cost.

### 4. Live Metrics: watching a run

![Live Metrics screen](screenshots/live-metrics.png)

While a test runs, this page updates every few seconds:

- **Throughput (ops/s)**: operations finished per second. Higher is better, up to the point where
  the database saturates.
- **Latency p99 (ms)**: the slow tail. Here the card reads 181 ms, with p50 at 6.8 ms and p95 at 53 ms.
  Read it as: most operations were quick, but the slowest 1 in 100 took 181 ms.
- **Active connections**: how many connections are open. The card shows 500 with "observed concurrency 500".
- **Autoscaling (CU)**: the capacity the database was using. The chart lines up with the test's steps.

The charts show how each number changed over time. The thin vertical markers appear each time the
concurrency level went up (for example 1, 5, 10, 25 ... 500 users). This is how you see the point
where latency starts to climb: the lines bend upward at a particular step. The **Errors and timeouts**
chart shows failures appearing, and the **Concurrency and connections** chart shows how many users
were actually connected.

### 5. Results and Analysis: did it pass?

![Results and Analysis screen (light theme)](screenshots/light-theme.png)

This screen is the final report for one completed run. The header shows the run ID, the profile
(here a validation run with a 70/20/10 mix), the time window and the dataset size. The **PASSED**
badge means every rule in the success table was met.

The four summary cards are the headline numbers: throughput (ops/s), p95 latency, p99 latency and
error rate, with the number of timeouts.

The **Success criteria** table is the most important part for a business decision. Each row has a
rule (for example "p95 latency at most 50 ms"), the threshold from the configuration, the value
observed and PASS or FAIL. A run that fails one row tells you which limit was crossed.

The tabs below the cards go deeper: **Percentiles** (the full p50 to p99.9 spread), **Errors** (grouped
by type) and **Compare** (this run against a baseline, so you can see whether a change helped or hurt).
The **CSV**, **JSON** and **Report** buttons export the same numbers for a spreadsheet, a script or a
document.

### 6. Query Explorer and Operations

**Query Explorer** shows the representative queries the test uses, so you can see what "a read"
means in SQL. **Operations** holds the runbook: how the lab is deployed, what it created and how to
clean it up.

## How to run it

Full commands are in the [README](../README.md) (Deploy and Run a workload). In short:

1. Install the Databricks CLI and set up a profile that can reach your workspace. Check the
   permissions list in the README first, because the deploy creates billable resources.
2. Build the database and the fake data (a small 1 GiB dataset takes a few minutes).
3. Deploy the App and the worker Job with `scripts/deploy_app.sh`.
4. Open the App, pick a workload on **Workload Builder**, and press **Run** on **Run Test**.
5. Watch **Live Metrics**, then read the verdict on **Results and Analysis**.

Start small. A smoke test with a short duration tells you whether everything works before you
spend an afternoon on a larger run.

## How to clean up (important)

Databricks bills while the database and the App are running, even when nobody is using them. A
forgotten deployment keeps charging. Before you walk away:

```bash
scripts/teardown.sh <your-profile> --dry-run     # read-only: is anything still deployed?
scripts/teardown.sh <your-profile> --stop-only   # pause compute, keep the data
scripts/teardown.sh <your-profile>               # delete everything the lab created (type DELETE)
```

- `--dry-run` changes nothing. It lists each piece the lab created and whether it still bills while
  idle. If it reports "Nothing from this demo is left", you are done.
- `--stop-only` is the quick pause if you will come back later. Your data stays.
- The full delete removes the App, the worker Job, the database and everything in it. Deleting the
  database deletes its data, so only do it when you no longer need the results.

The [README's Clean up section](../README.md#clean-up) lists exactly what is removed and in what order.
Set a budget alert in your Databricks account console too, so a forgotten deployment sends you a
notice before it becomes a surprise on the bill.
