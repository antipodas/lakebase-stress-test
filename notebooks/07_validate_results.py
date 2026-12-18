# Databricks notebook source
# MAGIC %md # 07 · Validate Results & Size
# MAGIC Runs integrity + physical size report (measurement_source=lakebase_pg).
# COMMAND ----------
# MAGIC %sh
# MAGIC HOST=$(databricks postgres list-endpoints projects/retail-stress-lab/branches/retail-stress-main -p demo -o json | jq -r '.[0].status.hosts.host')
# MAGIC TOKEN=$(databricks postgres generate-database-credential projects/retail-stress-lab/branches/retail-stress-main/endpoints/primary -p demo -o json | jq -r '.token')
# MAGIC EMAIL=$(databricks current-user me -p demo -o json | jq -r '.userName')
# MAGIC PGPASSWORD=$TOKEN psql "host=$HOST port=5432 dbname=retail_stress user=$EMAIL sslmode=require" -f sql/007_validation_queries.sql
