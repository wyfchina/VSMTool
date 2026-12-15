import { create } from 'zustand';

export type ToastVariant = 'success' | 'info' | 'warning' | 'error';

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
  shortcutsHelpOpen: boolean;
  paletteOpen: boolean;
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
  setShortcutsHelpOpen: (open: boolean) => void;
  setPaletteOpen: (open: boolean) => void;
  togglePalette: () => void;
  setCanvasTool: (tool: 'select' | 'pan') => void;
  setTimelineOpen: (open: boolean) => void;
  toggleTimeline: () => void;
  setTimelineHeight: (height: number) => void;
  setHoveredTimelineNodeId: (nodeId: string | null) => void;
}

let toastSeq = 0;

export const useUiStore = create<UiState>((set, get) => ({
  toasts: [],
  confirmModal: null,
  promptModal: null,
  unsavedGuardModal: null,
  diagnosticsOpen: false,
  shortcutsHelpOpen: false,
  paletteOpen: true,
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
  setShortcutsHelpOpen: (open) => set({ shortcutsHelpOpen: open }),
  setPaletteOpen: (open) => set({ paletteOpen: open }),
  togglePalette: () => set((s) => ({ paletteOpen: !s.paletteOpen })),
  setCanvasTool: (tool) => set({ canvasTool: tool }),
  setTimelineOpen: (open) => set({ timelineOpen: open }),
  toggleTimeline: () => set((s) => ({ timelineOpen: !s.timelineOpen })),
  setTimelineHeight: (height) =>
    set({ timelineHeight: Math.max(150, Math.round(height)) }),
  setHoveredTimelineNodeId: (nodeId) => set({ hoveredTimelineNodeId: nodeId }),
}));
