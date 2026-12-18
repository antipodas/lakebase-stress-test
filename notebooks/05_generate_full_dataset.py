# Databricks notebook source
# MAGIC %md # 05 · Generate Full Dataset (~500 GiB), HIGH COST, MULTI-HOUR
# MAGIC Requires explicit confirmation phrase. Review cost/duration/risks first.
# COMMAND ----------
# MAGIC %md
# MAGIC **Before running:** target 500 GiB (~175$/mo storage) + CU-hour compute, several hours,
# MAGIC COPY-based load, resumable checkpoints. Cleanup only affects `retail-stress-lab`.
# COMMAND ----------
# MAGIC %sh python scripts/generate.py --mode full_test --profile demo --confirm "CONFIRM FULL 500GB"
