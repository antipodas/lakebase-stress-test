import { useState } from 'react';
import { getQueries, runQuery } from '../lib/api';
import { useAsync } from '../lib/hooks';
import { Card, Badge, MeasurementBadge, Empty } from '../components/ui';
import { IconRun, IconQuery } from '../components/icons';
import { formatMs } from '../lib/format';
import type { QueryCatalogEntry, QueryRunResult } from '../lib/types';

const typeBadge: Record<string, 'info' | 'success' | 'warning' | 'accent' | 'neutral'> = {
  point: 'info',
  range: 'info',
  join: 'accent',
  agg: 'warning',
  write: 'success',
};

export default function QueryExplorer() {
  const { data: queries } = useAsync(getQueries, []);
  const [selected, setSelected] = useState<QueryCatalogEntry | null>(null);
  const [params, setParams] = useState('');
  const [result, setResult] = useState<QueryRunResult | null>(null);
  const [running, setRunning] = useState(false);
  const [oltpOnly, setOltpOnly] = useState<'all' | 'oltp' | 'boundary'>('all');

  const list = (queries ?? []).filter((q) =>
    oltpOnly === 'all' ? true : oltpOnly === 'oltp' ? q.is_oltp : !q.is_oltp
  );

  const pick = (q: QueryCatalogEntry) => {
    setSelected(q);
    setResult(null);
    setParams('');
  };

  const execute = async () => {
    if (!selected) return;
    setRunning(true);
    const parsed = params
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await runQuery(selected.query_key, parsed);
    setResult(res);
    setRunning(false);
  };

  const isWrite = selected?.query_type === 'write';

  return (
    <div className="page">
      <div className="page-header">
        <h2>Query Explorer</h2>
        <p className="lead">
          A curated catalog of representative queries the workloads exercise. Run read / curated queries in a controlled
          way, arbitrary or destructive SQL is not permitted here. Every result surfaces its measurement source.
        </p>
      </div>

      <div className="callout callout-info" style={{ marginBottom: 20 }}>
        <strong>Controlled execution.</strong> Only cataloged, parameterized read queries can run. Write-path entries are
        shown for reference but are disabled in the explorer, they execute only inside a governed benchmark run.
      </div>

      <div className="hstack wrap" style={{ marginBottom: 16, gap: 8 }}>
        {(['all', 'oltp', 'boundary'] as const).map((f) => (
          <button key={f} className={`chip ${oltpOnly === f ? 'active' : ''}`} onClick={() => setOltpOnly(f)}>
            {f === 'all' ? 'All queries' : f === 'oltp' ? 'OLTP' : 'Boundary / OLAP'}
          </button>
        ))}
      </div>

      <div className="grid grid-2" style={{ alignItems: 'start' }}>
        {/* Catalog */}
        <Card title="Query catalog" sub={`${list.length} queries`}>
          <div className="vstack" style={{ gap: 6 }}>
            {list.map((q) => (
              <button
                key={q.query_key}
                onClick={() => pick(q)}
                className="card card-pad"
                style={{
                  textAlign: 'left',
                  cursor: 'pointer',
                  padding: '11px 14px',
                  border: selected?.query_key === q.query_key ? '1px solid var(--accent)' : undefined,
                  background: selected?.query_key === q.query_key ? 'var(--accent-soft)' : undefined,
                }}
              >
                <div className="spread" style={{ marginBottom: 4 }}>
                  <span className="mono strong small">{q.query_key}</span>
                  <span className="hstack" style={{ gap: 5 }}>
                    <Badge kind={typeBadge[q.query_type] ?? 'neutral'}>{q.query_type}</Badge>
                    <Badge kind={q.is_oltp ? 'success' : 'warning'}>{q.is_oltp ? 'OLTP' : 'boundary'}</Badge>
                  </span>
                </div>
                <div className="tiny secondary">{q.description}</div>
                <div className="tiny muted mono" style={{ marginTop: 3 }}>{q.table_name}</div>
              </button>
            ))}
            {!list.length && <Empty title="No queries" />}
          </div>
        </Card>

        {/* Runner */}
        <div className="vstack" style={{ gap: 16 }}>
          <Card title={selected ? <span className="mono">{selected.query_key}</span> : 'Select a query'} sub={selected?.table_name}>
            {!selected ? (
              <Empty title="Nothing selected"><span className="hstack" style={{ justifyContent: 'center', gap: 6 }}><IconQuery width={14} height={14} /> Pick a query from the catalog.</span></Empty>
            ) : (
              <>
                <div className="field-label" style={{ marginBottom: 6 }}>Logical SQL</div>
                <pre className="code" style={{ marginBottom: 16 }}>{selected.logical_sql}</pre>

                <div className="field">
                  <span className="field-label">Parameters (comma-separated)</span>
                  <input
                    type="text"
                    placeholder={isWrite ? 'writes disabled in explorer' : 'e.g. 100234'}
                    value={params}
                    onChange={(e) => setParams(e.target.value)}
                    disabled={isWrite}
                    className="mono"
                  />
                  <span className="field-hint">Positional params bind to $1, $2, … in the SQL above.</span>
                </div>

                <div className="hstack" style={{ marginTop: 14, gap: 10 }}>
                  <button className="btn btn-primary" onClick={execute} disabled={running || isWrite}>
                    <IconRun className="btn-icon" /> {running ? 'Running…' : 'Run query'}
                  </button>
                  {isWrite && <Badge kind="danger">write disabled</Badge>}
                </div>
              </>
            )}
          </Card>

          {result && (
            <Card
              title="Result"
              action={
                <span className="hstack" style={{ gap: 10 }}>
                  <span className="tiny muted">{formatMs(result.elapsed_ms)}</span>
                  <MeasurementBadge source={result.measurement_source} />
                </span>
              }
              pad={false}
            >
              {result.rows.length ? (
                <div className="table-wrap" style={{ border: 'none' }}>
                  <table className="data">
                    <thead>
                      <tr>{Object.keys(result.rows[0]).map((k) => <th key={k}>{k}</th>)}</tr>
                    </thead>
                    <tbody>
                      {result.rows.map((row, i) => (
                        <tr key={i}>
                          {Object.values(row).map((v, j) => (
                            <td key={j} className="mono tiny">{String(v)}</td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="card-body"><Empty title="0 rows" /></div>
              )}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
