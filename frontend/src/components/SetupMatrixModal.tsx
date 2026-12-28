import { useMemo, useState } from 'react';
import { Grid3x3, X } from 'lucide-react';
import type { ProductDTO, SetupMatrix } from '../types/vsm';
import {
  TIME_UNITS,
  readTimeUnit,
  secToUnit,
  unitLabel,
  unitToSec,
  writeTimeUnit,
} from '../utils/timeUnits';
import type { TimeUnit } from '../utils/timeUnits';

interface Props {
  nodeLabel: string;
  products: ProductDTO[];
  initialMatrix: SetupMatrix;
  onSave: (matrix: SetupMatrix) => void;
  onClose: () => void;
}

export function SetupMatrixModal({
  nodeLabel,
  products,
  initialMatrix,
  onSave,
  onClose,
}: Props) {
  const productNames = useMemo(() => {
    const names = products.map((p) => p.name);
    for (const src of Object.keys(initialMatrix)) {
      if (!names.includes(src)) names.push(src);
      for (const dst of Object.keys(initialMatrix[src] ?? {})) {
        if (!names.includes(dst)) names.push(dst);
      }
    }
    return names.length > 0 ? names : ['产品 A', '产品 B'];
  }, [products, initialMatrix]);

  const [matrix, setMatrix] = useState<SetupMatrix>(() => {
    const copy: SetupMatrix = {};
    for (const s of productNames) {
      copy[s] = {};
      for (const d of productNames) {
        copy[s][d] = s === d ? 0 : Number(initialMatrix[s]?.[d] ?? 0);
      }
    }
    return copy;
  });

  // #36 阶段 2：矩阵级录入 / 展示单位（存储始终为秒，偏好只存本地）
  const [unit, setUnit] = useState<TimeUnit>(() => readTimeUnit('setupMatrix'));
  const [uniformSec, setUniformSec] = useState(600);

  const handleCellChange = (src: string, dst: string, val: number) => {
    setMatrix((prev) => ({
      ...prev,
      [src]: {
        ...(prev[src] ?? {}),
        [dst]: Math.max(0, Number.isFinite(val) ? val : 0),
      },
    }));
  };

  const handleFillOffDiagonal = () => {
    setMatrix((prev) => {
      const next: SetupMatrix = {};
      for (const s of productNames) {
        next[s] = { ...(prev[s] ?? {}) };
        for (const d of productNames) {
          next[s][d] = s === d ? 0 : Math.max(0, uniformSec);
        }
      }
      return next;
    });
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div className="modal-title-row">
            <Grid3x3 size={16} />
            <strong>换型矩阵编辑器 — {nodeLabel}</strong>
          </div>
          <button type="button" className="icon-btn-sm" onClick={onClose} title="关闭">
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="matrix-toolbar">
            <span>行：上一生产产品 → 列：下一切换产品（单位：{unitLabel(unit)}）</span>
            <div className="matrix-fill-box">
              <select
                className="select-input time-unit-select"
                aria-label="换型矩阵 单位"
                value={unit}
                onChange={(e) => {
                  const next = e.target.value as TimeUnit;
                  setUnit(next);
                  writeTimeUnit('setupMatrix', next);
                }}
              >
                {TIME_UNITS.map((u) => (
                  <option key={u.value} value={u.value}>
                    {u.label}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min={0}
                step={unit === 'sec' ? 60 : 'any'}
                value={secToUnit(uniformSec, unit)}
                onChange={(e) => setUniformSec(unitToSec(Number(e.target.value) || 0, unit))}
              />
              <button type="button" className="btn-secondary" onClick={handleFillOffDiagonal}>
                批量填充非对角值
              </button>
            </div>
          </div>

          <div className="matrix-table-scroll">
            <table className="data-table matrix-table">
              <thead>
                <tr>
                  <th>来源 \ 目标</th>
                  {productNames.map((dst) => (
                    <th key={dst}>{dst}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {productNames.map((src) => (
                  <tr key={src}>
                    <td className="matrix-row-head">{src}</td>
                    {productNames.map((dst) => {
                      const isDiag = src === dst;
                      return (
                        <td key={dst} className={isDiag ? 'is-diag' : ''}>
                          {isDiag ? (
                            <span className="matrix-diag-zero">0 {unitLabel(unit)}</span>
                          ) : (
                            <input
                              type="number"
                              min={0}
                              step={unit === 'sec' ? 30 : 'any'}
                              className="matrix-cell-input"
                              value={secToUnit(matrix[src]?.[dst] ?? 0, unit)}
                              onChange={(e) => {
                                const parsed = Number(e.target.value);
                                handleCellChange(
                                  src,
                                  dst,
                                  Number.isNaN(parsed) ? 0 : unitToSec(parsed, unit)
                                );
                              }}
                            />
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="modal-footer">
          <button type="button" className="btn-secondary" onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => {
              onSave(matrix);
              onClose();
            }}
          >
            应用换型矩阵
          </button>
        </div>
      </div>
    </div>
  );
}
