import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  BookOpen,
  Calendar,
  Copy,
  Pencil,
  MoreVertical,
  Save,
  Search,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import { useUiStore } from '../store/useUiStore';
import { useVsmStore } from '../store/useVsmStore';
import type { ProjectDTO } from '../types/vsm';

interface Props {
  open: boolean;
  onClose: () => void;
}

type SortField = 'name' | 'description' | 'updated_at' | 'alternatives';
type SortDir = 'asc' | 'desc';

interface MenuAnchor {
  project: ProjectDTO;
  top: number;
  left: number;
}

type FormMode =
  | { kind: 'create'; name: string; description: string; demand: number; availHours: number }
  | {
      kind: 'edit';
      projectId: string;
      name: string;
      description: string;
      demand: number;
      availHours: number;
      syncAlternatives: boolean;
    }
  | null;

function formatDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}/${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function toLocalDateKey(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function ProjectManagerModal({ open, onClose }: Props) {
  const projects = useVsmStore((s) => s.projects);
  const currentProjectId = useVsmStore((s) => s.currentProjectId);
  const dirty = useVsmStore((s) => s.dirty);
  const loading = useVsmStore((s) => s.loading);
  const selectProject = useVsmStore((s) => s.selectProject);
  const createProject = useVsmStore((s) => s.createProject);
  const updateProject = useVsmStore((s) => s.updateProject);
  const duplicateProject = useVsmStore((s) => s.duplicateProject);
  const deleteProject = useVsmStore((s) => s.deleteProject);
  const importProjectJson = useVsmStore((s) => s.importProjectJson);
  const createSimvsmExampleProject = useVsmStore((s) => s.createSimvsmExampleProject);
  const createMultiproductBranchProject = useVsmStore((s) => s.createMultiproductBranchProject);
  const saveCurrentAlternative = useVsmStore((s) => s.saveCurrentAlternative);
  const openConfirm = useUiStore((s) => s.openConfirm);
  const openUnsavedGuard = useUiStore((s) => s.openUnsavedGuard);
  const pushToast = useUiStore((s) => s.pushToast);

  const [sortField, setSortField] = useState<SortField>('updated_at');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  const [filterName, setFilterName] = useState('');
  const [filterDesc, setFilterDesc] = useState('');
  const [filterDateText, setFilterDateText] = useState('');
  const [filterDatePick, setFilterDatePick] = useState('');
  const [filterAltCount, setFilterAltCount] = useState('');

  const [menuAnchor, setMenuAnchor] = useState<MenuAnchor | null>(null);
  const [formModal, setFormModal] = useState<FormMode>(null);

  const importInputRef = useRef<HTMLInputElement>(null);
  const datePickerRef = useRef<HTMLInputElement>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) {
      setMenuAnchor(null);
      setFormModal(null);
    }
  }, [open]);

  useEffect(() => {
    if (!menuAnchor) return;
    const onPointerDown = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setMenuAnchor(null);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenuAnchor(null);
    };
    window.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [menuAnchor]);

  const filteredAndSorted = useMemo(() => {
    const qName = filterName.trim().toLowerCase();
    const qDesc = filterDesc.trim().toLowerCase();
    const qDate = filterDateText.trim().toLowerCase();
    const qAlt = filterAltCount.trim();

    const list = projects.filter((p) => {
      if (qName && !p.name.toLowerCase().includes(qName)) return false;
      if (qDesc && !(p.description || '').toLowerCase().includes(qDesc)) return false;
      if (filterDatePick && toLocalDateKey(p.updated_at) !== filterDatePick) return false;
      if (qDate && !formatDateTime(p.updated_at).toLowerCase().includes(qDate)) return false;
      if (qAlt && !String(p.alternatives.length).includes(qAlt)) return false;
      return true;
    });

    list.sort((a, b) => {
      let cmp = 0;
      if (sortField === 'name') {
        cmp = a.name.localeCompare(b.name, 'zh-CN');
      } else if (sortField === 'description') {
        cmp = (a.description || '').localeCompare(b.description || '', 'zh-CN');
      } else if (sortField === 'alternatives') {
        cmp = a.alternatives.length - b.alternatives.length;
      } else {
        cmp = new Date(a.updated_at).getTime() - new Date(b.updated_at).getTime();
      }
      return sortDir === 'asc' ? cmp : -cmp;
    });

    return list;
  }, [
    projects,
    filterName,
    filterDesc,
    filterDateText,
    filterDatePick,
    filterAltCount,
    sortField,
    sortDir,
  ]);

  if (!open) return null;

  const canClose = projects.length > 0 && currentProjectId !== null;

  const toggleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortField(field);
      setSortDir(field === 'updated_at' ? 'desc' : 'asc');
    }
  };

  const renderSortIcon = (field: SortField) => {
    if (sortField !== field) return null;
    return sortDir === 'asc' ? <ArrowUp size={13} /> : <ArrowDown size={13} />;
  };

  const handleOpenProject = async (proj: ProjectDTO) => {
    if (proj.id === currentProjectId) {
      onClose();
      return;
    }
    if (dirty) {
      const choice = await openUnsavedGuard({ actionLabel: '切换项目' });
      if (choice === 'cancel') return;
      if (choice === 'save') {
        await saveCurrentAlternative();
        if (useVsmStore.getState().dirty) return;
      }
    }
    await selectProject(proj.id);
    onClose();
  };

  const handleOpenMenu = (e: React.MouseEvent<HTMLButtonElement>, proj: ProjectDTO) => {
    e.stopPropagation();
    const rect = e.currentTarget.getBoundingClientRect();
    const menuWidth = 132;
    const menuHeight = 126;
    const left = Math.min(window.innerWidth - menuWidth - 12, Math.max(8, rect.right - menuWidth));
    const top =
      rect.bottom + menuHeight > window.innerHeight - 12
        ? Math.max(8, rect.top - menuHeight - 4)
        : rect.bottom + 4;
    setMenuAnchor((prev) => (prev?.project.id === proj.id ? null : { project: proj, top, left }));
  };

  const handleDuplicate = async (proj: ProjectDTO) => {
    setMenuAnchor(null);
    await duplicateProject(proj.id);
  };

  const handleExport = (proj: ProjectDTO) => {
    setMenuAnchor(null);
    const a = document.createElement('a');
    a.href = api.exportProjectUrl(proj.id);
    a.download = `${proj.name}.vsmproj.json`;
    a.click();
  };

  const handleDelete = async (proj: ProjectDTO) => {
    setMenuAnchor(null);
    const ok = await openConfirm({
      title: '删除项目',
      description: `确认永久删除项目「${proj.name}」及其所有方案与仿真记录？`,
      confirmLabel: '确认删除',
      destructive: true,
    });
    if (!ok) return;
    await deleteProject(proj.id);
  };

  const handleImportFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const parsed = JSON.parse(String(reader.result));
        await importProjectJson(parsed);
        onClose();
      } catch {
        pushToast('导入失败：文件不是有效的项目 JSON（.vsmproj.json / .vsm.json）。', 'error');
      }
    };
    reader.readAsText(file);
    e.target.value = '';
  };

  const handleCreateExample = async () => {
    if (dirty && currentProjectId) {
      const choice = await openUnsavedGuard({ actionLabel: '导入示例项目并切换' });
      if (choice === 'cancel') return;
      if (choice === 'save') {
        await saveCurrentAlternative();
        if (useVsmStore.getState().dirty) return;
      }
    }
    await createSimvsmExampleProject();
    onClose();
  };

  const handleCreateMultiproductExample = async () => {
    if (dirty && currentProjectId) {
      const choice = await openUnsavedGuard({ actionLabel: '导入多产品分流模板并切换' });
      if (choice === 'cancel') return;
      if (choice === 'save') {
        await saveCurrentAlternative();
        if (useVsmStore.getState().dirty) return;
      }
    }
    await createMultiproductBranchProject();
    onClose();
  };

  const handleSubmitForm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formModal) return;
    const trimmedName = formModal.name.trim();
    if (!trimmedName) return;
    const demand = Math.max(1, Number(formModal.demand) || 400);
    const availSec = Math.max(60, (Number(formModal.availHours) || 8) * 3600);

    if (formModal.kind === 'create') {
      await createProject(trimmedName, demand, availSec, formModal.description.trim());
      setFormModal(null);
      onClose();
    } else {
      await updateProject(formModal.projectId, {
        name: trimmedName,
        description: formModal.description.trim(),
        customer_demand_per_day: demand,
        available_time_sec_per_day: availSec,
        sync_alternatives: formModal.syncAlternatives,
      });
      setFormModal(null);
    }
  };

  const editAltCount =
    formModal?.kind === 'edit'
      ? (projects.find((p) => p.id === formModal.projectId)?.alternatives.length ?? 0)
      : 0;

  return (
    <div
      className="pm-overlay"
      role="dialog"
      aria-modal="true"
      aria-label="打开项目"
      onClick={() => {
        if (canClose && !formModal) onClose();
      }}
    >
      <div className="pm-dialog" onClick={(e) => e.stopPropagation()}>
        <div className="pm-header">
          <h2>打开项目</h2>
          {canClose && (
            <button type="button" className="pm-close-btn" onClick={onClose} title="关闭">
              <X size={18} />
            </button>
          )}
        </div>

        <div className="pm-body">
          <div className="pm-tab-bar">
            <div className="pm-tabs">
              <button type="button" className="pm-tab is-active">
                本地项目
              </button>
            </div>
            <div className="pm-toolbar">
              <button
                type="button"
                className="pm-btn-secondary"
                onClick={() => importInputRef.current?.click()}
                disabled={loading}
              >
                <Upload size={14} /> 导入项目
              </button>
              <button
                type="button"
                className="pm-btn-secondary"
                onClick={() => void handleCreateExample()}
                disabled={loading}
              >
                <BookOpen size={14} /> 示例案例
              </button>
              <button
                type="button"
                className="pm-btn-secondary"
                onClick={() => void handleCreateMultiproductExample()}
                disabled={loading}
                title="创建含 Raw_A/B/C 分支路由、Tunnel I/II 溢出与共享机台外部占用的示例"
              >
                <BookOpen size={14} /> 多产品分流模板
              </button>
              <button
                type="button"
                className="pm-btn-primary"
                onClick={() =>
                  setFormModal({
                    kind: 'create',
                    name: '新产线价值流项目',
                    description: '',
                    demand: 400,
                    availHours: 8,
                  })
                }
                disabled={loading}
              >
                新项目
              </button>
              <input
                ref={importInputRef}
                type="file"
                accept=".json,.vsmproj.json"
                style={{ display: 'none' }}
                onChange={handleImportFile}
              />
            </div>
          </div>

          <div className="pm-table-wrap">
            <table className="pm-table">
              <thead>
                <tr className="pm-sort-row">
                  <th onClick={() => toggleSort('name')}>
                    <span className="pm-th-inner">
                      项目名称 {renderSortIcon('name')}
                    </span>
                  </th>
                  <th onClick={() => toggleSort('description')}>
                    <span className="pm-th-inner">
                      描述 {renderSortIcon('description')}
                    </span>
                  </th>
                  <th onClick={() => toggleSort('updated_at')}>
                    <span className="pm-th-inner">
                      最后修改 {renderSortIcon('updated_at')}
                    </span>
                  </th>
                  <th className="pm-col-count" onClick={() => toggleSort('alternatives')}>
                    <span className="pm-th-inner">
                      方案数 {renderSortIcon('alternatives')}
                    </span>
                  </th>
                  <th className="pm-col-actions" />
                </tr>
                <tr className="pm-filter-row">
                  <th>
                    <div className="pm-filter-cell">
                      <Search size={13} />
                      <input
                        type="text"
                        placeholder="筛选名称..."
                        value={filterName}
                        onChange={(e) => setFilterName(e.target.value)}
                      />
                    </div>
                  </th>
                  <th>
                    <div className="pm-filter-cell">
                      <Search size={13} />
                      <input
                        type="text"
                        placeholder="筛选描述..."
                        value={filterDesc}
                        onChange={(e) => setFilterDesc(e.target.value)}
                      />
                    </div>
                  </th>
                  <th>
                    <div className="pm-filter-cell">
                      <Search size={13} />
                      <input
                        type="text"
                        placeholder="YYYY/MM/DD"
                        value={filterDateText}
                        onChange={(e) => setFilterDateText(e.target.value)}
                      />
                      <button
                        type="button"
                        className="pm-date-trigger"
                        title={filterDatePick ? `已选 ${filterDatePick}（点击清除）` : '按日期筛选'}
                        onClick={() => {
                          if (filterDatePick) {
                            setFilterDatePick('');
                          } else {
                            datePickerRef.current?.showPicker?.();
                            datePickerRef.current?.click();
                          }
                        }}
                      >
                        <Calendar size={13} />
                      </button>
                      <input
                        ref={datePickerRef}
                        type="date"
                        className="pm-hidden-date"
                        value={filterDatePick}
                        onChange={(e) => setFilterDatePick(e.target.value)}
                      />
                    </div>
                  </th>
                  <th>
                    <div className="pm-filter-cell">
                      <Search size={13} />
                      <input
                        type="text"
                        placeholder="数量"
                        value={filterAltCount}
                        onChange={(e) => setFilterAltCount(e.target.value)}
                      />
                    </div>
                  </th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filteredAndSorted.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="pm-empty-cell">
                      {projects.length === 0
                        ? '暂无本地项目，请点击右上角「新项目」「示例案例」或「导入项目」'
                        : '没有符合筛选条件的项目'}
                    </td>
                  </tr>
                ) : (
                  filteredAndSorted.map((proj) => {
                    const isCurrent = proj.id === currentProjectId;
                    return (
                      <tr
                        key={proj.id}
                        className={`pm-row ${isCurrent ? 'is-current' : ''}`}
                        onClick={() => void handleOpenProject(proj)}
                        title="点击打开该项目"
                      >
                        <td className="pm-cell-name">
                          <span>{proj.name}</span>
                          {isCurrent && <span className="pm-current-tag">当前</span>}
                        </td>
                        <td className="pm-cell-desc">{proj.description || '-'}</td>
                        <td className="pm-cell-date">{formatDateTime(proj.updated_at)}</td>
                        <td className="pm-cell-count">{proj.alternatives.length}</td>
                        <td className="pm-cell-actions" onClick={(e) => e.stopPropagation()}>
                          <div className="pm-action-group">
                            <button
                              type="button"
                              className="pm-action-btn"
                              title="编辑项目信息"
                              onClick={() =>
                                setFormModal({
                                  kind: 'edit',
                                  projectId: proj.id,
                                  name: proj.name,
                                  description: proj.description,
                                  demand: proj.customer_demand_per_day,
                                  availHours: Number((proj.available_time_sec_per_day / 3600).toFixed(2)),
                                  syncAlternatives: false,
                                })
                              }
                            >
                              <Pencil size={15} />
                            </button>
                            <button
                              type="button"
                              className="pm-action-btn"
                              title="更多操作（复制 / 导出 / 删除）"
                              onClick={(e) => handleOpenMenu(e, proj)}
                            >
                              <MoreVertical size={15} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {menuAnchor && (
        <div
          ref={dropdownRef}
          className="pm-dropdown"
          style={{ top: menuAnchor.top, left: menuAnchor.left }}
          onClick={(e) => e.stopPropagation()}
        >
          <button type="button" onClick={() => void handleDuplicate(menuAnchor.project)}>
            <Copy size={14} /> 复制
          </button>
          <button type="button" onClick={() => handleExport(menuAnchor.project)}>
            <Save size={14} /> 导出
          </button>
          <button
            type="button"
            className="is-danger"
            onClick={() => void handleDelete(menuAnchor.project)}
          >
            <Trash2 size={14} /> 删除
          </button>
        </div>
      )}

      {formModal && (
        <div
          className="pm-submodal-overlay"
          onClick={(e) => {
            e.stopPropagation();
            setFormModal(null);
          }}
        >
          <form
            className="pm-submodal"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => void handleSubmitForm(e)}
          >
            <div className="pm-submodal-head">
              <h3>{formModal.kind === 'create' ? '新建项目' : '编辑项目信息'}</h3>
              <button type="button" className="pm-close-btn" onClick={() => setFormModal(null)}>
                <X size={16} />
              </button>
            </div>
            <label>
              <span>项目名称</span>
              <input
                type="text"
                required
                autoFocus
                value={formModal.name}
                onChange={(e) => setFormModal({ ...formModal, name: e.target.value })}
              />
            </label>
            <label>
              <span>描述</span>
              <textarea
                rows={3}
                placeholder="可选：填写产线背景、产品族或分析目标"
                value={formModal.description}
                onChange={(e) => setFormModal({ ...formModal, description: e.target.value })}
              />
            </label>
            <div className="pm-form-row2">
              <label>
                <span>默认日客户需求 (件/天)</span>
                <input
                  type="number"
                  min={1}
                  step="any"
                  value={formModal.demand}
                  onChange={(e) =>
                    setFormModal({ ...formModal, demand: Number(e.target.value) })
                  }
                />
              </label>
              <label>
                <span>默认日有效工时 (小时)</span>
                <input
                  type="number"
                  min={0.1}
                  max={24}
                  step="any"
                  value={formModal.availHours}
                  onChange={(e) =>
                    setFormModal({ ...formModal, availHours: Number(e.target.value) })
                  }
                />
              </label>
            </div>
            {formModal.kind === 'edit' && (
              <>
                <div className="pm-form-hint">
                  项目默认值仅用于新建方案；已有方案使用各自的方案级日有效工时（客户节点绑定班次日历时，顶层节拍优先按该日历）。
                </div>
                <label className="pm-form-check">
                  <input
                    type="checkbox"
                    checked={formModal.syncAlternatives}
                    onChange={(e) =>
                      setFormModal({ ...formModal, syncAlternatives: e.target.checked })
                    }
                  />
                  <span>同时更新该项目下已有 {editAltCount} 个方案的日有效工时</span>
                </label>
              </>
            )}
            <div className="pm-submodal-foot">
              <button type="button" className="pm-btn-secondary" onClick={() => setFormModal(null)}>
                取消
              </button>
              <button type="submit" className="pm-btn-primary" disabled={loading}>
                {formModal.kind === 'create' ? '创建并打开' : '保存修改'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
