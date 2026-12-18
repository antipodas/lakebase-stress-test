# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Create Resources (Bootstrap)
# MAGIC Creates the isolated Lakebase project `retail-stress-lab`, branch, database and
# MAGIC applies schemas. Refuses to touch the protected a pre-existing project.

# COMMAND ----------
# MAGIC %sh
# MAGIC cd /Workspace/Repos/lakebase-stress-test 2>/dev/null || cd .
# MAGIC python scripts/bootstrap.py --profile demo --wait

# COMMAND ----------
# MAGIC %md Verify with `sql/007_validation_queries.sql` after data load.
