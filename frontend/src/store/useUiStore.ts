import { create } from 'zustand';

export type ToastVariant = 'success' | 'info' | 'warning' | 'error';

export type PaletteDock = 'left' | 'right' | 'top' | 'float';

interface PaletteLayoutPersist {
  dock: PaletteDock;
  x: number;
  y: number;
  width: number;
}

const PALETTE_LAYOUT_STORAGE_KEY = 'vsmtool:palette-layout';
const DEFAULT_PALETTE_LAYOUT: PaletteLayoutPersist = {
  dock: 'left',
  x: 12,
  y: 82,
  width: 254,
};

function clampPaletteWidth(w: number): number {
  return Math.min(420, Math.max(76, Math.round(Number.isFinite(w) ? w : 254)));
}

function loadPaletteLayout(): PaletteLayoutPersist {
  try {
    const raw = window.localStorage.getItem(PALETTE_LAYOUT_STORAGE_KEY);
    if (!raw) return DEFAULT_PALETTE_LAYOUT;
    const obj = JSON.parse(raw) as Partial<PaletteLayoutPersist>;
    const dock: PaletteDock =
      obj.dock === 'left' || obj.dock === 'right' || obj.dock === 'top' || obj.dock === 'float'
        ? obj.dock
        : 'left';
    const x = typeof obj.x === 'number' && Number.isFinite(obj.x) ? obj.x : 12;
    const y = typeof obj.y === 'number' && Number.isFinite(obj.y) ? obj.y : 82;
    const width =
      typeof obj.width === 'number' ? clampPaletteWidth(obj.width) : DEFAULT_PALETTE_LAYOUT.width;
    return { dock, x, y, width };
  } catch {
    return DEFAULT_PALETTE_LAYOUT;
  }
}

function savePaletteLayout(layout: PaletteLayoutPersist): void {
  try {
    window.localStorage.setItem(PALETTE_LAYOUT_STORAGE_KEY, JSON.stringify(layout));
  } catch {
    // 忽略隐私模式或存储禁用错误
  }
}

export interface ToastItem {
  id: string;
  message: string;
  variant: ToastVariant;
}

export interface ConfirmOptions {
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
}

export interface PromptOptions {
  title: string;
  description?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  cancelLabel?: string;
}

export type UnsavedGuardChoice = 'save' | 'discard' | 'cancel';

export interface UnsavedGuardOptions {
  actionLabel: string;
  discardLabel?: string;
}

interface UnsavedGuardState extends UnsavedGuardOptions {
  resolve: (choice: UnsavedGuardChoice) => void;
}

interface ConfirmState extends ConfirmOptions {
  resolve: (confirmed: boolean) => void;
}

interface PromptState extends PromptOptions {
  resolve: (value: string | null) => void;
}

export interface UiState {
  toasts: ToastItem[];
  confirmModal: ConfirmState | null;
  promptModal: PromptState | null;
  unsavedGuardModal: UnsavedGuardState | null;
  diagnosticsOpen: boolean;
  fieldChecklistOpen: boolean;
  shortcutsHelpOpen: boolean;
  paletteOpen: boolean;
  paletteDock: PaletteDock;
  palettePos: { x: number; y: number };
  paletteWidth: number;
  canvasTool: 'select' | 'pan';
  timelineOpen: boolean;
  timelineHeight: number;
  hoveredTimelineNodeId: string | null;

  pushToast: (message: string, variant?: ToastVariant) => void;
  dismissToast: (id: string) => void;
  openConfirm: (options: ConfirmOptions) => Promise<boolean>;
  resolveConfirm: (confirmed: boolean) => void;
  openPrompt: (options: PromptOptions) => Promise<string | null>;
  resolvePrompt: (value: string | null) => void;
  openUnsavedGuard: (options: UnsavedGuardOptions) => Promise<UnsavedGuardChoice>;
  resolveUnsavedGuard: (choice: UnsavedGuardChoice) => void;
  setDiagnosticsOpen: (open: boolean) => void;
  toggleDiagnostics: () => void;
  setFieldChecklistOpen: (open: boolean) => void;
  toggleFieldChecklist: () => void;
  setShortcutsHelpOpen: (open: boolean) => void;
  setPaletteOpen: (open: boolean) => void;
  togglePalette: () => void;
  setPaletteDock: (dock: PaletteDock) => void;
  setPalettePos: (pos: { x: number; y: number }) => void;
  setPaletteWidth: (width: number) => void;
  resetPaletteLayout: () => void;
  setCanvasTool: (tool: 'select' | 'pan') => void;
  setTimelineOpen: (open: boolean) => void;
  toggleTimeline: () => void;
  setTimelineHeight: (height: number) => void;
  setHoveredTimelineNodeId: (nodeId: string | null) => void;
}

