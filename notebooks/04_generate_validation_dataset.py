# Databricks notebook source
# MAGIC %md # 04 · Generate Validation Dataset (~10 GiB)
# MAGIC Calibrates sizes; enables all scenarios at low concurrency.
# COMMAND ----------
# MAGIC %sh python scripts/generate.py --mode validation_test --profile demo
