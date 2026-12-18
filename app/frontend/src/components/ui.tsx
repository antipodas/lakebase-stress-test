// Shared UI primitives: Card, StatTile, Badge, MeasurementBadge, StatusBadge,
// Progress, Modal/ConfirmModal, Drawer, Empty/Loading states.
import { useEffect, type ReactNode } from 'react';
import type { MeasurementSource, RunStatus } from '../lib/types';
import { IconClose } from './icons';

// ---- Card -----------------------------------------------------------------
export function Card({
  title,
  sub,
  action,
  children,
  className = '',
  pad = true,
}: {
  title?: ReactNode;
  sub?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  pad?: boolean;
}) {
  return (
    <div className={`card ${className}`}>
      {title && (
        <div className="card-header">
          <div className="hstack" style={{ gap: 8 }}>
            <h3>{title}</h3>
            {sub && <span className="card-sub">{sub}</span>}
          </div>
          {action}
        </div>
      )}
      {pad ? <div className="card-body">{children}</div> : children}
    </div>
  );
}

// ---- StatTile -------------------------------------------------------------
export function StatTile({
  label,
  value,
  unit,
  sub,
  source,
  accent = false,
}: {
  label: ReactNode;
  value: ReactNode;
  unit?: string;
  sub?: ReactNode;
  source?: MeasurementSource;
  accent?: boolean;
}) {
  return (
    <div className={`stat ${accent ? 'stat-accent' : ''}`}>
      <div className="stat-label">
        {label}
        {source && <MeasurementBadge source={source} />}
      </div>
      <div className="stat-value">
        {value}
        {unit && <span className="unit">{unit}</span>}
      </div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

// ---- Badges ---------------------------------------------------------------
type BadgeKind = 'neutral' | 'success' | 'warning' | 'danger' | 'info' | 'accent';
export function Badge({ kind = 'neutral', dot, children }: { kind?: BadgeKind; dot?: boolean; children: ReactNode }) {
  return (
    <span className={`badge badge-${kind}`}>
      {dot && <span className="badge-dot" />}
      {children}
    </span>
  );
}

const statusKind: Record<RunStatus, BadgeKind> = {
  PASSED: 'success',
  WARNING: 'warning',
  FAILED: 'danger',
  CANCELLED: 'neutral',
  INCOMPLETE: 'neutral',
  RUNNING: 'accent',
};
export function StatusBadge({ status }: { status: RunStatus }) {
  return (
    <Badge kind={statusKind[status]} dot>
      {status}
    </Badge>
  );
}

// ---- MeasurementBadge -----------------------------------------------------
const sourceLabel: Record<MeasurementSource, string> = {
  client: 'client',
  lakebase_pg: 'lakebase',
  databricks_api: 'dbx api',
  configured: 'config',
  not_available: 'n/a',
};
const sourceTitle: Record<MeasurementSource, string> = {
  client: 'Measured client-side by the load driver (not a Lakebase-internal metric).',
  lakebase_pg: 'Measured inside Lakebase Postgres (pg_stat / catalog).',
  databricks_api: 'Reported by the Databricks API (compute / autoscaling).',
  configured: 'A configured target/threshold, not a measured value.',
  not_available: 'Not available in this environment.',
};
export function MeasurementBadge({ source }: { source: MeasurementSource }) {
  return (
    <span className={`msrc msrc-${source}`} title={sourceTitle[source]}>
      {sourceLabel[source]}
    </span>
  );
}

// ---- Progress -------------------------------------------------------------
export function Progress({
  value,
  max = 100,
  kind,
  large,
}: {
  value: number;
  max?: number;
  kind?: 'success' | 'warning';
  large?: boolean;
}) {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  return (
    <div className={`progress ${large ? 'progress-lg' : ''}`}>
      <div className={`progress-bar ${kind ?? ''}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

// ---- Modal ----------------------------------------------------------------
export function Modal({
  title,
  children,
  footer,
  onClose,
  wide,
}: {
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [onClose]);
  return (
    <div className="modal-overlay" onClick={onClose} role="dialog" aria-modal="true">
      <div className="modal" style={wide ? { maxWidth: 720 } : undefined} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>{title}</h3>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

// ---- Drawer ---------------------------------------------------------------
export function Drawer({ title, sub, children, onClose }: { title: ReactNode; sub?: ReactNode; children: ReactNode; onClose: () => void }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [onClose]);
  return (
    <>
      <div className="drawer-overlay" onClick={onClose} />
      <div className="drawer" role="dialog" aria-modal="true">
        <div className="drawer-header">
          <div>
            <h3 style={{ fontSize: 16 }}>{title}</h3>
            {sub && <div className="tiny muted" style={{ marginTop: 2 }}>{sub}</div>}
          </div>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <IconClose className="btn-icon" />
          </button>
        </div>
        <div className="drawer-body">{children}</div>
      </div>
    </>
  );
}

// ---- Loading / Empty ------------------------------------------------------
export function SkeletonRows({ rows = 4, height = 46 }: { rows?: number; height?: number }) {
  return (
    <div className="vstack" style={{ gap: 10 }}>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="skeleton" style={{ height }} />
      ))}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <h4>{title}</h4>
      {children && <div className="small">{children}</div>}
    </div>
  );
}
