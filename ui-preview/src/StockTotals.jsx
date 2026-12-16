import React from 'react';
import './stockTotals.css';

const FIELDS = [
  ['useQuantity', '正品可用', 'stotal-primary'],
  ['currentQuantity', '当前库存', ''],
  ['lockedQuantity', '锁定', 'stotal-muted'],
];

export function formatQty(value) {
  if (value == null || (typeof value === 'number' && !Number.isFinite(value))) return null;
  const raw = String(value).trim();
  if (!raw) return null;
  const m = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(raw);
  if (!m) return { text: raw, neg: raw.startsWith('-') && /[1-9]/.test(raw) };
  const [, sign, intRaw, frac] = m;
  const intPart = intRaw.replace(/^0+(?=\d)/, '');
  const neg = sign === '-' && /[1-9]/.test(intPart + (frac || ''));
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return { text: `${neg ? '-' : ''}${grouped}${frac !== undefined ? `.${frac}` : ''}`, neg };
}

function UnitRow({ unit }) {
  return (
    <div className="stotal-unit">
      <div className="stotal-head">
        <span className="stotal-name">{unit.unitName || '—'}</span>
        {typeof unit.groups === 'number' && Number.isFinite(unit.groups) && (
          <span className="stotal-groups">{unit.groups.toLocaleString('zh-CN')} 个规格</span>
        )}
      </div>
      <dl className="stotal-metrics">
        {FIELDS.map(([key, label, tone]) => {
          const partial = unit.partial?.[key];
          const fmt = formatQty(partial ? partial.sum : unit[key]);
          return (
            <div className={tone ? `stotal-item ${tone}` : 'stotal-item'} key={key}>
              <dt className="stotal-label">{label}</dt>
              {fmt ? (
                <dd className={fmt.neg ? 'stotal-val stotal-neg' : 'stotal-val'}>
                  {partial && '已知 '}{fmt.text}
                  {partial && <small>（缺 {partial.missing.toLocaleString('zh-CN')} 个规格）</small>}
                </dd>
              ) : (
                <dd className="stotal-val stotal-unk">未提供</dd>
              )}
            </div>
          );
        })}
      </dl>
    </div>
  );
}

export function StockTotals({ units }) {
  if (!Array.isArray(units) || units.length === 0) return null;
  const head = units.slice(0, 2);
  const rest = units.slice(2);
  return (
    <div className="stotal">
      <div className="stotal-list">
        {head.map((u, i) => <UnitRow key={`${u.unitName ?? ''}-${i}`} unit={u} />)}
      </div>
      {rest.length > 0 && (
        <details className="stotal-more">
          <summary className="stotal-summary">其余 {rest.length} 个单位</summary>
          <div className="stotal-list stotal-rest">
            {rest.map((u, i) => <UnitRow key={`${u.unitName ?? ''}-${i + 2}`} unit={u} />)}
          </div>
        </details>
      )}
    </div>
  );
}
