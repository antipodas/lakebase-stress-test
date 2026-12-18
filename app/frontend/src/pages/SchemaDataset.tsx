import { useMemo, useState } from 'react';
import { getSchema, refreshSchema } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, StatTile, Badge, Drawer, MeasurementBadge, Progress, SkeletonRows } from '../components/ui';
import { IconRefresh, IconDatabase } from '../components/icons';
import { formatBytes, formatNumber, formatPct } from '../lib/format';
import type { TableInfo, OpKind } from '../lib/types';

const SCHEMA_COLORS: Record<string, string> = {
  retail_core: 'var(--chart-2)',
  retail_ops: 'var(--chart-1)',
  retail_bench: 'var(--chart-3)',
  retail_results: 'var(--chart-4)',
  retail_admin: 'var(--chart-5)',
};

const opBadge: Record<OpKind, 'info' | 'success' | 'warning' | 'danger'> = {
  select: 'info',
  insert: 'success',
  update: 'warning',
  delete: 'danger',
};

export default function SchemaDataset() {
  const { data, loading, refetch } = useAsync(getSchema, []);
  const [refreshing, setRefreshing] = useState(false);
  const [selected, setSelected] = useState<TableInfo | null>(null);
  const [schemaFilter, setSchemaFilter] = useState<string | null>(null);

  const doRefresh = async () => {
    setRefreshing(true);
    await refreshSchema().catch(() => {});
    refetch();
    setTimeout(() => setRefreshing(false), 500);
  };

  const tables = data?.tables ?? [];
  const filtered = schemaFilter ? tables.filter((t) => t.schema === schemaFilter) : tables;

  const bySchema = useMemo(() => {
    const m = new Map<string, TableInfo[]>();
    tables.forEach((t) => {
      if (!m.has(t.schema)) m.set(t.schema, []);
      m.get(t.schema)!.push(t);
    });
    return m;
  }, [tables]);

  const dataset = data?.dataset;
  const datasetPct = dataset ? (dataset.total_bytes / dataset.target_bytes) * 100 : 0;

  return (
    <div className="page">
      <div className="page-header">
        <div className="spread wrap">
          <div>
            <h2>Schema &amp; Dataset</h2>
            <p className="lead">
              A realistic, fully synthetic retail model spread across five Postgres schemas. Functional domain data
              (<span className="mono">retail_core</span>, <span className="mono">retail_ops</span>) is padded with
              calibration payloads (<span className="mono">retail_bench</span>) to reach the 500 GiB physical target
              without distorting query semantics.
            </p>
          </div>
          <button className="btn" onClick={doRefresh} disabled={refreshing}>
            <IconRefresh className="btn-icon" style={refreshing ? { animation: 'spin 0.8s linear infinite' } : undefined} />
            {refreshing ? 'Refreshing…' : 'Refresh stats'}
          </button>
        </div>
      </div>

      {/* Dataset summary */}
      <div className="grid grid-4">
        <StatTile label="Total dataset" value={dataset ? formatBytes(dataset.total_bytes) : ', '} sub={dataset ? `${formatPct(datasetPct, 1)} of target` : ''} source="lakebase_pg" accent />
        <StatTile label="Functional" value={dataset ? formatBytes(dataset.functional_bytes) : ', '} sub="core + ops (real semantics)" source="lakebase_pg" />
        <StatTile label="Calibration" value={dataset ? formatBytes(dataset.calibration_bytes) : ', '} sub="bench payload padding" source="lakebase_pg" />
        <StatTile label="Master seed" value={dataset ? dataset.seed : ', '} sub={dataset ? `window ${dataset.time_window.start} → ${dataset.time_window.end}` : ''} source="configured" />
      </div>

      {/* Architecture explanation */}
      <div className="section-title">Architecture</div>
      <Card title="How the dataset is organized">
        <div className="grid grid-2" style={{ gap: 20 }}>
          <div className="vstack" style={{ gap: 10 }}>
            <ArchPoint color={SCHEMA_COLORS.retail_core} name="retail_core">
              Master / dimensional entities, brands, products, variants (SKU), customers, stores, suppliers. Read-heavy,
              relatively stable, heavily referenced by foreign keys.
            </ArchPoint>
            <ArchPoint color={SCHEMA_COLORS.retail_ops} name="retail_ops">
              Operational + inventory, orders, order items, payments, shipments, inventory, behavioral events. The
              high-volume write and mixed-read surface where OLTP pressure concentrates.
            </ArchPoint>
            <ArchPoint color={SCHEMA_COLORS.retail_bench} name="retail_bench">
              Benchmark control, wide calibration payloads to tune physical size, deliberately hot keys for contention
              scenarios, and versioned workload profiles.
            </ArchPoint>
          </div>
          <div className="vstack" style={{ gap: 10 }}>
            <ArchPoint color={SCHEMA_COLORS.retail_results} name="retail_results">
              Results, every run, its aggregated per-window samples, per-operation metrics, grouped errors, resource
              metrics, and comparisons. Each metric row carries a <span className="mono">measurement_source</span>.
            </ArchPoint>
            <ArchPoint color={SCHEMA_COLORS.retail_admin} name="retail_admin">
              Admin / control, demo config, resumable load checkpoints, advisory run locks, and an audit of resources
              this lab created (so cleanup only ever touches its own).
            </ArchPoint>
            <div className="callout callout-info">
              <strong>Measurement discipline.</strong> Size numbers come from the Postgres catalog
              (<span className="mono">pg_total_relation_size</span>), tagged <MeasurementBadge source="lakebase_pg" />.
              Throughput and latency measured by the driver are tagged <MeasurementBadge source="client" />, never
              conflated with Lakebase-internal metrics.
            </div>
          </div>
        </div>
      </Card>

      {/* Relationship diagram */}
      <div className="section-title">Table relationships</div>
      <Card title="Entity map" sub="grouped by schema · foreign-key links listed per table">
        {loading ? (
          <SkeletonRows rows={3} height={120} />
        ) : (
          <>
            <div className="grid grid-3" style={{ alignItems: 'start' }}>
              {['retail_core', 'retail_ops', 'retail_bench'].map((sch) => (
                <div className="diagram-schema" key={sch}>
                  <div className="diagram-schema-head" style={{ background: SCHEMA_COLORS[sch] }}>
                    {sch} · {bySchema.get(sch)?.length ?? 0} tables
                  </div>
                  {(bySchema.get(sch) ?? []).map((t) => (
                    <div className="diagram-node" key={t.name} onClick={() => setSelected(t)} title="View DDL & details">
                      <span className="node-name">{t.name}</span>
                      <span className="tiny muted nowrap">{t.fks.length ? `${t.fks.length} FK` : 'root'}</span>
                    </div>
                  ))}
                </div>
              ))}
            </div>
            <div className="divider" />
            <div className="small secondary">
              <strong>Key FK chains.</strong>{' '}
              <span className="mono">order_items → orders → customers/stores</span> ·{' '}
              <span className="mono">order_items/inventory → product_variants → products → categories/brands/suppliers</span> ·{' '}
              <span className="mono">payments/shipments/returns → orders</span>. Click any table for its full DDL and foreign keys.
            </div>
          </>
        )}
      </Card>

      {/* Schemas list */}
      <div className="section-title">Schemas</div>
      <div className="grid grid-auto">
        {(data?.schemas ?? []).map((s) => (
          <div className="card card-pad" key={s.name} style={{ cursor: 'pointer', borderLeft: `3px solid ${SCHEMA_COLORS[s.name] ?? 'var(--border)'}` }} onClick={() => setSchemaFilter(schemaFilter === s.name ? null : s.name)}>
            <div className="spread">
              <span className="mono strong">{s.name}</span>
              {schemaFilter === s.name && <Badge kind="accent">filtered</Badge>}
            </div>
            <p className="tiny secondary" style={{ marginTop: 6 }}>{s.description}</p>
          </div>
        ))}
      </div>

      {/* Tables table */}
      <div className="section-title">
        <span className="spread">
          <span>Tables {schemaFilter && <>· filtered to <span className="mono">{schemaFilter}</span></>}</span>
        </span>
      </div>
      <div className="hstack wrap" style={{ marginBottom: 12, gap: 8 }}>
        <button className={`chip ${!schemaFilter ? 'active' : ''}`} onClick={() => setSchemaFilter(null)}>All schemas</button>
        {(data?.schemas ?? []).filter((s) => bySchema.has(s.name)).map((s) => (
          <button key={s.name} className={`chip ${schemaFilter === s.name ? 'active' : ''}`} onClick={() => setSchemaFilter(s.name)}>{s.name}</button>
        ))}
      </div>

      <Card pad={false}>
        <div className="table-wrap" style={{ border: 'none' }}>
          <table className="data">
            <thead>
              <tr>
                <th>Table</th>
                <th>Kind</th>
                <th>PK</th>
                <th className="num">FKs</th>
                <th className="num">Rows</th>
                <th className="num">Table</th>
                <th className="num">Index</th>
                <th className="num">Total <MeasurementBadge source="lakebase_pg" /></th>
                <th>Tested by</th>
              </tr>
            </thead>
            <tbody>
              {loading && (
                <tr><td colSpan={9}><SkeletonRows rows={6} height={28} /></td></tr>
              )}
              {filtered.map((t) => (
                <tr key={`${t.schema}.${t.name}`} className="clickable" onClick={() => setSelected(t)}>
                  <td className="strong">
                    <span className="mono tiny muted">{t.schema}.</span>
                    <span className="mono">{t.name}</span>
                    <div className="tiny muted" style={{ fontWeight: 400 }}>{t.description}</div>
                  </td>
                  <td>
                    {t.is_calibration ? <Badge kind="warning">calibration</Badge> : t.is_functional ? <Badge kind="success">functional</Badge> : <Badge kind="neutral">control</Badge>}
                  </td>
                  <td className="mono tiny">{t.pk.join(', ')}</td>
                  <td className="num">{t.fks.length}</td>
                  <td className="num">{formatNumber(t.rows)}</td>
                  <td className="num">{formatBytes(t.table_bytes)}</td>
                  <td className="num muted">{formatBytes(t.index_bytes)}</td>
                  <td className="num strong">{formatBytes(t.total_bytes)}</td>
                  <td>
                    <span className="hstack" style={{ gap: 4 }}>
                      {t.tested_by && t.tested_by.length > 0 ? (
                        t.tested_by.map((op) => <Badge key={op} kind={opBadge[op]}>{op}</Badge>)
                      ) : (
                        <span className="tiny muted">, </span>
                      )}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {/* OLTP vs boundary queries + limitations */}
      <div className="grid grid-2" style={{ marginTop: 20 }}>
        <Card title="Query classification">
          <p className="small secondary" style={{ marginBottom: 12 }}>
            The workload exercises point lookups, indexed range scans, header/line joins, and controlled writes as
            <strong> OLTP</strong>. Aggregations and wide group-bys run as <strong>boundary / OLAP</strong> to locate
            where Lakebase’s OLTP profile begins to degrade.
          </p>
          <dl className="kv">
            <dt><Badge kind="success">OLTP</Badge></dt>
            <dd className="secondary" style={{ textAlign: 'left' }}>point lookups, indexed ranges, order joins, inserts/updates</dd>
            <dt><Badge kind="warning">Boundary</Badge></dt>
            <dd className="secondary" style={{ textAlign: 'left' }}>revenue by region, top products, full group-bys</dd>
          </dl>
        </Card>
        <Card title="Limitations & notes">
          <ul className="small secondary" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.7 }}>
            <li>All data is <strong>synthetic</strong>; customer handles are pseudonymous, no real PII.</li>
            <li><span className="mono">customer_events.product_id</span> is a soft reference (FK omitted for load speed).</li>
            <li>Calibration payloads inflate physical size only, excluded from functional query semantics.</li>
            <li>Row counts are live estimates from <span className="mono">pg_stat_user_tables</span>; sizes from the catalog.</li>
            <li>Deletes are exercised only on <span className="mono">customer_events</span> (append-heavy, safe to prune).</li>
          </ul>
        </Card>
      </div>

      {selected && (
        <Drawer
          title={<span className="hstack" style={{ gap: 8 }}><IconDatabase width={16} height={16} /><span className="mono">{selected.schema}.{selected.name}</span></span>}
          sub={selected.description}
          onClose={() => setSelected(null)}
        >
          <div className="grid grid-2" style={{ gap: 12, marginBottom: 18 }}>
            <StatTile label="Rows" value={formatNumber(selected.rows)} source="lakebase_pg" />
            <StatTile label="Total size" value={formatBytes(selected.total_bytes)} sub={`${formatBytes(selected.table_bytes)} table + ${formatBytes(selected.index_bytes)} index`} source="lakebase_pg" />
          </div>

          <div className="field-label" style={{ marginBottom: 6 }}>Index / table split</div>
          <Progress value={selected.table_bytes} max={selected.total_bytes} />
          <div className="tiny muted" style={{ marginTop: 6, marginBottom: 18 }}>
            {formatPct((selected.table_bytes / selected.total_bytes) * 100, 0)} heap · {formatPct((selected.index_bytes / selected.total_bytes) * 100, 0)} indexes
          </div>

          <div className="field-label" style={{ marginBottom: 6 }}>Primary key</div>
          <div className="mono small secondary" style={{ marginBottom: 16 }}>{selected.pk.join(', ') || ', '}</div>

          <div className="field-label" style={{ marginBottom: 6 }}>Foreign keys</div>
          {selected.fks.length ? (
            <div className="table-wrap" style={{ marginBottom: 16 }}>
              <table className="data">
                <thead><tr><th>Column</th><th>References</th></tr></thead>
                <tbody>
                  {selected.fks.map((fk, i) => (
                    <tr key={i}>
                      <td className="mono strong">{fk.column}</td>
                      <td className="mono">{fk.references_table}.{fk.references_column}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="small muted" style={{ marginBottom: 16 }}>No outbound foreign keys (root / reference table).</div>
          )}

          <div className="field-label" style={{ marginBottom: 6 }}>DDL</div>
          <pre className="code">{selected.ddl}</pre>
        </Drawer>
      )}

      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}

function ArchPoint({ color, name, children }: { color: string; name: string; children: React.ReactNode }) {
  return (
    <div className="hstack" style={{ alignItems: 'flex-start', gap: 12 }}>
      <span style={{ width: 4, alignSelf: 'stretch', background: color, borderRadius: 3, flexShrink: 0 }} />
      <div>
        <span className="mono strong">{name}</span>
        <p className="small secondary" style={{ marginTop: 3 }}>{children}</p>
      </div>
    </div>
  );
}