let toastSeq = 0;
const initialPaletteLayout = loadPaletteLayout();

export const useUiStore = create<UiState>((set, get) => ({
  toasts: [],
  confirmModal: null,
  promptModal: null,
  unsavedGuardModal: null,
  diagnosticsOpen: false,
  fieldChecklistOpen: false,
  shortcutsHelpOpen: false,
  paletteOpen: true,
  paletteDock: initialPaletteLayout.dock,
  palettePos: { x: initialPaletteLayout.x, y: initialPaletteLayout.y },
  paletteWidth: initialPaletteLayout.width,
  canvasTool: 'select',
  timelineOpen: false,
  timelineHeight: 220,
  hoveredTimelineNodeId: null,

  pushToast: (message, variant = 'info') => {
    const id = `toast-${++toastSeq}-${Date.now()}`;
    set((state) => {
      const next = [...state.toasts, { id, message, variant }];
      return { toasts: next.slice(-3) };
    });
  },

  dismissToast: (id) => {
    set((state) => ({
      toasts: state.toasts.filter((t) => t.id !== id),
    }));
  },

  openConfirm: (options) =>
    new Promise<boolean>((resolve) => {
      const prev = get().confirmModal;
      if (prev) prev.resolve(false);
      set({ confirmModal: { ...options, resolve } });
    }),

  resolveConfirm: (confirmed) => {
    const cur = get().confirmModal;
    set({ confirmModal: null });
    cur?.resolve(confirmed);
  },

  openPrompt: (options) =>
    new Promise<string | null>((resolve) => {
      const prev = get().promptModal;
      if (prev) prev.resolve(null);
      set({ promptModal: { ...options, resolve } });
    }),

  resolvePrompt: (value) => {
    const cur = get().promptModal;
    set({ promptModal: null });
    cur?.resolve(value);
  },

  openUnsavedGuard: (options) =>
    new Promise<UnsavedGuardChoice>((resolve) => {
      const prev = get().unsavedGuardModal;
      if (prev) prev.resolve('cancel');
      set({ unsavedGuardModal: { ...options, resolve } });
    }),

  resolveUnsavedGuard: (choice) => {
    const cur = get().unsavedGuardModal;
    set({ unsavedGuardModal: null });
    cur?.resolve(choice);
  },

  setDiagnosticsOpen: (open) => set({ diagnosticsOpen: open }),
  toggleDiagnostics: () => set((s) => ({ diagnosticsOpen: !s.diagnosticsOpen })),
  setFieldChecklistOpen: (open) => set({ fieldChecklistOpen: open }),
  toggleFieldChecklist: () => set((s) => ({ fieldChecklistOpen: !s.fieldChecklistOpen })),
  setShortcutsHelpOpen: (open) => set({ shortcutsHelpOpen: open }),
  setPaletteOpen: (open) => set({ paletteOpen: open }),
  togglePalette: () => set((s) => ({ paletteOpen: !s.paletteOpen })),
  setPaletteDock: (dock) => {
    set({ paletteDock: dock });
    const s = get();
    savePaletteLayout({ dock, x: s.palettePos.x, y: s.palettePos.y, width: s.paletteWidth });
  },
  setPalettePos: (pos) => {
    const nextPos = { x: Math.round(pos.x), y: Math.round(pos.y) };
    set({ palettePos: nextPos });
    const s = get();
    savePaletteLayout({ dock: s.paletteDock, x: nextPos.x, y: nextPos.y, width: s.paletteWidth });
  },
  setPaletteWidth: (width) => {
    const clamped = clampPaletteWidth(width);
    set({ paletteWidth: clamped });
    const s = get();
    savePaletteLayout({ dock: s.paletteDock, x: s.palettePos.x, y: s.palettePos.y, width: clamped });
  },
  resetPaletteLayout: () => {
    set({
      paletteDock: DEFAULT_PALETTE_LAYOUT.dock,
      palettePos: { x: DEFAULT_PALETTE_LAYOUT.x, y: DEFAULT_PALETTE_LAYOUT.y },
      paletteWidth: DEFAULT_PALETTE_LAYOUT.width,
    });
    savePaletteLayout(DEFAULT_PALETTE_LAYOUT);
  },
  setCanvasTool: (tool) => set({ canvasTool: tool }),
  setTimelineOpen: (open) => set({ timelineOpen: open }),
  toggleTimeline: () => set((s) => ({ timelineOpen: !s.timelineOpen })),
  setTimelineHeight: (height) =>
    set({ timelineHeight: Math.max(150, Math.round(height)) }),
  setHoveredTimelineNodeId: (nodeId) => set({ hoveredTimelineNodeId: nodeId }),
}));
