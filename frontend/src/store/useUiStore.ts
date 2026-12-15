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
  diagnosticsOpen: boolean;
  shortcutsHelpOpen: boolean;

  pushToast: (message: string, variant?: ToastVariant) => void;
  dismissToast: (id: string) => void;
  openConfirm: (options: ConfirmOptions) => Promise<boolean>;
  resolveConfirm: (confirmed: boolean) => void;
  openPrompt: (options: PromptOptions) => Promise<string | null>;
  resolvePrompt: (value: string | null) => void;
  setDiagnosticsOpen: (open: boolean) => void;
  toggleDiagnostics: () => void;
  setShortcutsHelpOpen: (open: boolean) => void;
}

let toastSeq = 0;

export const useUiStore = create<UiState>((set, get) => ({
  toasts: [],
  confirmModal: null,
  promptModal: null,
  diagnosticsOpen: false,
  shortcutsHelpOpen: false,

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

  setDiagnosticsOpen: (open) => set({ diagnosticsOpen: open }),
  toggleDiagnostics: () => set((s) => ({ diagnosticsOpen: !s.diagnosticsOpen })),
  setShortcutsHelpOpen: (open) => set({ shortcutsHelpOpen: open }),
}));
