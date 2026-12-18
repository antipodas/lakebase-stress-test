# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Discover Environment (read-only)
# MAGIC Validates the workspace/profile, Lakebase availability, catalog, permissions and quotas.
# MAGIC Prints a discovery summary. Creates nothing.

# COMMAND ----------
import subprocess, json
PROFILE = dbutils.widgets.get("profile") if "dbutils" in dir() else "demo"  # noqa

def cli(args):
    return subprocess.run(["databricks", *args, "--profile", PROFILE, "--output", "json"],
                          capture_output=True, text=True)

# COMMAND ----------
# MAGIC %md ## Identity & workspace
print(cli(["current-user", "me"]).stdout[:500])

# COMMAND ----------
# MAGIC %md ## Lakebase availability (Autoscaling + Provisioned)
print("Autoscaling projects:", cli(["postgres", "list-projects"]).stdout[:800])
print("Provisioned instances:", cli(["database", "list-database-instances"]).stdout[:800])

# COMMAND ----------
# MAGIC %md ## Catalogs (is `lakebase` free?)
print(cli(["catalogs", "list"]).stdout[:600])

# COMMAND ----------
# MAGIC %md ## Apps & warehouses
print(cli(["apps", "list"]).stdout[:400])
print(cli(["warehouses", "list"]).stdout[:400])

# COMMAND ----------
# MAGIC %md
